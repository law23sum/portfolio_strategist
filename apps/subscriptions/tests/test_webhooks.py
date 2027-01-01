"""
Tests for Stripe webhook handlers.

These tests verify that webhook handlers correctly process Stripe events
and handle edge cases like retries and missing data.
"""

import json
import os
from unittest import mock

from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from apps.subscriptions.models import PaymentRecord, ProcessedWebhookEvent
from apps.subscriptions.webhooks import (
    _is_webhook_already_processed,
    _mark_webhook_processed,
    checkout_session_completed,
    get_cancel_at_period_end,
    get_price_data,
    get_subscription_id,
    has_multiple_items,
    invoice_paid,
    invoice_payment_failed,
    subscription_deleted,
)
from apps.users.models import CustomUser

from .utils import create_customer


class WebHookHelperTest(SimpleTestCase):
    """Test helper functions for parsing webhook event data."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        sample_event_filename = os.path.join(os.path.dirname(__file__), "data", "subscription-change-event.json")
        with open(sample_event_filename) as f:
            cls.subscription_change_event = json.loads(f.read())

    def test_get_plan_data(self):
        self.assertEqual("plan_GqvTUw8QwIbChu", get_price_data(self.subscription_change_event)["id"])

    def test_get_subscription_id(self):
        self.assertEqual("sub_HYmtU2lb7NXDFZ", get_subscription_id(self.subscription_change_event))

    def test_get_cancel_at_period_end(self):
        self.assertEqual(False, get_cancel_at_period_end(self.subscription_change_event))

    def test_has_multiple_items_false(self):
        self.assertFalse(has_multiple_items(self.subscription_change_event))

    def test_has_multiple_items_true(self):
        multi_item_event = {
            "object": {
                "items": {
                    "data": [
                        {"price": {"id": "price_1"}},
                        {"price": {"id": "price_2"}},
                    ]
                }
            }
        }
        self.assertTrue(has_multiple_items(multi_item_event))


class WebhookIdempotencyTest(TestCase):
    """Test webhook idempotency handling."""

    def test_is_webhook_already_processed_returns_false_for_new(self):
        self.assertFalse(_is_webhook_already_processed("evt_new"))

    def test_mark_webhook_processed(self):
        event_id = "evt_to_mark"
        self.assertFalse(_is_webhook_already_processed(event_id))
        self.assertTrue(_mark_webhook_processed(event_id, "invoice.paid"))
        self.assertTrue(_is_webhook_already_processed(event_id))
        self.assertFalse(_mark_webhook_processed(event_id, "invoice.paid"))
        self.assertEqual(ProcessedWebhookEvent.objects.filter(event_id=event_id).count(), 1)


class CheckoutSessionCompletedWebhookTest(TestCase):
    """Test checkout.session.completed webhook handler."""

    def setUp(self):
        self.user = CustomUser.objects.create(
            username="testuser@example.com",
            email="testuser@example.com",
        )

    def _create_mock_event(self, is_subscription=True, is_one_time=False, metadata=None):
        """Create a mock Stripe event for testing."""
        event_metadata = metadata or {"source": "subscriptions"}
        if is_one_time:
            event_metadata["is_one_time"] = "true"

        session_data = {
            "id": "cs_test_123",
            "client_reference_id": str(self.user.id),
            "metadata": event_metadata,
            "amount_total": 1999,
            "payment_status": "paid",
            "mode": "payment" if is_one_time else "subscription",
            "currency": "usd",
        }
        if is_subscription:
            session_data["subscription"] = "sub_test_123"

        event = mock.MagicMock()
        event.id = "evt_test_checkout_123"
        event.type = "checkout.session.completed"
        event.data = {"object": session_data}
        return event

    @mock.patch("apps.subscriptions.webhooks.provision_subscription")
    def test_checkout_completed_provisions_subscription(self, mock_provision):
        """Test that subscription is provisioned on checkout completion."""
        event = self._create_mock_event(is_subscription=True)

        checkout_session_completed(event)

        mock_provision.assert_called_once()
        call_args = mock_provision.call_args
        self.assertEqual(call_args[0][0].id, self.user.id)
        self.assertEqual(call_args[0][1], "sub_test_123")

    def test_checkout_completed_handles_one_time_payment(self):
        """Test that one-time payments don't create subscriptions."""
        event = self._create_mock_event(is_subscription=False, is_one_time=True)

        with mock.patch("apps.subscriptions.webhooks.provision_subscription") as mock_provision:
            checkout_session_completed(event)
            mock_provision.assert_not_called()

        record = PaymentRecord.objects.get(stripe_checkout_session_id="cs_test_123")
        self.assertEqual(record.user, self.user)
        self.assertEqual(record.kind, PaymentRecord.PaymentKind.ONE_TIME)
        self.assertEqual(record.status, PaymentRecord.PaymentStatus.PAID)

    def test_checkout_completed_waits_for_unpaid_session(self):
        event = self._create_mock_event(is_subscription=True)
        event.data["object"]["payment_status"] = "unpaid"

        with mock.patch("apps.subscriptions.webhooks.provision_subscription") as mock_provision:
            checkout_session_completed(event)
            mock_provision.assert_not_called()

    def test_checkout_completed_skips_already_processed(self):
        """Test that duplicate events are skipped."""
        event = self._create_mock_event()
        _mark_webhook_processed(event.id)

        with mock.patch("apps.subscriptions.webhooks.provision_subscription") as mock_provision:
            checkout_session_completed(event)
            mock_provision.assert_not_called()

    def test_checkout_completed_ignores_non_subscription_source(self):
        """Test that events from other sources are ignored."""
        event = self._create_mock_event(is_subscription=False)
        event.data["object"]["metadata"] = {"source": "other"}
        event.data["object"]["subscription"] = None

        with mock.patch("apps.subscriptions.webhooks.provision_subscription") as mock_provision:
            checkout_session_completed(event)
            mock_provision.assert_not_called()

    def test_checkout_completed_handles_missing_client_reference(self):
        """Test graceful handling of missing client_reference_id."""
        event = self._create_mock_event()
        event.data["object"]["client_reference_id"] = None

        with mock.patch("apps.subscriptions.webhooks.provision_subscription") as mock_provision:
            checkout_session_completed(event)
            mock_provision.assert_not_called()


