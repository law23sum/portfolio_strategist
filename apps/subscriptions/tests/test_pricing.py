"""Tests for the environment-configured Stripe plan catalog."""

from django.test import SimpleTestCase, override_settings

from apps.subscriptions.pricing import (
    PRICE_CONFIGS,
    PriceConfig,
    PriceType,
    get_configured_prices,
    get_one_time_prices,
    get_price_config,
    get_price_id,
    get_subscription_prices,
    is_allowed_price_id,
    is_subscription_price,
    resolve_checkout_price_id,
    validate_price_id,
)


class PriceConfigTest(SimpleTestCase):
    def test_price_config_creation(self):
        config = PriceConfig(
            key="test_plan",
            env_var="STRIPE_PRICE_TEST",
            display_name="Test Plan",
            plan_family="Test",
            description="Test",
            features=[],
            price_type=PriceType.SUBSCRIPTION,
            interval="month",
        )
        self.assertEqual(config.key, "test_plan")
        self.assertEqual(config.price_type, PriceType.SUBSCRIPTION)

    @override_settings(STRIPE_PRICE_BUDGETING_MONTHLY="price_test123")
    def test_price_config_gets_price_id(self):
        config = get_price_config("budgeting_monthly")
        self.assertEqual(config.price_id, "price_test123")
        self.assertTrue(config.is_configured)

    @override_settings(STRIPE_PRICE_BUDGETING_MONTHLY="")
    def test_is_configured_returns_false_for_empty(self):
        self.assertFalse(get_price_config("budgeting_monthly").is_configured)


class ValidatePriceIdTest(SimpleTestCase):
    def test_valid_price_id(self):
        self.assertTrue(validate_price_id("price_1234567890"))

    def test_invalid_price_id_wrong_prefix(self):
        self.assertFalse(validate_price_id("prod_1234567890"))

    def test_invalid_price_id_empty(self):
        self.assertFalse(validate_price_id(""))
        self.assertFalse(validate_price_id(None))


class CatalogLookupTest(SimpleTestCase):
    def test_get_existing_price_config(self):
        config = get_price_config("budgeting_monthly")
        self.assertIsNotNone(config)
        self.assertEqual(config.plan_family, "Budgeting")

    def test_get_nonexistent_price_config(self):
        self.assertIsNone(get_price_config("nonexistent_plan"))

    @override_settings(STRIPE_PRICE_BUDGETING_MONTHLY="price_budget_monthly_123")
    def test_get_configured_price_id(self):
        self.assertEqual(get_price_id("budgeting_monthly"), "price_budget_monthly_123")

    @override_settings(STRIPE_PRICE_BUDGETING_MONTHLY="")
    def test_get_unconfigured_price_id(self):
        self.assertIsNone(get_price_id("budgeting_monthly"))

    @override_settings(
        STRIPE_PRICE_BUDGETING_MONTHLY="price_budget_m",
        STRIPE_PRICE_AI_INSIGHTS="price_ai_pack",
    )
    def test_get_configured_prices_by_type(self):
        subscription_keys = [p.key for p in get_configured_prices(PriceType.SUBSCRIPTION)]
        one_time_keys = [p.key for p in get_configured_prices(PriceType.ONE_TIME)]
        self.assertIn("budgeting_monthly", subscription_keys)
        self.assertIn("ai_insights", one_time_keys)
        self.assertTrue(all(p.price_type == PriceType.SUBSCRIPTION for p in get_subscription_prices()))
        self.assertTrue(all(p.price_type == PriceType.ONE_TIME for p in get_one_time_prices()))

    @override_settings(STRIPE_PRICE_BUDGETING_MONTHLY="price_sub_123")
    def test_subscription_price_returns_true(self):
        self.assertTrue(is_subscription_price("price_sub_123"))
        self.assertTrue(is_allowed_price_id("price_sub_123"))

    @override_settings(STRIPE_PRICE_AI_INSIGHTS="price_onetime_123")
    def test_one_time_price_returns_false(self):
        self.assertFalse(is_subscription_price("price_onetime_123"))

    def test_unknown_price_is_rejected(self):
        self.assertFalse(is_allowed_price_id("price_unknown_123"))

    @override_settings(STRIPE_PRICE_DEBT_ANNUAL="price_debt_annual")
    def test_resolve_checkout_price_id_from_plan_key(self):
        self.assertEqual(resolve_checkout_price_id(plan_key="debt_annual"), "price_debt_annual")

    def test_resolve_checkout_price_id_rejects_unknown_price(self):
        with self.assertRaises(ValueError):
            resolve_checkout_price_id(price_id="price_not_in_catalog")


class PriceConfigsTest(SimpleTestCase):
    def test_all_configs_have_required_fields(self):
        for config in PRICE_CONFIGS:
            self.assertTrue(config.key)
            self.assertTrue(config.env_var.startswith("STRIPE_PRICE_"))
            self.assertTrue(config.display_name)
            self.assertIsInstance(config.price_type, PriceType)

    def test_subscription_configs_have_interval(self):
        for config in PRICE_CONFIGS:
            if config.price_type == PriceType.SUBSCRIPTION:
                self.assertIn(config.interval, ["month", "biannual", "year"])

    def test_unique_keys_and_env_vars(self):
        keys = [config.key for config in PRICE_CONFIGS]
        env_vars = [config.env_var for config in PRICE_CONFIGS]
        self.assertEqual(len(keys), len(set(keys)))
        self.assertEqual(len(env_vars), len(set(env_vars)))


class StripeSecretResolutionTest(SimpleTestCase):
    def test_djstripe_secret_falls_back_to_active_mode_key(self):
        from django.conf import settings
        from djstripe.settings import djstripe_settings

        self.assertTrue(settings.STRIPE_SECRET_KEY)
        self.assertEqual(djstripe_settings.STRIPE_SECRET_KEY, settings.STRIPE_SECRET_KEY)
        expected = settings.STRIPE_LIVE_SECRET_KEY if settings.STRIPE_LIVE_MODE else settings.STRIPE_TEST_SECRET_KEY
        self.assertEqual(settings.STRIPE_SECRET_KEY, expected)
