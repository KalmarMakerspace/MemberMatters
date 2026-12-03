import logging
import time

import stripe
from constance import config
from django.utils import timezone
from sentry_sdk import capture_exception

from membermatters.celeryapp import app

logger = logging.getLogger("api_admin_tools:tasks")

# Subscriptions in these states can't (and don't need to) be moved to a new price.
SKIPPED_SUBSCRIPTION_STATUSES = ("canceled", "incomplete_expired")
RATE_LIMIT_BACKOFF_SECONDS = 2


def _stripe_call(fn, *args, **kwargs):
    """Call a Stripe API method, backing off and retrying once if rate limited."""
    try:
        return fn(*args, **kwargs)
    except stripe.RateLimitError:
        time.sleep(RATE_LIMIT_BACKOFF_SECONDS)
        return fn(*args, **kwargs)


def migrate_subscription(change, profile) -> str:
    """
    Moves a single member's subscription to the change's new price.

    Returns "updated" or "skipped". Raises on failure.
    """
    tier_product_id = change.plan.member_tier.stripe_id
    subscription_id = profile.stripe_subscription_id

    subscription = _stripe_call(stripe.Subscription.retrieve, subscription_id)

    if subscription["status"] in SKIPPED_SUBSCRIPTION_STATUSES:
        return "skipped"

    tier_items = [
        item
        for item in subscription["items"]["data"]
        if item["price"]["product"] == tier_product_id
    ]

    if not tier_items:
        raise ValueError(
            f"Subscription has no item for the membership tier's product ({tier_product_id})."
        )

    items_to_update = [
        item for item in tier_items if item["price"]["id"] != change.new_price_id
    ]

    # Already on the new price (eg. a re-run), nothing to do.
    if not items_to_update:
        return "skipped"

    _stripe_call(
        stripe.Subscription.modify,
        subscription_id,
        items=[
            {"id": item["id"], "price": change.new_price_id} for item in items_to_update
        ],
        # the new price is charged from the next invoice, the current period is unaffected
        proration_behavior="none",
        idempotency_key=f"price-change-{change.id}-{subscription_id}",
    )

    previous_prices = ", ".join(item["price"]["id"] for item in items_to_update)
    profile.user.log_event(
        f"Membership price changed from {previous_prices} to {change.new_price_id} "
        f"({change.new_cost / 100:.2f} {change.plan.currency.upper()}), "
        "effective from the next payment.",
        "stripe",
    )

    return "updated"


def send_price_change_summary(change):
    from services.emails import send_email_to_admin

    plan = change.plan
    subject = f"Prisändring för {plan.name} ({plan.member_tier.name}) {change.get_status_display().lower()}"

    message = (
        f"Pris-ID: {change.old_price_id} → {change.new_price_id}. "
        f"Pris: {change.old_cost / 100:.2f} → {change.new_cost / 100:.2f} {plan.currency.upper()}. "
        f"Totalt: {change.total}, uppdaterade: {change.succeeded}, "
        f"överhoppade: {change.skipped}, misslyckade: {change.failed}."
    )

    if change.errors:
        error_lines = "; ".join(
            f"{error.get('member')} ({error.get('subscriptionId')}): {error.get('error')}"
            for error in change.errors
        )
        message += f" Fel: {error_lines}"

    try:
        send_email_to_admin(
            subject=subject,
            template_vars={"title": subject, "message": message},
        )
    except Exception as e:
        logger.error(f"Failed to send price change summary email: {e}")
        capture_exception(e)


@app.task
def apply_price_change(change_id):
    """Moves all subscriptions on a PaymentPlan to the PriceChange's new Stripe price."""
    from profile.models import Profile
    from .models import PriceChange

    change = PriceChange.objects.select_related(
        "plan", "plan__member_tier", "initiated_by"
    ).get(id=change_id)

    if change.status != PriceChange.STATUS_PENDING:
        logger.warning(
            f"Price change {change_id} is {change.status}, not pending. Ignoring."
        )
        return

    stripe.api_key = config.STRIPE_SECRET_KEY

    profiles = (
        Profile.objects.filter(membership_plan=change.plan)
        .exclude(stripe_subscription_id__isnull=True)
        .exclude(stripe_subscription_id="")
        .select_related("user")
    )

    change.status = PriceChange.STATUS_RUNNING
    change.total = profiles.count()
    change.save(update_fields=["status", "total"])

    try:
        for profile in profiles:
            try:
                result = migrate_subscription(change, profile)

                if result == "updated":
                    change.succeeded += 1
                else:
                    change.skipped += 1

            except Exception as e:
                capture_exception(e)
                logger.error(
                    f"Price change {change.id} failed for {profile.user.email} "
                    f"({profile.stripe_subscription_id}): {e}"
                )
                change.failed += 1
                change.errors.append(
                    {
                        "memberId": profile.user.id,
                        "member": profile.get_full_name(),
                        "subscriptionId": profile.stripe_subscription_id,
                        "error": str(e),
                    }
                )
                profile.user.log_event(
                    f"Failed to change membership price to {change.new_price_id}: {e}",
                    "stripe",
                )

            change.save(update_fields=["succeeded", "skipped", "failed", "errors"])

        change.status = PriceChange.STATUS_COMPLETED

    except Exception as e:
        capture_exception(e)
        logger.error(f"Price change {change.id} aborted: {e}")
        change.status = PriceChange.STATUS_FAILED

    change.finished = timezone.now()
    change.save(update_fields=["status", "finished"])

    summary = (
        f"Price change for plan {change.plan.name} {change.status}: "
        f"{change.succeeded} updated, {change.skipped} skipped, {change.failed} failed "
        f"of {change.total}."
    )
    logger.info(summary)
    if change.initiated_by:
        change.initiated_by.log_event(summary, "admin")

    send_price_change_summary(change)
