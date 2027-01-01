"""
Stripe webhook handlers for The Portfolio Strategist.

dj-stripe verifies signatures on /stripe/webhook/<uuid>/. The app also exposes
/subscriptions/stripe/webhook/, which verifies STRIPE_WEBHOOK_SECRET before
dispatching the same handlers.

Handled events:
- checkout.session.completed
- checkout.session.async_payment_succeeded
- checkout.session.async_payment_failed
- customer.subscription.created
- customer.subscription.updated
- customer.subscription.deleted
- invoice.paid
- invoice.payment_failed
- charge.refunded
- charge.dispute.created
"""

import logging
from typing import Optional

from django.core.mail import mail_admins
from django.db import IntegrityError, transaction
from django.utils import timezone
from djstripe import webhooks as djstripe_hooks
from djstripe.models import Customer, Price, Subscription

from apps.users.models import CustomUser

from .helpers import provision_subscription
from .models import PaymentRecord, ProcessedWebhookEvent
from .pricing import get_price_config_for_price_id

log = logging.getLogger("portfolio_strategist.subscription")


def _is_webhook_already_processed(event_id: str) -> bool:
    return ProcessedWebhookEvent.objects.filter(event_id=event_id).exists()


def _mark_webhook_processed(event_id: str, event_type: str = "") -> bool:
    """
    Persist that an event was handled. Returns False if another worker already did.
    """
    try:
        with transaction.atomic():
            ProcessedWebhookEvent.objects.create(event_id=event_id, event_type=event_type or "unknown")
        return True
    except IntegrityError:
        return False


def _release_webhook_event(event_id: str) -> None:
    if event_id:
        ProcessedWebhookEvent.objects.filter(event_id=event_id).delete()


def _claim_webhook_event(event) -> bool:
    """Claim an event before handling so retries cannot double-fulfill."""
    event_id = getattr(event, "id", None)
    if not event_id:
        return True
    event_type = getattr(event, "type", "") or "unknown"
    claimed = _mark_webhook_processed(event_id, event_type)
    if not claimed:
        log.info("Webhook %s already processed, skipping", event_id)
    return claimed


def _get_user_from_customer(customer_id: str) -> Optional[CustomUser]:
    if not customer_id:
        return None
    try:
        return CustomUser.objects.get(customer__id=customer_id)
    except CustomUser.DoesNotExist:
        return None


def _session_is_paid(session: dict) -> bool:
    payment_status = session.get("payment_status")
    return payment_status in (None, "paid", "no_payment_required")


def _attach_customer(user: CustomUser, customer_id: Optional[str]) -> None:
    if not customer_id or user.customer_id:
        return
    try:
        user.customer = Customer.objects.get(id=customer_id)
        user.save(update_fields=["customer"])
    except Customer.DoesNotExist:
        log.warning("Stripe customer %s is not synced locally yet", customer_id)


def _record_checkout_payment(user: CustomUser, session: dict, kind: str) -> PaymentRecord:
    price_id = ""
    line_items = session.get("line_items", {})
    if isinstance(line_items, dict):
        data = line_items.get("data") or []
        if data:
            price = data[0].get("price") or {}
            price_id = price.get("id", "") if isinstance(price, dict) else ""
    plan_key = (session.get("metadata") or {}).get("plan_key", "")
    if not plan_key and price_id:
        config = get_price_config_for_price_id(price_id)
        plan_key = config.key if config else ""

    record, _created = PaymentRecord.objects.update_or_create(
        stripe_checkout_session_id=session["id"],
        defaults={
            "user": user,
            "stripe_payment_intent_id": session.get("payment_intent") or "",
            "stripe_subscription_id": session.get("subscription") or "",
            "stripe_customer_id": session.get("customer") or "",
            "stripe_price_id": price_id,
            "plan_key": plan_key,
            "kind": kind,
            "status": PaymentRecord.PaymentStatus.PAID,
            "amount_total": session.get("amount_total"),
            "currency": session.get("currency") or "",
        },
    )
    return record


