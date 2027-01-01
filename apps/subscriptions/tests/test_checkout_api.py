from unittest import mock

from django.test import TestCase, override_settings
from django.urls import reverse

from apps.users.models import CustomUser


@override_settings(STRIPE_PRICE_BUDGETING_MONTHLY="price_budget_monthly")
class CreateCheckoutSessionAPITest(TestCase):
    def setUp(self):
        self.user = CustomUser.objects.create_user(
            username="apiuser@example.com",
            email="apiuser@example.com",
            password="password123",
        )
        self.client.force_login(self.user)

    @mock.patch("apps.subscriptions.views.api_views.create_stripe_checkout_session")
    def test_create_checkout_session_from_plan_key(self, mock_create):
        mock_create.return_value = mock.Mock(url="https://checkout.stripe.com/c/pay/cs_test")
        response = self.client.post(
            reverse("subscriptions:api_create_checkout_session"),
            data={"planKey": "budgeting_monthly"},
        )
        self.assertEqual(response.status_code, 200)
        mock_create.assert_called_once()
        self.assertEqual(mock_create.call_args[0][1], "price_budget_monthly")

    def test_rejects_price_outside_catalog(self):
        response = self.client.post(
            reverse("subscriptions:api_create_checkout_session"),
            data={"priceId": "price_attacker_chosen"},
        )
        self.assertEqual(response.status_code, 400)

    @mock.patch("apps.subscriptions.views.api_views.create_stripe_checkout_session")
    def test_stripe_error_returns_502(self, mock_create):
        from stripe.error import AuthenticationError

        mock_create.side_effect = AuthenticationError("missing key")
        response = self.client.post(
            reverse("subscriptions:api_create_checkout_session"),
            data={"planKey": "budgeting_monthly"},
        )
        self.assertEqual(response.status_code, 502)

    @mock.patch("apps.subscriptions.views.api_views.create_stripe_checkout_session")
    def test_ignores_client_amount(self, mock_create):
        mock_create.return_value = mock.Mock(url="https://checkout.stripe.com/c/pay/cs_test")
        response = self.client.post(
            reverse("subscriptions:api_create_checkout_session"),
            data={"planKey": "budgeting_monthly", "amount": "1"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(mock_create.call_args[0][1], "price_budget_monthly")
        self.assertNotIn("amount", mock_create.call_args.kwargs)
