from django.contrib import admin
from .models import (
    WorkshopCategory,
    UserQualification,
    WorkshopSession,
    Booking,
    GeneralQueue,
    Notification,
)


@admin.register(WorkshopCategory)
class WorkshopCategoryAdmin(admin.ModelAdmin):
    list_display = ("name", "slug", "is_general_intro")
    prepopulated_fields = {"slug": ("name",)}


@admin.register(UserQualification)
class UserQualificationAdmin(admin.ModelAdmin):
    list_display = ("user", "category", "granted_at", "granted_by")
    list_filter = ("category",)


@admin.register(WorkshopSession)
class WorkshopSessionAdmin(admin.ModelAdmin):
    list_display = (
        "category",
        "start_time",
        "room",
        "max_seats",
        "is_published",
        "priority_phase",
    )
    list_filter = ("category", "is_published", "priority_phase")


@admin.register(Booking)
class BookingAdmin(admin.ModelAdmin):
    list_display = ("session", "user", "status", "created_at", "reminder_sent")
    list_filter = ("status", "session__category")


@admin.register(GeneralQueue)
class GeneralQueueAdmin(admin.ModelAdmin):
    list_display = ("category", "user", "joined_at")
    list_filter = ("category",)


@admin.register(Notification)
class NotificationAdmin(admin.ModelAdmin):
    list_display = ("user", "is_read", "created_at")
    list_filter = ("is_read",)
