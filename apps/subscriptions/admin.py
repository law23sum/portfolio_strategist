from django.contrib import admin

from .models import PaymentRecord, ProcessedWebhookEvent


@admin.register(PaymentRecord)
class PaymentRecordAdmin(admin.ModelAdmin):
    list_display = ("user", "kind", "status", "plan_key", "amount_total", "currency", "created_at")
    list_filter = ("kind", "status")
    search_fields = ("user__email", "stripe_checkout_session_id", "stripe_subscription_id", "plan_key")
    readonly_fields = (
        "user",
        "stripe_checkout_session_id",
        "stripe_payment_intent_id",
        "stripe_subscription_id",
        "stripe_customer_id",
        "stripe_price_id",
        "plan_key",
        "kind",
        "amount_total",
        "currency",
        "created_at",
        "updated_at",
    )


@admin.register(ProcessedWebhookEvent)
class ProcessedWebhookEventAdmin(admin.ModelAdmin):
    list_display = ("event_id", "event_type", "processed_at")
    search_fields = ("event_id", "event_type")
    readonly_fields = ("event_id", "event_type", "processed_at")
