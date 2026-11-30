from django.urls import path
from . import views

urlpatterns = [
    path("overview/", views.WorkshopOverviewView.as_view(), name="workshop_overview"),
    path("sessions/create/", views.CreateSessionView.as_view(), name="workshop_create"),
    path(
        "sessions/<int:session_id>/book/",
        views.BookSessionView.as_view(),
        name="workshop_book",
    ),
    path(
        "sessions/<int:session_id>/participants/",
        views.SessionParticipantsView.as_view(),
        name="workshop_participants",
    ),
    path(
        "bookings/<int:booking_id>/cancel/",
        views.CancelBookingView.as_view(),
        name="workshop_cancel",
    ),
    path(
        "bookings/<int:booking_id>/attendance/",
        views.MarkAttendanceView.as_view(),
        name="workshop_attendance",
    ),
    path(
        "categories/<int:category_id>/queue/",
        views.GeneralQueueView.as_view(),
        name="workshop_queue",
    ),
    path(
        "notifications/",
        views.NotificationListView.as_view(),
        name="workshop_notifications",
    ),
    path(
        "notifications/<int:notification_id>/read/",
        views.NotificationReadView.as_view(),
        name="workshop_notification_read",
    ),
    path(
        "leader/sessions/",
        views.LeaderSessionsView.as_view(),
        name="workshop-leader-sessions",
    ),
    path(
        "categories/create/",
        views.CreateCategoryView.as_view(),
        name="workshop_category_create",
    ),
]
