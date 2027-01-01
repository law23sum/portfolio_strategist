import hashlib
import logging
import time
from typing import Optional

from django.conf import settings
from django.db import transaction
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from djstripe.enums import SubscriptionStatus
from djstripe.models import Price, Subscription
from djstripe.settings import djstripe_settings
from stripe.api_resources.billing_portal.session import Session as BillingPortalSession
from stripe.api_resources.checkout import Session as CheckoutSession
from stripe.error import InvalidRequestError

from apps.users.models import CustomUser
from apps.utils.billing import get_stripe_module
from apps.web.meta import absolute_url

from .exceptions import SubscriptionConfigError
from .pricing import (
    get_price_config_for_price_id,
    is_allowed_price_id,
    is_subscription_price,
    validate_price_id,
)

log = logging.getLogger("portfolio_strategist.subscription")


def subscription_is_active(subscription: Subscription) -> bool:
    return subscription.status in [SubscriptionStatus.active, SubscriptionStatus.trialing, SubscriptionStatus.past_due]


def subscription_is_trialing(subscription: Subscription) -> bool:
    return subscription.status == SubscriptionStatus.trialing and subscription.trial_end > timezone.now()


def get_subscription_urls(subscription_holder):
    url_bases = [
        "subscription_details",
        "create_stripe_portal_session",
        "subscription_demo",
        "subscription_gated_page",
        "metered_billing_demo",
        "checkout_canceled",
    ]

    def _construct_url(base):
        return reverse(f"subscriptions:{base}")

    return {url_base: _construct_url(url_base) for url_base in url_bases}


