import uuid
from datetime import timedelta
from django.core.exceptions import ValidationError
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.text import slugify
from rest_framework import status
from rest_framework.authentication import SessionAuthentication
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import (
    Booking,
    GeneralQueue,
    Notification,
    WorkshopCategory,
    WorkshopSession,
)
from .serializers import (
    BookingParticipantSerializer,
    NotificationSerializer,
    WorkshopCategorySerializer,
    WorkshopSessionSerializer,
)
from .services import (
    book_session,
    cancel_booking,
    mark_attendance,
    publish_session,
)


class CsrfExemptSessionAuthentication(SessionAuthentication):
    def enforce_csrf(self, request):
        return


class WorkshopBaseView(APIView):
    authentication_classes = [CsrfExemptSessionAuthentication]
    permission_classes = [IsAuthenticated]


class WorkshopOverviewView(WorkshopBaseView):
    """Hämtar översikt: alla kategorier med köstatus + alla kommande publicerade pass."""

    def get(self, request):
        categories = WorkshopCategory.objects.all()
        sessions = WorkshopSession.objects.filter(
            is_published=True,
            end_time__gte=timezone.now(),
        ).select_related("category", "leader", "required_badge")

        is_leader = request.user.is_staff or request.user.led_workshops.exists()

        return Response(
            {
                "is_leader": is_leader,
                "is_staff": request.user.is_staff,
                "categories": WorkshopCategorySerializer(
                    categories, many=True, context={"request": request}
                ).data,
                "sessions": WorkshopSessionSerializer(
                    sessions, many=True, context={"request": request}
                ).data,
            }
        )


class LeaderSessionsView(WorkshopBaseView):
    """Hämtar alla pass (även opublicerade och avslutade) för ansvarig ledare eller admin."""

    def get(self, request):
        if not (request.user.is_staff or request.user.led_workshops.exists()):
            return Response(
                {"error": "Saknar behörighet."}, status=status.HTTP_403_FORBIDDEN
            )

        sessions = WorkshopSession.objects.select_related(
            "category", "leader", "required_badge"
        ).order_by("-start_time")

        if not request.user.is_staff:
            sessions = sessions.filter(leader=request.user)

        return Response(
            WorkshopSessionSerializer(
                sessions, many=True, context={"request": request}
            ).data
        )


class BookSessionView(WorkshopBaseView):
    """Bokar ordinarie plats eller reservplats på ett pass."""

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

    def get(self, request):
        notifications = Notification.objects.filter(user=request.user)[:30]
        return Response(NotificationSerializer(notifications, many=True).data)


class NotificationReadView(WorkshopBaseView):
    """Markerar en notis som läst."""

    def post(self, request, notification_id):
        notif = get_object_or_404(Notification, id=notification_id, user=request.user)
        notif.is_read = True
        notif.save(update_fields=["is_read"])
        return Response({"message": "Markerad som läst."})


class SessionParticipantsView(WorkshopBaseView):
    """Deltagarlista för ansvarig ledare eller admin."""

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

    def post(self, request, booking_id):
        booking = get_object_or_404(Booking, id=booking_id)
        if not (request.user.is_staff or booking.session.leader == request.user):
            return Response(
                {"error": "Saknar behörighet."}, status=status.HTTP_403_FORBIDDEN
            )

        attended = bool(request.data.get("attended", True))
        mark_attendance(booking.id, attended=attended, leader_user=request.user)
        return Response({"message": "Närvaro uppdaterad."})


class CreateCategoryView(WorkshopBaseView):
    """Endast admin kan skapa nya kategorier."""

    def post(self, request):
        if not request.user.is_staff:
            return Response(
                {"error": "Endast admin kan skapa kategorier."},
                status=status.HTTP_403_FORBIDDEN,
            )

        name = request.data.get("name", "").strip()
        if not name:
            return Response(
                {"error": "Kategorinamn måste fyllas i."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        slug = slugify(name)
        if WorkshopCategory.objects.filter(slug=slug).exists():
            return Response(
                {"error": "En kategori med detta namn finns redan."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        category = WorkshopCategory.objects.create(
            name=name,
            slug=slug,
            description=request.data.get("description", "").strip(),
            is_general_intro=bool(request.data.get("is_general_intro", False)),
        )
        return Response(
            WorkshopCategorySerializer(category, context={"request": request}).data,
            status=status.HTTP_201_CREATED,
        )


class CreateSessionView(WorkshopBaseView):
    """Alla inloggade medlemmar kan skapa ett enskilt pass eller en återkommande serie."""

    def post(self, request):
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
                    "leader": request.user,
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