class InvoicePaidWebhookTest(TestCase):
    """Test invoice.paid webhook handler."""

    def setUp(self):
        self.user = CustomUser.objects.create(
            username="invoiceuser@example.com",
            email="invoiceuser@example.com",
        )
        self.customer = create_customer()
        self.user.customer = self.customer
        self.user.save()

    def _create_mock_event(self, amount_paid=1999, subscription_id=None):
        """Create a mock invoice.paid event."""
        event = mock.MagicMock()
        event.id = "evt_invoice_paid_123"
        event.type = "invoice.paid"
        event.data = {
            "object": {
                "id": "in_test_123",
                "customer": self.customer.id,
                "amount_paid": amount_paid,
                "subscription": subscription_id,
            }
        }
        return event

    def test_invoice_paid_updates_billing_timestamp(self):
        """Test that billing timestamp is updated on paid invoice."""
        original_timestamp = self.user.billing_details_last_changed
        event = self._create_mock_event()

        invoice_paid(event)

        self.user.refresh_from_db()
        self.assertGreater(self.user.billing_details_last_changed, original_timestamp)

    def test_invoice_paid_skips_already_processed(self):
        """Test that duplicate events are skipped."""
        event = self._create_mock_event()
        _mark_webhook_processed(event.id)
        original_timestamp = self.user.billing_details_last_changed

        invoice_paid(event)

        self.user.refresh_from_db()
        self.assertEqual(self.user.billing_details_last_changed, original_timestamp)


