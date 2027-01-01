import logging

from django.conf import settings
from django.http import HttpResponse, HttpResponseBadRequest
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from apps.subscriptions.webhooks import WEBHOOK_HANDLERS
from apps.utils.billing import get_stripe_module

log = logging.getLogger("portfolio_strategist.subscription")


@csrf_exempt
@require_POST
def stripe_webhook(request):
    """Verify the Stripe signature, then dispatch the event to the app handlers."""
    payload = request.body
    signature = request.META.get("HTTP_STRIPE_SIGNATURE", "")
    secret = getattr(settings, "STRIPE_WEBHOOK_SECRET", "") or getattr(settings, "DJSTRIPE_WEBHOOK_SECRET", "")
    if not secret or secret.startswith("whsec_***"):
        log.error("Stripe webhook secret is not configured")
        return HttpResponseBadRequest("Webhook secret is not configured")

    stripe = get_stripe_module()
    try:
        event = stripe.Webhook.construct_event(payload, signature, secret)
    except ValueError:
        return HttpResponseBadRequest("Invalid payload")
    except stripe.error.SignatureVerificationError:
        return HttpResponseBadRequest("Invalid signature")

    handler = WEBHOOK_HANDLERS.get(event["type"])
    if handler:
        handler(event)
    return HttpResponse(status=200)
