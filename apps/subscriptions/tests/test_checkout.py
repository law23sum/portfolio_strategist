"""
Tests for Stripe checkout session creation.

These tests verify that checkout sessions are created correctly with:
- Proper idempotency keys
- Support for both subscription and one-time payments
- Correct metadata and customer handling
"""

from unittest import mock

from django.test import TestCase, override_settings
from django.urls import reverse
from stripe.error import AuthenticationError

from apps.subscriptions.exceptions import SubscriptionConfigError
from apps.subscriptions.helpers import (
    create_one_time_checkout_session,
    create_stripe_checkout_session,
    generate_idempotency_key,
)
from apps.users.models import CustomUser

from .utils import create_customer

CATALOG_SETTINGS = {
    "STRIPE_PRICE_BUDGETING_MONTHLY": "price_test_subscription",
    "STRIPE_PRICE_AI_INSIGHTS": "price_test_onetime",
}


class IdempotencyKeyTest(TestCase):
    """Test idempotency key generation."""

    def test_idempotency_key_format(self):
        """Test that idempotency key has correct format."""
        key = generate_idempotency_key(1, "price_test123")
        self.assertEqual(len(key), 32)
        self.assertTrue(key.isalnum())

    def test_idempotency_key_deterministic(self):
        """Test that same inputs produce same key within time window."""
        key1 = generate_idempotency_key(1, "price_test123")
        key2 = generate_idempotency_key(1, "price_test123")
        self.assertEqual(key1, key2)

    def test_idempotency_key_differs_by_user(self):
        """Test that different users get different keys."""
        key1 = generate_idempotency_key(1, "price_test123")
        key2 = generate_idempotency_key(2, "price_test123")
        self.assertNotEqual(key1, key2)

    def test_idempotency_key_differs_by_price(self):
        """Test that different prices get different keys."""
        key1 = generate_idempotency_key(1, "price_test123")
        key2 = generate_idempotency_key(1, "price_test456")
        self.assertNotEqual(key1, key2)

    def test_idempotency_key_differs_by_purpose(self):
        """Test that different purposes get different keys."""
        key1 = generate_idempotency_key(1, "price_test123", "checkout")
        key2 = generate_idempotency_key(1, "price_test123", "one_time")
        self.assertNotEqual(key1, key2)


@override_settings(**CATALOG_SETTINGS)
class CheckoutSessionCreationTest(TestCase):
    """Test checkout session creation."""

    def setUp(self):
        self.user = CustomUser.objects.create(
            username="checkoutuser@example.com",
            email="checkoutuser@example.com",
        )

    def _mock_stripe_session(self, **kwargs):
        """Create a mock Stripe session response."""
        session = mock.MagicMock()
        session.id = "cs_test_123"
        session.url = "https://checkout.stripe.com/test"
        for key, value in kwargs.items():
            setattr(session, key, value)
        return session

    @mock.patch("apps.subscriptions.helpers.get_stripe_module")
    def test_create_subscription_checkout_session(self, mock_stripe):
        """Test creating a subscription checkout session."""
        mock_stripe.return_value.checkout.Session.create.return_value = self._mock_stripe_session()

        session = create_stripe_checkout_session(
            self.user,
            "price_test_subscription",
            self.user,
        )

        self.assertIsNotNone(session)
        call_kwargs = mock_stripe.return_value.checkout.Session.create.call_args.kwargs
        self.assertEqual(call_kwargs["mode"], "subscription")
        self.assertIn("idempotency_key", call_kwargs)
        self.assertIn("subscription_data", call_kwargs)
        self.assertNotIn("payment_method_types", call_kwargs)
        self.assertEqual(call_kwargs["line_items"][0]["price"], "price_test_subscription")

    @mock.patch("apps.subscriptions.helpers.get_stripe_module")
    def test_create_one_time_checkout_session(self, mock_stripe):
        """Test creating a one-time payment checkout session."""
        mock_stripe.return_value.checkout.Session.create.return_value = self._mock_stripe_session()

        session = create_stripe_checkout_session(
            self.user,
            "price_test_onetime",
            self.user,
        )

        self.assertIsNotNone(session)
        call_kwargs = mock_stripe.return_value.checkout.Session.create.call_args.kwargs
        self.assertEqual(call_kwargs["mode"], "payment")
        self.assertNotIn("subscription_data", call_kwargs)
        self.assertNotIn("payment_method_types", call_kwargs)

    def test_invalid_price_id_raises_error(self):
        """Test that invalid price ID raises SubscriptionConfigError."""
        with self.assertRaises(SubscriptionConfigError):
            create_stripe_checkout_session(
                self.user,
                "invalid_price_id",
                self.user,
            )

    def test_unconfigured_price_id_raises_error(self):
        """Client-supplied prices outside the catalog are rejected."""
        with self.assertRaises(SubscriptionConfigError):
            create_stripe_checkout_session(
                self.user,
                "price_not_in_catalog",
                self.user,
            )

    def test_empty_price_id_raises_error(self):
        """Test that empty price ID raises SubscriptionConfigError."""
        with self.assertRaises(SubscriptionConfigError):
            create_stripe_checkout_session(
                self.user,
                "",
                self.user,
            )

    @mock.patch("apps.subscriptions.helpers.get_stripe_module")
    def test_uses_custom_idempotency_key(self, mock_stripe):
        """Test that custom idempotency key is used when provided."""
        mock_stripe.return_value.checkout.Session.create.return_value = self._mock_stripe_session()

        custom_key = "custom_idempotency_key_123"
        create_stripe_checkout_session(
            self.user,
            "price_test_subscription",
            self.user,
            idempotency_key=custom_key,
        )

        call_kwargs = mock_stripe.return_value.checkout.Session.create.call_args.kwargs
        self.assertEqual(call_kwargs["idempotency_key"], custom_key)

    @mock.patch("apps.subscriptions.helpers.get_stripe_module")
    def test_uses_existing_customer(self, mock_stripe):
        """Test that existing Stripe customer is used."""
        mock_stripe.return_value.checkout.Session.create.return_value = self._mock_stripe_session()

        customer = create_customer()
        self.user.customer = customer
        self.user.save()

        create_stripe_checkout_session(
            self.user,
            "price_test_subscription",
            self.user,
        )

        call_kwargs = mock_stripe.return_value.checkout.Session.create.call_args.kwargs
        self.assertEqual(call_kwargs["customer"], customer.id)
        self.assertNotIn("customer_email", call_kwargs)

    @mock.patch("apps.subscriptions.helpers.get_stripe_module")
    def test_uses_email_when_no_customer(self, mock_stripe):
        """Test that email is used when no Stripe customer exists."""
        mock_stripe.return_value.checkout.Session.create.return_value = self._mock_stripe_session()

        create_stripe_checkout_session(
            self.user,
            "price_test_subscription",
            self.user,
        )

        call_kwargs = mock_stripe.return_value.checkout.Session.create.call_args.kwargs
        self.assertEqual(call_kwargs["customer_email"], self.user.email)
        self.assertNotIn("customer", call_kwargs)


