# Payments

The Portfolio Strategist uses Stripe Checkout for subscriptions and one-time purchases, Stripe Billing for recurring plans, and the Customer Portal for self-serve billing changes. Access is granted from verified webhooks, not from the browser success page alone.

Pricing amounts are not stored in this repository. Create Products and Prices in the Stripe Dashboard, then set the Price IDs in environment variables.

## Required environment variables

| Variable | Purpose |
| --- | --- |
| `STRIPE_SECRET_KEY` | Server-side Stripe secret key. Use a live key in production (`sk_live_...`). |
| `STRIPE_PUBLISHABLE_KEY` | Publishable key for any Stripe.js UI (`pk_live_...`). |
| `STRIPE_WEBHOOK_SECRET` | Signing secret for the webhook endpoint (`whsec_...`). |
| `STRIPE_LIVE_MODE` | `True` in production. Production settings default this to `True`. |

The app also accepts the existing dj-stripe names `STRIPE_LIVE_SECRET_KEY`, `STRIPE_LIVE_PUBLIC_KEY`, and `DJSTRIPE_WEBHOOK_SECRET`. Prefer the canonical names above.

### Plan catalog

Set only the plans you want to sell. Unset prices are hidden from checkout.

| Variable | Plan |
| --- | --- |
| `STRIPE_PRICE_BUDGETING_MONTHLY` | Budgeting, billed monthly |
| `STRIPE_PRICE_BUDGETING_BIANNUAL` | Budgeting, billed every 6 months |
| `STRIPE_PRICE_BUDGETING_ANNUAL` | Budgeting, billed yearly |
| `STRIPE_PRICE_DEBT_MONTHLY` | Debt Repayment, billed monthly |
| `STRIPE_PRICE_DEBT_BIANNUAL` | Debt Repayment, billed every 6 months |
| `STRIPE_PRICE_DEBT_ANNUAL` | Debt Repayment, billed yearly |
| `STRIPE_PRICE_RETIREMENT_MONTHLY` | Retirement & Investment, billed monthly |
| `STRIPE_PRICE_RETIREMENT_BIANNUAL` | Retirement & Investment, billed every 6 months |
| `STRIPE_PRICE_RETIREMENT_ANNUAL` | Retirement & Investment, billed yearly |
| `STRIPE_PRICE_AI_INSIGHTS` | Optional one-time AI insights pack |

Optional:

- `STRIPE_PRICING_TABLE_ID` — used only when no catalog Price IDs are set
- `STRIPE_AUTOMATIC_TAX` — set `True` only after Stripe Tax registrations are active

Never commit real keys. Copy `.env.example` and fill in values locally or in the host environment.

## Checkout and billing flows

1. A signed-in user chooses a plan on `/pricing/` or `/subscriptions/`.
2. The server looks up the Price ID from the environment and creates a Stripe Checkout Session. The client never sends an amount.
3. Stripe hosts payment collection.
4. Webhooks record the payment and, for subscriptions, attach the Stripe subscription to the user.
5. The user can open **Manage billing** to reach the Customer Portal for upgrades, payment methods, invoices, and cancellation.

## Register the webhook endpoint

1. Open [Stripe Dashboard → Developers → Webhooks](https://dashboard.stripe.com/webhooks).
2. Add an endpoint:
   - Production: `https://theportfoliostrategist.net/subscriptions/stripe/webhook/`
   - The existing dj-stripe endpoint at `/stripe/webhook/<uuid>/` also remains available.
3. Subscribe to:
   - `checkout.session.completed`
   - `checkout.session.async_payment_succeeded`
   - `checkout.session.async_payment_failed`
   - `customer.subscription.created`
   - `customer.subscription.updated`
   - `customer.subscription.deleted`
   - `invoice.paid`
   - `invoice.payment_failed`
   - `charge.refunded`
   - `charge.dispute.created`
4. Copy the endpoint signing secret into `STRIPE_WEBHOOK_SECRET`.
5. Enable the Customer Portal at [Dashboard → Settings → Billing → Customer portal](https://dashboard.stripe.com/settings/billing/portal). Allow plan changes, payment method updates, invoice history, and cancellation.

## Go-live checklist

1. Activate the Stripe account for Omnific LLC and complete identity and bank verification.
2. Create one Product per plan family (Budgeting, Debt Repayment, Retirement & Investment) and attach the recurring Prices. Create a separate Product for the one-time AI insights pack if you sell it.
3. Set live Price IDs in the production environment. Do not hardcode amounts in the app.
4. Set `STRIPE_SECRET_KEY`, `STRIPE_PUBLISHABLE_KEY`, and `STRIPE_WEBHOOK_SECRET` from the live Dashboard.
5. Confirm `STRIPE_LIVE_MODE=True` and that production is serving HTTPS.
6. Register the live webhook endpoint and confirm a test event is accepted.
7. Enable the Customer Portal and confirm return URL points at the subscription page.
8. If you will collect US or EU tax, finish Stripe Tax registrations before setting `STRIPE_AUTOMATIC_TAX=True`. Stripe collects no tax until a registration is active.
9. Run a live Checkout for each plan you intend to sell, confirm the webhook grants access, then refund the charge if it was only a verification purchase.
10. Confirm failed-payment and cancellation emails reach the account admins.

## Local development

Use live keys only in production. For local work, test keys still work if you set `STRIPE_LIVE_MODE=False` and use `sk_test_` / `pk_test_` values. The payment code path is the same.
