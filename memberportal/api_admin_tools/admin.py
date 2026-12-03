from django.contrib import admin
from .models import *


@admin.register(MemberTier)
class AdminLogAdmin(admin.ModelAdmin):
    pass


@admin.register(PaymentPlan)
class AdminLogAdmin(admin.ModelAdmin):
    pass


@admin.register(PriceChange)
class PriceChangeAdmin(admin.ModelAdmin):
    """Read-only audit log of price changes (created from the portal UI)."""

    list_display = (
        "created",
        "plan",
        "old_price_id",
        "new_price_id",
        "status",
        "total",
        "succeeded",
        "skipped",
        "failed",
        "initiated_by",
    )
    list_filter = ("status", "plan")
    search_fields = ("old_price_id", "new_price_id", "plan__name")
    ordering = ("-created",)
    list_select_related = ("plan", "plan__member_tier", "initiated_by")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False
