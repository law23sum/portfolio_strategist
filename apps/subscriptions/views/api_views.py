import rest_framework.serializers
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema, inline_serializer
from rest_framework.response import Response
from rest_framework.views import APIView
from stripe.error import StripeError

from apps.api.permissions import IsAuthenticatedOrHasUserAPIKey

from ..exceptions import SubscriptionConfigError
from ..helpers import create_stripe_checkout_session, create_stripe_portal_session
from ..metadata import ProductWithMetadata, get_active_products_with_metadata
from ..pricing import get_configured_prices, resolve_checkout_price_id


@extend_schema(tags=["subscriptions"], exclude=True)
class ProductWithMetadataAPI(APIView):
    permission_classes = (IsAuthenticatedOrHasUserAPIKey,)

    @extend_schema(operation_id="active_products_list", responses={200: ProductWithMetadata.serializer()})
    def get(self, request, *args, **kw):
        configured = get_configured_prices()
        if configured:
            return Response(
                data=[
                    {
                        "key": price.key,
                        "name": price.display_name,
                        "plan_family": price.plan_family,
                        "price_type": price.price_type.value,
                        "interval": price.interval,
                        "price_id": price.price_id,
                    }
                    for price in configured
                ]
            )
        products_with_metadata = get_active_products_with_metadata()
        return Response(data=[p.to_dict() for p in products_with_metadata])


@extend_schema(tags=["subscriptions"], exclude=True)
class CreateCheckoutSession(APIView):
    @extend_schema(
        operation_id="create_checkout_session",
        request=inline_serializer(
            "CreateCheckout",
            {
                "planKey": rest_framework.serializers.CharField(required=False),
                "priceId": rest_framework.serializers.CharField(required=False),
            },
        ),
        responses={
            200: OpenApiTypes.URI,
        },
    )
    def post(self, request):
        plan_key = request.data.get("planKey") or request.data.get("plan_key") or request.POST.get("planKey")
        price_id = request.data.get("priceId") or request.POST.get("priceId")
        try:
            resolved_price_id = resolve_checkout_price_id(plan_key=plan_key, price_id=price_id)
            checkout_session = create_stripe_checkout_session(
                request.user,
                resolved_price_id,
                request.user,
            )
        except (ValueError, SubscriptionConfigError) as exc:
            return Response({"detail": str(exc)}, status=400)
        except StripeError:
            return Response({"detail": "Checkout is temporarily unavailable. Please try again."}, status=502)
        return Response(checkout_session.url)


@extend_schema(tags=["subscriptions"], exclude=True)
class CreatePortalSession(APIView):
    @extend_schema(
        operation_id="create_portal_session",
        request=None,
        responses={
            200: OpenApiTypes.URI,
        },
    )
    def post(self, request):
        try:
            portal_session = create_stripe_portal_session(request.user)
            return Response(portal_session.url)
        except SubscriptionConfigError as e:
            return Response(str(e), status=500)
