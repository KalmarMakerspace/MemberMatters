from rest_framework import serializers
from .models import (
    WorkshopCategory,
    WorkshopSession,
    Booking,
    GeneralQueue,
    Notification,
)
from .services import check_user_eligibility


class WorkshopCategorySerializer(serializers.ModelSerializer):
    queue_count = serializers.SerializerMethodField()
    user_queue_position = serializers.SerializerMethodField()

    class Meta:
        model = WorkshopCategory
        fields = [
            "id",
            "name",
            "slug",
            "description",
            "is_general_intro",
            "queue_count",
            "user_queue_position",
        ]

    def get_queue_count(self, obj):
        return obj.general_queue.count()

    def get_user_queue_position(self, obj):
        request = self.context.get("request")
        if not request or not request.user.is_authenticated:
            return None
        user_entry = obj.general_queue.filter(user=request.user).first()
        if not user_entry:
            return None
        return obj.general_queue.filter(joined_at__lte=user_entry.joined_at).count()


class WorkshopSessionSerializer(serializers.ModelSerializer):
    category_name = serializers.CharField(source="category.name", read_only=True)
    leader_name = serializers.SerializerMethodField()
    confirmed_count = serializers.SerializerMethodField()
    seats_left = serializers.SerializerMethodField()
    waitlist_count = serializers.SerializerMethodField()
    user_booking = serializers.SerializerMethodField()
    eligibility = serializers.SerializerMethodField()
    is_locked = serializers.BooleanField(read_only=True)

    class Meta:
        model = WorkshopSession
        fields = [
            "id",
            "category",
            "category_name",
            "title",
            "start_time",
            "end_time",
            "room",
            "max_seats",
            "leader",
            "leader_name",
            "leader_contact",
            "open_for_all",
            "requires_annual_membership",
            "requires_lab_membership",
            "requires_general_intro",
            "required_badge",
            "is_published",
            "priority_phase",
            "priority_expires_at",
            "is_locked",
            "confirmed_count",
            "seats_left",
            "waitlist_count",
            "user_booking",
            "eligibility",
        ]

    def get_leader_name(self, obj):
        if obj.leader:
            return obj.leader.get_full_name() or str(obj.leader)
        return ""

    def get_confirmed_count(self, obj):
        return obj.bookings.filter(status=Booking.Status.CONFIRMED).count()

    def get_seats_left(self, obj):
        return max(0, obj.max_seats - self.get_confirmed_count(obj))

    def get_waitlist_count(self, obj):
        return obj.bookings.filter(status=Booking.Status.WAITLIST).count()

    def get_user_booking(self, obj):
        request = self.context.get("request")
        if not request or not request.user.is_authenticated:
            return None
        booking = (
            obj.bookings.filter(user=request.user)
            .exclude(status=Booking.Status.CANCELLED)
            .first()
        )
        if not booking:
            return None
        return {"id": booking.id, "status": booking.status}

    def get_eligibility(self, obj):
        request = self.context.get("request")
        if not request or not request.user.is_authenticated:
            return {"eligible": False, "reason": "Du måste vara inloggad."}
        eligible, reason = check_user_eligibility(request.user, obj)
        return {"eligible": eligible, "reason": reason}


class BookingParticipantSerializer(serializers.ModelSerializer):
    user_name = serializers.SerializerMethodField()
    user_email = serializers.EmailField(source="user.email", read_only=True)

    class Meta:
        model = Booking
        fields = ["id", "user", "user_name", "user_email", "status", "created_at"]

    def get_user_name(self, obj):
        return obj.user.get_full_name() or str(obj.user)


class NotificationSerializer(serializers.ModelSerializer):
    class Meta:
        model = Notification
        fields = ["id", "message", "link", "is_read", "created_at"]