@override_settings(STRIPE_PRICE_AI_INSIGHTS="price_credits_123")
class OneTimeCheckoutSessionTest(TestCase):
    """Test one-time checkout session creation helper."""

    def setUp(self):
        self.user = CustomUser.objects.create(
            username="onetimeuser@example.com",
            email="onetimeuser@example.com",
        )

    def _mock_stripe_session(self):
        """Create a mock Stripe session response."""
        session = mock.MagicMock()
        session.id = "cs_test_onetime_123"
        session.url = "https://checkout.stripe.com/test_onetime"
        return session

    @mock.patch("apps.subscriptions.helpers.get_stripe_module")
    def test_create_one_time_session(self, mock_stripe):
        """Test creating a dedicated one-time checkout session."""
        mock_stripe.return_value.checkout.Session.create.return_value = self._mock_stripe_session()

        session = create_one_time_checkout_session(
            self.user,
            "price_credits_123",
            quantity=5,
        )

        self.assertIsNotNone(session)
        call_kwargs = mock_stripe.return_value.checkout.Session.create.call_args.kwargs
        self.assertEqual(call_kwargs["mode"], "payment")
        self.assertEqual(call_kwargs["line_items"][0]["quantity"], 5)

    @mock.patch("apps.subscriptions.helpers.get_stripe_module")
    def test_one_time_session_metadata(self, mock_stripe):
        """Test that one-time session has correct metadata."""
        mock_stripe.return_value.checkout.Session.create.return_value = self._mock_stripe_session()

        create_one_time_checkout_session(
            self.user,
            "price_credits_123",
        )

        call_kwargs = mock_stripe.return_value.checkout.Session.create.call_args.kwargs
        self.assertEqual(call_kwargs["metadata"]["is_one_time"], "true")
        self.assertEqual(call_kwargs["metadata"]["user_id"], str(self.user.id))

    @mock.patch("apps.subscriptions.helpers.get_stripe_module")
    def test_one_time_session_custom_metadata(self, mock_stripe):
        """Test that custom metadata is included."""
        mock_stripe.return_value.checkout.Session.create.return_value = self._mock_stripe_session()

        custom_metadata = {"credit_type": "premium", "bonus_credits": "50"}
        create_one_time_checkout_session(
            self.user,
            "price_credits_123",
            metadata=custom_metadata,
        )

        call_kwargs = mock_stripe.return_value.checkout.Session.create.call_args.kwargs
        self.assertEqual(call_kwargs["metadata"]["credit_type"], "premium")
        self.assertEqual(call_kwargs["metadata"]["bonus_credits"], "50")

    def test_one_time_invalid_price_raises_error(self):
        """Test that invalid price ID raises SubscriptionConfigError."""
        with self.assertRaises(SubscriptionConfigError):
            create_one_time_checkout_session(
                self.user,
                "not_a_valid_price",
            )


@override_settings(**CATALOG_SETTINGS)
class StartCheckoutViewTest(TestCase):
    def setUp(self):
        self.user = CustomUser.objects.create_user(
            username="startcheckout@example.com",
            email="startcheckout@example.com",
            password="password123",
        )
        self.client.force_login(self.user)

    @mock.patch("apps.subscriptions.views.checkout_views.create_stripe_checkout_session")
    def test_stripe_error_redirects_with_message(self, mock_create):
        mock_create.side_effect = AuthenticationError("missing key")
        response = self.client.post(
            reverse("subscriptions:start_checkout"),
            data={"plan_key": "budgeting_monthly"},
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Checkout is temporarily unavailable")
