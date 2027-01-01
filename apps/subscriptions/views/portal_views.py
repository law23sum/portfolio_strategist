import logging

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import HttpResponseRedirect
from django.shortcuts import redirect
from django.views.decorators.http import require_POST
from stripe.error import StripeError

from apps.subscriptions.exceptions import SubscriptionConfigError
from apps.subscriptions.helpers import create_stripe_portal_session

log = logging.getLogger("portfolio_strategist.subscription")


@login_required
@require_POST
def create_portal_session(request, subscription_holder=None):
    subscription_holder = request.user
    try:
        portal_session = create_stripe_portal_session(subscription_holder)
    except SubscriptionConfigError as exc:
        messages.error(request, str(exc))
        return redirect("subscriptions:subscription_details")
    except StripeError:
        log.exception("Stripe rejected customer portal session creation")
        messages.error(request, "Billing management is temporarily unavailable. Please try again.")
        return redirect("subscriptions:subscription_details")
    return HttpResponseRedirect(portal_session.url)