def fulfill_checkout_session(session: dict) -> None:
    """Grant access from a paid Checkout Session. Safe to call more than once."""
    source = (session.get("metadata") or {}).get("source")
    if source != "subscriptions" and not session.get("subscription"):
        log.debug("Ignoring checkout session not created by this app")
        return

    if not _session_is_paid(session):
        log.info("Checkout session %s is not paid yet; waiting for async confirmation", session.get("id"))
        return

    client_reference_id = session.get("client_reference_id")
    if not client_reference_id:
        log.warning("checkout session %s missing client_reference_id", session.get("id"))
        return

    is_one_time = (session.get("metadata") or {}).get("is_one_time") == "true" or session.get("mode") == "payment"

    with transaction.atomic():
        user = CustomUser.objects.select_for_update().get(id=client_reference_id)
        _attach_customer(user, session.get("customer"))
        if is_one_time:
            _record_checkout_payment(user, session, PaymentRecord.PaymentKind.ONE_TIME)
            log.info("Recorded one-time payment for user %s session %s", user.id, session.get("id"))
        else:
            subscription_id = session.get("subscription")
            if subscription_id:
                provision_subscription(user, subscription_id)
                _record_checkout_payment(user, session, PaymentRecord.PaymentKind.SUBSCRIPTION)
                log.info("Provisioned subscription %s for user %s", subscription_id, user.id)


@djstripe_hooks.handler("checkout.session.completed")
def checkout_session_completed(event, **kwargs):
    if not _claim_webhook_event(event):
        return
    session = event.data["object"]
    try:
        fulfill_checkout_session(session)
    except CustomUser.DoesNotExist:
        _release_webhook_event(event.id)
        log.error("User %s not found for checkout session %s", session.get("client_reference_id"), session.get("id"))
        raise
    except Exception:
        _release_webhook_event(event.id)
        log.exception("Error processing checkout.session.completed")
        raise


@djstripe_hooks.handler("checkout.session.async_payment_succeeded")
def checkout_session_async_payment_succeeded(event, **kwargs):
    if not _claim_webhook_event(event):
        return
    try:
        fulfill_checkout_session(event.data["object"])
    except Exception:
        _release_webhook_event(event.id)
        raise


@djstripe_hooks.handler("checkout.session.async_payment_failed")
def checkout_session_async_payment_failed(event, **kwargs):
    if not _claim_webhook_event(event):
        return
    session = event.data["object"]
    PaymentRecord.objects.filter(stripe_checkout_session_id=session.get("id")).update(
        status=PaymentRecord.PaymentStatus.FAILED
    )


@djstripe_hooks.handler("customer.subscription.created")
def subscription_created(event, **kwargs):
    if not _claim_webhook_event(event):
        return
    subscription_data = event.data["object"]
    try:
        Subscription.sync_from_stripe_data(subscription_data)
    except Exception:
        _release_webhook_event(event.id)
        raise


@djstripe_hooks.handler("customer.subscription.updated")
def update_customer_subscription(event, **kwargs):
    if not _claim_webhook_event(event):
        return

    if has_multiple_items(event.data):
        log.warning("Not processing changes to Stripe subscription because it has multiple products.")
        return

    try:
        new_price = get_price_data(event.data)
        subscription_id = get_subscription_id(event.data)

        with transaction.atomic():
            dj_subscription = Subscription.objects.select_for_update().get(id=subscription_id)
            try:
                new_price_obj = Price.objects.get(id=new_price["id"])
                subscription_item = dj_subscription.items.get()
                if subscription_item.price_id != new_price_obj.id:
                    subscription_item.price = new_price_obj
                    subscription_item.save()
            except Price.DoesNotExist:
                log.warning("Price %s not found locally, may need sync", new_price["id"])

            cancel_at_period_end = get_cancel_at_period_end(event.data)
            if dj_subscription.cancel_at_period_end != cancel_at_period_end:
                dj_subscription.cancel_at_period_end = cancel_at_period_end
                dj_subscription.save()

            status = event.data["object"].get("status")
            if status:
                dj_subscription.status = status
                dj_subscription.save(update_fields=["status"])

    except Subscription.DoesNotExist:
        _release_webhook_event(event.id)
        log.error("Subscription not found in database for update event")
        raise
    except Exception:
        _release_webhook_event(event.id)
        raise


