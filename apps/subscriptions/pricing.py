"""
Configurable Stripe plan catalog for The Portfolio Strategist.

Price IDs are never hardcoded. Each plan reads a Stripe Price ID from the
environment (STRIPE_PRICE_<PLAN>). Amounts live on the Stripe Price objects
created in the Dashboard.

The default catalog matches the product's existing plan families:
Budgeting, Debt Repayment, and Retirement & Investment, each with monthly,
bi-annual, and annual billing, plus an optional one-time AI insights pack.
"""

from dataclasses import dataclass
from enum import Enum
from typing import Dict, List, Optional

from django.conf import settings


class PriceType(Enum):
    """Types of Stripe prices."""

    SUBSCRIPTION = "subscription"
    ONE_TIME = "one_time"


@dataclass
class PriceConfig:
    """Configuration for a Stripe price."""

    key: str
    env_var: str
    display_name: str
    plan_family: str
    description: str
    features: List[str]
    price_type: PriceType
    interval: Optional[str] = None  # "month", "biannual", "year", or None for one-time
    interval_label: str = ""

    @property
    def price_id(self) -> str:
        """Get the price ID from settings/environment."""
        return getattr(settings, self.env_var, "") or ""

    @property
    def is_configured(self) -> bool:
        """Check if this price has been configured with a valid ID."""
        return validate_price_id(self.price_id)


BUDGETING_FEATURES = [
    "Core categories: earnings, retirement, insurance, debt, investments, assets, credit score",
    "Create and report on financial records",
    "Budgeting tools with spending tracking",
    "Customizable templates and goal tracking",
]
DEBT_FEATURES = [
    "Includes all Budgeting features",
    "Create, aggregate, and report",
    "Debt management for student loans, credit cards, and mortgages",
    "Payment strategies and interest rate tracking",
]
RETIREMENT_FEATURES = [
    "Includes all Budgeting and Debt Repayment features",
    "Create, aggregate, report, and predict",
    "Retirement accounts: IRAs, 401(k)s, pension plans",
    "Investments: stocks, bonds, mutual funds",
    "AI-driven insights and market trend predictions",
]


def _subscription_price(
    key: str,
    env_var: str,
    display_name: str,
    plan_family: str,
    description: str,
    features: List[str],
    interval: str,
    interval_label: str,
) -> PriceConfig:
    return PriceConfig(
        key=key,
        env_var=env_var,
        display_name=display_name,
        plan_family=plan_family,
        description=description,
        features=features,
        price_type=PriceType.SUBSCRIPTION,
        interval=interval,
        interval_label=interval_label,
    )


PRICE_CONFIGS: List[PriceConfig] = [
    _subscription_price(
        "budgeting_monthly",
        "STRIPE_PRICE_BUDGETING_MONTHLY",
        "Budgeting Monthly",
        "Budgeting",
        "Core budgeting, records, and reports.",
        BUDGETING_FEATURES,
        "month",
        "per month",
    ),
    _subscription_price(
        "budgeting_biannual",
        "STRIPE_PRICE_BUDGETING_BIANNUAL",
        "Budgeting Bi-Annual",
        "Budgeting",
        "Core budgeting, records, and reports.",
        BUDGETING_FEATURES,
        "biannual",
        "every 6 months",
    ),
    _subscription_price(
        "budgeting_annual",
        "STRIPE_PRICE_BUDGETING_ANNUAL",
        "Budgeting Annual",
        "Budgeting",
        "Core budgeting, records, and reports.",
        BUDGETING_FEATURES,
        "year",
        "per year",
    ),
    _subscription_price(
        "debt_monthly",
        "STRIPE_PRICE_DEBT_MONTHLY",
        "Debt Repayment Monthly",
        "Debt Repayment",
        "Budgeting plus debt payoff planning.",
        DEBT_FEATURES,
        "month",
        "per month",
    ),
    _subscription_price(
        "debt_biannual",
        "STRIPE_PRICE_DEBT_BIANNUAL",
        "Debt Repayment Bi-Annual",
        "Debt Repayment",
        "Budgeting plus debt payoff planning.",
        DEBT_FEATURES,
        "biannual",
        "every 6 months",
    ),
    _subscription_price(
        "debt_annual",
        "STRIPE_PRICE_DEBT_ANNUAL",
        "Debt Repayment Annual",
        "Debt Repayment",
        "Budgeting plus debt payoff planning.",
        DEBT_FEATURES,
        "year",
        "per year",
    ),
    _subscription_price(
        "retirement_monthly",
        "STRIPE_PRICE_RETIREMENT_MONTHLY",
        "Retirement & Investment Monthly",
        "Retirement & Investment",
        "Full planning suite with AI insights.",
        RETIREMENT_FEATURES,
        "month",
        "per month",
    ),
    _subscription_price(
        "retirement_biannual",
        "STRIPE_PRICE_RETIREMENT_BIANNUAL",
        "Retirement & Investment Bi-Annual",
        "Retirement & Investment",
        "Full planning suite with AI insights.",
        RETIREMENT_FEATURES,
        "biannual",
        "every 6 months",
    ),
    _subscription_price(
        "retirement_annual",
        "STRIPE_PRICE_RETIREMENT_ANNUAL",
        "Retirement & Investment Annual",
        "Retirement & Investment",
        "Full planning suite with AI insights.",
        RETIREMENT_FEATURES,
        "year",
        "per year",
    ),
    PriceConfig(
        key="ai_insights",
        env_var="STRIPE_PRICE_AI_INSIGHTS",
        display_name="AI Insights Pack",
        plan_family="Add-on",
        description="One-time pack of AI portfolio and retirement insights.",
        features=[
            "One-time purchase",
            "AI-driven portfolio commentary",
            "Does not replace a subscription",
        ],
        price_type=PriceType.ONE_TIME,
        interval_label="one-time",
    ),
]

