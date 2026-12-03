from django.conf import settings
from django.db import models
from django_prometheus.models import ExportModelOperationsMixin


# This is a Stripe Product
class MemberTier(ExportModelOperationsMixin("kiosk"), models.Model):
    """A membership tier that a member can be billed for."""

    id = models.AutoField(primary_key=True)
    name = models.CharField("Name", max_length=150, unique=True)
    description = models.CharField("Description", max_length=250, unique=True)
    stripe_id = models.CharField("Stripe Id", max_length=100, unique=True)
    visible = models.BooleanField("Is this plan visible to members?", default=True)
    featured = models.BooleanField("Is this plan featured?", default=False)

    def __str__(self):
        return f"{self.name}{' (hidden)' if not self.visible else ''}{' (featured)' if self.featured else ''} - Stripe ID: {self.stripe_id}"

    def get_object(self):
        plans = []

        for plan in self.plans.filter(visible=True):
            plans.append(plan.get_object())

        return {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "featured": self.featured,
            "plans": plans,
        }


# This is a Stripe Price
class PaymentPlan(ExportModelOperationsMixin("payment-plan"), models.Model):
    """A Membership Plan that specifies how a member is billed for a member tier."""

    BILLING_PERIODS = [("Month", "month"), ("Week", "week"), ("Day", "day")]

    id = models.AutoField(primary_key=True)
    name = models.CharField("Name", max_length=50)
    stripe_id = models.CharField("Stripe Id", max_length=100, unique=True)
    member_tier = models.ForeignKey(
        MemberTier, on_delete=models.CASCADE, related_name="plans"
    )
    visible = models.BooleanField("Is this plan visible to members?", default=True)
    currency = models.CharField(
        "Three letter ISO currency code.", max_length=3, default="aud"
    )
    cost = models.IntegerField("The cost in cents for this membership plan.")
    interval_count = models.IntegerField(
        "How frequently the price is charged at (per billing interval)."
    )
    interval = models.CharField(choices=BILLING_PERIODS, max_length=10)

    def __str__(self):
        return f"{self.name} {self.member_tier.name}{' (hidden)' if not self.visible else ''} - Stripe ID: {self.stripe_id}"

    def get_object(self):
        return {
            "id": self.id,
            "name": self.name,
            "currency": self.currency,
            "cost": self.cost,
            "intervalAmount": self.interval_count,
            "interval": self.interval,
        }


class PriceChange(ExportModelOperationsMixin("price-change"), models.Model):
    """An admin initiated move of all subscriptions on a PaymentPlan to a new Stripe Price."""

    STATUS_PENDING = "pending"
    STATUS_RUNNING = "running"
    STATUS_COMPLETED = "completed"
    STATUS_FAILED = "failed"
    STATUS_CHOICES = [
        (STATUS_PENDING, "Pending"),
        (STATUS_RUNNING, "Running"),
        (STATUS_COMPLETED, "Completed"),
        (STATUS_FAILED, "Failed"),
    ]

    id = models.AutoField(primary_key=True)
    plan = models.ForeignKey(
        PaymentPlan, on_delete=models.CASCADE, related_name="price_changes"
    )
    old_price_id = models.CharField("Old Stripe Price Id", max_length=100)
    new_price_id = models.CharField("New Stripe Price Id", max_length=100)
    old_cost = models.IntegerField("Old cost in cents")
    new_cost = models.IntegerField("New cost in cents")
    initiated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    status = models.CharField(
        max_length=20, choices=STATUS_CHOICES, default=STATUS_PENDING
    )
    total = models.IntegerField(default=0)
    succeeded = models.IntegerField(default=0)
    skipped = models.IntegerField(default=0)
    failed = models.IntegerField(default=0)
    errors = models.JSONField(default=list, blank=True)
    created = models.DateTimeField(auto_now_add=True)
    finished = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f"{self.plan.name}: {self.old_price_id} -> {self.new_price_id} ({self.status})"

    def get_object(self):
        return {
            "id": self.id,
            "planId": self.plan_id,
            "oldPriceId": self.old_price_id,
            "newPriceId": self.new_price_id,
            "oldCost": self.old_cost / 100,
            "newCost": self.new_cost / 100,
            "initiatedBy": (
                self.initiated_by.get_full_name() if self.initiated_by else None
            ),
            "status": self.status,
            "total": self.total,
            "succeeded": self.succeeded,
            "skipped": self.skipped,
            "failed": self.failed,
            "errors": self.errors,
            "created": self.created,
            "finished": self.finished,
        }
