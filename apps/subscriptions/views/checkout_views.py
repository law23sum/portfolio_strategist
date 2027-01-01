import logging

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import HttpResponseRedirect
from django.shortcuts import redirect
from django.urls import reverse
from django.views.decorators.http import require_POST
from stripe.error import StripeError

from apps.subscriptions.exceptions import SubscriptionConfigError
from apps.subscriptions.helpers import (
    create_stripe_checkout_session,
    get_subscription_urls,
    provision_subscription,
)
from apps.subscriptions.pricing import resolve_checkout_price_id
from apps.subscriptions.wrappers import SubscriptionWrapper
from apps.utils.billing import get_stripe_module

log = logging.getLogger("portfolio_strategist.subscription")


@login_required
@require_POST
def start_checkout(request):
    """Start Stripe Checkout from a plan key. Amounts are never read from the client."""
    plan_key = request.POST.get("plan_key")
    try:
        price_id = resolve_checkout_price_id(plan_key=plan_key)
        checkout_session = create_stripe_checkout_session(request.user, price_id, request.user)
    except (ValueError, SubscriptionConfigError) as exc:
        messages.error(request, str(exc))
        return redirect("web:pricing_page")
    except StripeError:
        log.exception("Stripe rejected checkout session creation")
        messages.error(request, "Checkout is temporarily unavailable. Please try again.")
        return redirect("web:pricing_page")
    return HttpResponseRedirect(checkout_session.url)


@login_required
def subscription_confirm(request):
    session_id = request.GET.get("session_id")
    try:
        session = get_stripe_module().checkout.Session.retrieve(session_id)
    except StripeError:
        log.exception("Could not retrieve checkout session %s", session_id)
        messages.error(request, "We could not confirm that checkout session. Access updates from Stripe webhooks.")
        return HttpResponseRedirect(reverse("subscriptions:subscription_details"))
    if str(session.client_reference_id) != str(request.user.id):
        messages.error(request, "This checkout session does not belong to your account.")
        return HttpResponseRedirect(reverse("subscriptions:subscription_details"))

    if session.mode == "payment" or (session.metadata or {}).get("is_one_time") == "true":
        messages.success(request, "Your payment was received. Access updates as soon as Stripe confirms it.")
        return HttpResponseRedirect(reverse("subscriptions:subscription_details"))

    subscription_holder = request.user
    if session.subscription and (
        not subscription_holder.subscription or subscription_holder.subscription.id != session.subscription
    ):
        djstripe_subscription = provision_subscription(subscription_holder, session.subscription)
    else:
        djstripe_subscription = subscription_holder.subscription

    if djstripe_subscription:
        subscription_name = SubscriptionWrapper(djstripe_subscription).display_name
        messages.success(request, f"You've successfully signed up for {subscription_name}. Thanks for the support!")
    else:
        messages.success(request, "Checkout completed. Your subscription will appear here shortly.")
    return HttpResponseRedirect(get_subscription_urls(subscription_holder)["subscription_details"])


@login_required
def checkout_canceled(request):
    messages.info(request, "Your upgrade was canceled.")
    return HttpResponseRedirect(reverse("web:pricing_page"))