_PRICE_BY_KEY: Dict[str, PriceConfig] = {p.key: p for p in PRICE_CONFIGS}
_PRICE_BY_ENV_VAR: Dict[str, PriceConfig] = {p.env_var: p for p in PRICE_CONFIGS}


def get_price_config(key: str) -> Optional[PriceConfig]:
    """Get price configuration by key."""
    return _PRICE_BY_KEY.get(key)


def get_price_id(key: str) -> Optional[str]:
    """Get the Stripe Price ID for a given price key."""
    config = get_price_config(key)
    if config and config.is_configured:
        return config.price_id
    return None


def get_configured_prices(price_type: Optional[PriceType] = None) -> List[PriceConfig]:
    """Get all prices that have been configured with valid Stripe IDs."""
    prices = [p for p in PRICE_CONFIGS if p.is_configured]
    if price_type:
        prices = [p for p in prices if p.price_type == price_type]
    return prices


def get_subscription_prices() -> List[PriceConfig]:
    """Get all configured subscription prices."""
    return get_configured_prices(PriceType.SUBSCRIPTION)


def get_one_time_prices() -> List[PriceConfig]:
    """Get all configured one-time prices."""
    return get_configured_prices(PriceType.ONE_TIME)


def get_price_config_for_price_id(price_id: str) -> Optional[PriceConfig]:
    """Look up a catalog entry by Stripe Price ID."""
    if not price_id:
        return None
    for config in PRICE_CONFIGS:
        if config.price_id == price_id:
            return config
    return None


def is_allowed_price_id(price_id: str) -> bool:
    """Return True only when the price ID is in the configured catalog."""
    config = get_price_config_for_price_id(price_id)
    return bool(config and config.is_configured)


def is_subscription_price(price_id: str) -> bool:
    """Check if a price ID corresponds to a subscription price."""
    config = get_price_config_for_price_id(price_id)
    if config:
        return config.price_type == PriceType.SUBSCRIPTION
    return True


def validate_price_id(price_id: Optional[str]) -> bool:
    """Validate that a price ID is in the expected Stripe format."""
    if not price_id:
        return False
    return price_id.startswith("price_") and len(price_id) > 6


def get_all_configured_price_ids() -> List[str]:
    """Get all configured Stripe Price IDs."""
    return [p.price_id for p in PRICE_CONFIGS if p.is_configured]


def resolve_checkout_price_id(plan_key: Optional[str] = None, price_id: Optional[str] = None) -> str:
    """
    Resolve a checkout request to a configured Stripe Price ID.

    Clients may send a plan key or a Price ID, but the server only accepts
    prices that are present in the environment-configured catalog.
    """
    if plan_key:
        resolved = get_price_id(plan_key)
        if not resolved:
            raise ValueError(f"Plan '{plan_key}' is not configured.")
        return resolved
    if price_id and is_allowed_price_id(price_id):
        return price_id
    raise ValueError("A configured plan key or Price ID is required.")