class InvoicePaymentFailedWebhookTest(TestCase):
    """Test invoice.payment_failed webhook handler."""

    def setUp(self):
        self.user = CustomUser.objects.create(
            username="faileduser@example.com",
            email="faileduser@example.com",
        )
        self.customer = create_customer()
        self.user.customer = self.customer
        self.user.save()

    def _create_mock_event(self, amount_due=1999, attempt_count=1):
        """Create a mock invoice.payment_failed event."""
        event = mock.MagicMock()
        event.id = "evt_invoice_failed_123"
        event.type = "invoice.payment_failed"
        event.data = {
            "object": {
                "id": "in_failed_123",
                "customer": self.customer.id,
                "amount_due": amount_due,
                "attempt_count": attempt_count,
            }
        }
        return event

    @mock.patch("apps.subscriptions.webhooks.mail_admins")
    def test_invoice_failed_notifies_admins(self, mock_mail):
        """Test that admins are notified on payment failure."""
        event = self._create_mock_event()

        invoice_payment_failed(event)

        mock_mail.assert_called_once()
        call_args = mock_mail.call_args
        self.assertIn("Payment Failed", call_args[0][0])
        self.assertIn("in_failed_123", call_args[0][1])

    def test_invoice_failed_skips_already_processed(self):
        """Test that duplicate events are skipped."""
        event = self._create_mock_event()
        _mark_webhook_processed(event.id)

        with mock.patch("apps.subscriptions.webhooks.mail_admins") as mock_mail:
            invoice_payment_failed(event)
            mock_mail.assert_not_called()


class SubscriptionDeletedWebhookTest(TestCase):
    """Test customer.subscription.deleted webhook handler."""

    def setUp(self):
        self.customer = create_customer()

    def _create_mock_event(self):
        """Create a mock subscription.deleted event."""
        event = mock.MagicMock()
        event.id = "evt_sub_deleted_123"
        event.type = "customer.subscription.deleted"
        event.data = {
            "object": {
                "id": "sub_deleted_123",
                "customer": self.customer.id,
            }
        }
        return event

    @mock.patch("apps.subscriptions.webhooks.mail_admins")
    @mock.patch("apps.subscriptions.webhooks.Subscription.sync_from_stripe_data")
    def test_subscription_deleted_notifies_admins(self, mock_sync, mock_mail):
        """Test that admins are notified when subscription is deleted."""
        event = self._create_mock_event()

        subscription_deleted(event)

        mock_mail.assert_called_once()
        call_args = mock_mail.call_args
        self.assertIn("Subscription Cancelled", call_args[0][0])

    def test_subscription_deleted_skips_already_processed(self):
        """Test that duplicate events are skipped."""
        event = self._create_mock_event()
        _mark_webhook_processed(event.id)

        with mock.patch("apps.subscriptions.webhooks.mail_admins") as mock_mail:
            subscription_deleted(event)
            mock_mail.assert_not_called()


@override_settings(STRIPE_WEBHOOK_SECRET="whsec_test_secret")
class StripeWebhookEndpointTest(TestCase):
    def test_rejects_invalid_signature(self):
        response = self.client.post(
            reverse("subscriptions:stripe_webhook"),
            data=b"{}",
            content_type="application/json",
            HTTP_STRIPE_SIGNATURE="bad",
        )
        self.assertEqual(response.status_code, 400)

    @mock.patch("apps.subscriptions.views.webhook_views.get_stripe_module")
    def test_dispatches_verified_event(self, mock_stripe):
        event = mock.MagicMock()
        event.__getitem__.side_effect = lambda key: "invoice.paid" if key == "type" else None
        mock_stripe.return_value.Webhook.construct_event.return_value = event
        mock_stripe.return_value.error.SignatureVerificationError = Exception

        with mock.patch(
            "apps.subscriptions.views.webhook_views.WEBHOOK_HANDLERS", {"invoice.paid": mock.Mock()}
        ) as handlers:
            response = self.client.post(
                reverse("subscriptions:stripe_webhook"),
                data=b'{"id":"evt_1"}',
                content_type="application/json",
                HTTP_STRIPE_SIGNATURE="sig",
            )
            self.assertEqual(response.status_code, 200)
            handlers["invoice.paid"].assert_called_once_with(event)