def generate_idempotency_key(user_id: int, price_id: str, purpose: str = "checkout") -> str:
    """
    Generate a deterministic idempotency key for Stripe API writes.

    The key is based on user ID, price ID, and an hourly window so retries
    reuse the same Checkout Session while a later purchase can create a new one.
    """
    time_window = int(time.time() // 3600)
    unique_data = f"{user_id}:{price_id}:{purpose}:{time_window}"
    return hashlib.sha256(unique_data.encode()).hexdigest()[:32]


def _require_configured_price(stripe_price_id: str) -> None:
    if not validate_price_id(stripe_price_id):
        raise SubscriptionConfigError(_("Invalid price ID format. Price IDs should start with 'price_'."))
    if not is_allowed_price_id(stripe_price_id):
        raise SubscriptionConfigError(_("That price is not in the configured plan catalog."))


def _customer_kwargs(subscription_holder: CustomUser, user: CustomUser) -> dict:
    if subscription_holder.customer:
        return {"customer": subscription_holder.customer.id}
    return {"customer_email": user.email}


def create_stripe_checkout_session(
    subscription_holder: CustomUser,
    stripe_price_id: str,
    user: CustomUser,
    success_url: Optional[str] = None,
    cancel_url: Optional[str] = None,
    quantity: Optional[int] = None,
    idempotency_key: Optional[str] = None,
    extra_metadata: Optional[dict] = None,
) -> CheckoutSession:
    """
    Create a Stripe Checkout Session for a catalog price.

    Amounts are never taken from the client. The Price ID must be present in
    the environment-configured catalog.
    """
    stripe = get_stripe_module()
    _require_configured_price(stripe_price_id)

    is_subscription = is_subscription_price(stripe_price_id)
    plan = get_price_config_for_price_id(stripe_price_id)

    if success_url is None:
        success_url = absolute_url(reverse("subscriptions:subscription_confirm"))
    if cancel_url is None:
        cancel_url = absolute_url(reverse("subscriptions:checkout_canceled"))

    if idempotency_key is None:
        purpose = "checkout" if is_subscription else "one_time"
        idempotency_key = generate_idempotency_key(user.id, stripe_price_id, purpose)

    session_params = {
        "success_url": success_url + "?session_id={CHECKOUT_SESSION_ID}",
        "cancel_url": cancel_url,
        "mode": "subscription" if is_subscription else "payment",
        "client_reference_id": str(subscription_holder.id),
        "line_items": [
            {
                "price": stripe_price_id,
                "quantity": quantity if quantity is not None else _get_quantity(stripe_price_id, subscription_holder),
            }
        ],
        "allow_promotion_codes": True,
        "metadata": {
            "source": "subscriptions",
            "user_id": str(user.id),
            "plan_key": plan.key if plan else "",
            "is_one_time": str(not is_subscription).lower(),
        },
        **_customer_kwargs(subscription_holder, user),
    }
    if extra_metadata:
        session_params["metadata"].update({str(k): str(v) for k, v in extra_metadata.items()})

    if getattr(settings, "STRIPE_AUTOMATIC_TAX", False):
        session_params["automatic_tax"] = {"enabled": True}

    if is_subscription:
        session_params["subscription_data"] = {
            "description": str(subscription_holder),
            "metadata": get_checkout_metadata(user),
        }
    else:
        session_params["customer_creation"] = "always"

    return stripe.checkout.Session.create(
        **session_params,
        idempotency_key=idempotency_key,
    )


def create_one_time_checkout_session(
    user: CustomUser,
    stripe_price_id: str,
    quantity: int = 1,
    success_url: Optional[str] = None,
    cancel_url: Optional[str] = None,
    metadata: Optional[dict] = None,
) -> CheckoutSession:
    """Create a Checkout Session for a configured one-time price."""
    _require_configured_price(stripe_price_id)
    if is_subscription_price(stripe_price_id):
        raise SubscriptionConfigError(_("That price is a subscription, not a one-time payment."))

    return create_stripe_checkout_session(
        user,
        stripe_price_id,
        user,
        success_url=success_url,
        cancel_url=cancel_url,
        quantity=quantity,
        idempotency_key=generate_idempotency_key(user.id, stripe_price_id, "one_time"),
        extra_metadata=metadata,
    )


def get_checkout_metadata(user: CustomUser) -> dict:
    return {
        f"{djstripe_settings.SUBSCRIBER_CUSTOMER_KEY}": user.id,
        "user_id": user.id,
        "user_email": user.email,
        "user_name": user.get_full_name(),
    }


def _get_quantity(stripe_price_id, subscription_holder):
    """Get quantity for a given Stripe price and subscription holder."""
    try:
        price = Price.objects.get(id=stripe_price_id)
    except Price.DoesNotExist:
        return subscription_holder.get_quantity()
    if price.recurring and price.recurring.get("usage_type", None) == "metered":
        return None
    return subscription_holder.get_quantity()


def create_stripe_portal_session(subscription_holder: CustomUser) -> BillingPortalSession:
    stripe = get_stripe_module()
    customer_id = None
    if subscription_holder.customer:
        customer_id = subscription_holder.customer.id
    elif subscription_holder.subscription and subscription_holder.subscription.customer:
        customer_id = subscription_holder.subscription.customer.id

    if not customer_id:
        raise SubscriptionConfigError(_("Whoops, we couldn't find a billing account associated with your user."))

    subscription_urls = get_subscription_urls(subscription_holder)
    return stripe.billing_portal.Session.create(
        customer=customer_id,
        return_url=absolute_url(subscription_urls["subscription_details"]),
        idempotency_key=generate_idempotency_key(subscription_holder.id, customer_id, "portal"),
    )


@transaction.atomic
def provision_subscription(subscription_holder: CustomUser, subscription_id: str) -> Subscription:
    stripe = get_stripe_module()
    subscription = stripe.Subscription.retrieve(subscription_id)
    djstripe_subscription = Subscription.sync_from_stripe_data(subscription)
    subscription_holder.subscription = djstripe_subscription
    subscription_holder.save()
    if not subscription_holder.customer:
        subscription_holder.customer = djstripe_subscription.customer
        subscription_holder.save()
    return djstripe_subscription


def cancel_subscription(subscription_id: str):
    try:
        subscription = get_stripe_module().Subscription.delete(
            subscription_id,
            idempotency_key=generate_idempotency_key(0, subscription_id, "cancel"),
        )
    except InvalidRequestError as e:
        if e.code != "resource_missing":
            log.error("Error deleting Stripe subscription: %s", e.user_message)
    else:
        Subscription.sync_from_stripe_data(subscription)