@djstripe_hooks.handler("customer.subscription.deleted")
def subscription_deleted(event, **kwargs):
    if not _claim_webhook_event(event):
        return

    subscription_data = event.data["object"]
    subscription_id = subscription_data["id"]
    customer_id = subscription_data["customer"]

    try:
        customer_email = Customer.objects.get(id=customer_id).email
    except Customer.DoesNotExist:
        customer_email = "unavailable"

    user = _get_user_from_customer(customer_id)
    if user and user.subscription_id == subscription_id:
        user.subscription = None
        user.billing_details_last_changed = timezone.now()
        user.save(update_fields=["subscription", "billing_details_last_changed"])
        user.clear_cached_subscription()

    mail_admins(
        "Subscription Cancelled",
        f"A subscription has been cancelled.\n\n"
        f"Subscription ID: {subscription_id}\n"
        f"Customer Email: {customer_email}\n"
        f"Timestamp: {timezone.now().isoformat()}",
        fail_silently=True,
    )

    try:
        Subscription.sync_from_stripe_data(subscription_data)
    except Exception as e:
        log.warning("Error syncing subscription deletion: %s", e)


@djstripe_hooks.handler("invoice.paid")
def invoice_paid(event, **kwargs):
    if not _claim_webhook_event(event):
        return

    invoice = event.data["object"]
    customer_id = invoice["customer"]
    subscription_id = invoice.get("subscription")

    user = _get_user_from_customer(customer_id)
    if user:
        user.billing_details_last_changed = timezone.now()
        user.save(update_fields=["billing_details_last_changed"])
        if subscription_id and user.subscription_id != subscription_id:
            try:
                user.subscription = Subscription.objects.get(id=subscription_id)
                user.save(update_fields=["subscription"])
            except Subscription.DoesNotExist:
                pass


@djstripe_hooks.handler("invoice.payment_failed")
def invoice_payment_failed(event, **kwargs):
    if not _claim_webhook_event(event):
        return

    invoice = event.data["object"]
    invoice_id = invoice["id"]
    customer_id = invoice["customer"]
    amount_due = invoice.get("amount_due", 0)
    attempt_count = invoice.get("attempt_count", 1)

    try:
        customer_email = Customer.objects.get(id=customer_id).email
    except Customer.DoesNotExist:
        customer_email = "unavailable"

    mail_admins(
        "Payment Failed",
        f"A payment has failed.\n\n"
        f"Invoice ID: {invoice_id}\n"
        f"Customer Email: {customer_email}\n"
        f"Amount Due: ${amount_due / 100:.2f}\n"
        f"Attempt Count: {attempt_count}\n"
        f"Timestamp: {timezone.now().isoformat()}",
        fail_silently=True,
    )


def _mark_payment_records(payment_intent_id: str, status: str) -> None:
    if payment_intent_id:
        PaymentRecord.objects.filter(stripe_payment_intent_id=payment_intent_id).update(status=status)


@djstripe_hooks.handler("charge.refunded")
def charge_refunded(event, **kwargs):
    if not _claim_webhook_event(event):
        return
    charge = event.data["object"]
    _mark_payment_records(charge.get("payment_intent"), PaymentRecord.PaymentStatus.REFUNDED)


@djstripe_hooks.handler("charge.dispute.created")
def charge_dispute_created(event, **kwargs):
    if not _claim_webhook_event(event):
        return
    dispute = event.data["object"]
    payment_intent_id = dispute.get("payment_intent")
    _mark_payment_records(payment_intent_id, PaymentRecord.PaymentStatus.DISPUTED)
    mail_admins(
        "Stripe dispute opened",
        f"A dispute was opened.\n\nDispute ID: {dispute.get('id')}\nPayment Intent: {payment_intent_id}",
        fail_silently=True,
    )


def has_multiple_items(stripe_event_data) -> bool:
    items = stripe_event_data.get("object", {}).get("items", {}).get("data", [])
    return len(items) > 1


def get_price_data(stripe_event_data) -> dict:
    return stripe_event_data["object"]["items"]["data"][0]["price"]


def get_subscription_id(stripe_event_data) -> str:
    return stripe_event_data["object"]["items"]["data"][0]["subscription"]


def get_cancel_at_period_end(stripe_event_data) -> bool:
    return stripe_event_data["object"]["cancel_at_period_end"]


WEBHOOK_HANDLERS = {
    "checkout.session.completed": checkout_session_completed,
    "checkout.session.async_payment_succeeded": checkout_session_async_payment_succeeded,
    "checkout.session.async_payment_failed": checkout_session_async_payment_failed,
    "customer.subscription.created": subscription_created,
    "customer.subscription.updated": update_customer_subscription,
    "customer.subscription.deleted": subscription_deleted,
    "invoice.paid": invoice_paid,
    "invoice.payment_failed": invoice_payment_failed,
    "charge.refunded": charge_refunded,
    "charge.dispute.created": charge_dispute_created,
}
