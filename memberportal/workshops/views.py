import uuid
from datetime import timedelta
from django.core.exceptions import ValidationError
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import (
    WorkshopCategory,
    WorkshopSession,
    Booking,
    GeneralQueue,
    Notification,
)
from .serializers import (
    WorkshopCategorySerializer,
    WorkshopSessionSerializer,
    BookingParticipantSerializer,
    NotificationSerializer,
)
from .services import (
    book_session,
    cancel_booking,
    mark_attendance,
    publish_session,
)

from rest_framework.authentication import SessionAuthentication


class CsrfExemptSessionAuthentication(SessionAuthentication):
    def enforce_csrf(self, request):
        return


class WorkshopBaseView(APIView):
    authentication_classes = [CsrfExemptSessionAuthentication]
    permission_classes = [IsAuthenticated]


class WorkshopOverviewView(WorkshopBaseView):
    """Hämtar översikt: alla kategorier med köstatus + alla kommande publicerade pass."""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        categories = WorkshopCategory.objects.all()
        sessions = WorkshopSession.objects.filter(
            is_published=True,
            end_time__gte=timezone.now(),
        ).select_related("category", "leader", "required_badge")

        return Response(
            {
                "categories": WorkshopCategorySerializer(
                    categories, many=True, context={"request": request}
                ).data,
                "sessions": WorkshopSessionSerializer(
                    sessions, many=True, context={"request": request}
                ).data,
            }
        )


class BookSessionView(WorkshopBaseView):
    """Bokar ordinarie plats eller reservplats på ett pass."""

    permission_classes = [IsAuthenticated]

    def post(self, request, session_id):
        try:
            booking = book_session(request.user, session_id)
            return Response(
                {
                    "id": booking.id,
                    "status": booking.status,
                    "message": "Bokning genomförd.",
                },
                status=status.HTTP_201_CREATED,
            )
        except ValidationError as e:
            return Response(
                {"error": e.message if hasattr(e, "message") else str(e)},
                status=status.HTTP_400_BAD_REQUEST,
            )


class CancelBookingView(WorkshopBaseView):
    """Avbokar en befintlig plats."""

    permission_classes = [IsAuthenticated]

    def post(self, request, booking_id):
        try:
            cancel_booking(booking_id, user=request.user)
            return Response({"message": "Bokningen har avbokats."})
        except ValidationError as e:
            return Response(
                {"error": e.message if hasattr(e, "message") else str(e)},
                status=status.HTTP_400_BAD_REQUEST,
            )


class GeneralQueueView(WorkshopBaseView):
    """Ställ sig i (POST) eller lämna (DELETE) den generella förturskön för en kategori."""

    permission_classes = [IsAuthenticated]

    def post(self, request, category_id):
        category = get_object_or_404(WorkshopCategory, id=category_id)
        GeneralQueue.objects.get_or_create(category=category, user=request.user)
        return Response(
            {"message": f"Du står nu i kön för {category.name}."},
            status=status.HTTP_201_CREATED,
        )

    def delete(self, request, category_id):
        category = get_object_or_404(WorkshopCategory, id=category_id)
        GeneralQueue.objects.filter(category=category, user=request.user).delete()
        return Response({"message": f"Du har lämnat kön för {category.name}."})


class NotificationListView(WorkshopBaseView):
    """Hämtar användarens notiser."""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        notifications = Notification.objects.filter(user=request.user)[:30]
        return Response(NotificationSerializer(notifications, many=True).data)


class NotificationReadView(WorkshopBaseView):
    """Markerar en notis som läst."""

    permission_classes = [IsAuthenticated]

    def post(self, request, notification_id):
        notif = get_object_or_404(Notification, id=notification_id, user=request.user)
        notif.is_read = True
        notif.save(update_fields=["is_read"])
        return Response({"message": "Markerad som läst."})


class SessionParticipantsView(WorkshopBaseView):
    """Deltagarlista för ansvarig ledare eller admin."""

    permission_classes = [IsAuthenticated]

    def get(self, request, session_id):
        session = get_object_or_404(WorkshopSession, id=session_id)
        if not (request.user.is_staff or session.leader == request.user):
            return Response(
                {"error": "Saknar behörighet."}, status=status.HTTP_403_FORBIDDEN
            )

        bookings = session.bookings.exclude(
            status=Booking.Status.CANCELLED
        ).select_related("user")
        return Response(BookingParticipantSerializer(bookings, many=True).data)


class MarkAttendanceView(WorkshopBaseView):
    """Ledare/admin bockar av Deltagit (true) eller Utebliven (false)."""

    permission_classes = [IsAuthenticated]

    def post(self, request, booking_id):
        booking = get_object_or_404(Booking, id=booking_id)
        if not (request.user.is_staff or booking.session.leader == request.user):
            return Response(
                {"error": "Saknar behörighet."}, status=status.HTTP_403_FORBIDDEN
            )

        attended = bool(request.data.get("attended", True))
        mark_attendance(booking.id, attended=attended, leader_user=request.user)
        return Response({"message": "Närvaro uppdaterad."})


class CreateSessionView(WorkshopBaseView):
    """Skapar ett enskilt pass eller en återkommande serie (weekly / biweekly / monthly)."""

    permission_classes = [IsAuthenticated]

    def post(self, request):
        if not request.user.is_staff:
            return Response(
                {"error": "Endast admin/ledare kan skapa pass."},
                status=status.HTTP_403_FORBIDDEN,
            )

        data = request.data.copy()
        repeat = data.pop("repeat", "none")  # none, weekly, biweekly, monthly
        repeat_count = int(data.pop("repeat_count", 1))
        publish_now = bool(data.pop("publish_now", False))

        serializer = WorkshopSessionSerializer(data=data, context={"request": request})
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        series_id = uuid.uuid4() if repeat != "none" and repeat_count > 1 else None
        created_sessions = []

        base_start = serializer.validated_data["start_time"]
        base_end = serializer.validated_data["end_time"]

        for i in range(max(1, repeat_count)):
            if repeat == "weekly":
                delta = timedelta(weeks=i)
            elif repeat == "biweekly":
                delta = timedelta(weeks=2 * i)
            elif repeat == "monthly":
                delta = timedelta(days=28 * i)
            else:
                delta = timedelta(0)

            session = WorkshopSession.objects.create(
                **{
                    **serializer.validated_data,
                    "start_time": base_start + delta,
                    "end_time": base_end + delta,
                    "series_id": series_id,
                    "is_published": False,
                }
            )
            if publish_now:
                publish_session(session.id)
                session.refresh_from_db()
            created_sessions.append(session)

        return Response(
            WorkshopSessionSerializer(
                created_sessions, many=True, context={"request": request}
            ).data,
            status=status.HTTP_201_CREATED,
        )
