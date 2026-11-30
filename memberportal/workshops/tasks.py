from datetime import timedelta
from celery import shared_task
from django.utils import timezone

from .models import WorkshopSession, Booking, GeneralQueue
from .services import publish_session, notify_user


@shared_task
def process_workshop_schedules():
    """
    Körs t.ex. var 15:e minut via Celery Beat.
    Sköter schemalagd publicering, förturssteg (1 -> 2 -> Öppen),
    24h-påminnelser och låsning 24h före start.
    """
    now = timezone.now()

    # 1. Schemalagd publicering
    to_publish = WorkshopSession.objects.filter(
        is_published=False, publish_at__isnull=False, publish_at__lte=now
    )
    for session in to_publish:
        publish_session(session.id)

    # 2. Flytta pass från Steg 1 -> Steg 2 (eller direkt till Öppen om K <= N)
    step1_expired = WorkshopSession.objects.filter(
        is_published=True,
        priority_phase=WorkshopSession.PriorityPhase.STEP_1,
        priority_expires_at__lte=now,
    )
    for session in step1_expired:
        queue_entries = list(
            GeneralQueue.objects.filter(category=session.category)
            .select_related("user")
            .order_by("joined_at")
        )
        confirmed_count = Booking.objects.filter(
            session=session, status=Booking.Status.CONFIRMED
        ).count()

        # Undantag: Om kön har färre/lika många personer som antal platser, eller om fullbokat -> hoppa över Steg 2
        if (
            len(queue_entries) <= session.max_seats
            or confirmed_count >= session.max_seats
        ):
            session.priority_phase = WorkshopSession.PriorityPhase.NONE
            session.priority_expires_at = None
            session.save(update_fields=["priority_phase", "priority_expires_at"])
        else:
            expires = now + timedelta(hours=24)
            session.priority_phase = WorkshopSession.PriorityPhase.STEP_2
            session.priority_expires_at = expires
            session.save(update_fields=["priority_phase", "priority_expires_at"])

            remaining_queue = queue_entries[session.max_seats :]
            for entry in remaining_queue:
                notify_user(
                    entry.user,
                    f"Det finns fortfarande platser kvar på {session}! Du har nu utökad förtur fram till {expires.strftime('%Y-%m-%d %H:%M')}.",
                    email_subject=f"Förtursinbjudan (Steg 2): {session}",
                )

    # 3. Flytta pass från Steg 2 -> Öppen för alla
    WorkshopSession.objects.filter(
        is_published=True,
        priority_phase=WorkshopSession.PriorityPhase.STEP_2,
        priority_expires_at__lte=now,
    ).update(
        priority_phase=WorkshopSession.PriorityPhase.NONE, priority_expires_at=None
    )

    # 4. 24h-påminnelse & låsning av pass (< 24h före start)
    closing_sessions = WorkshopSession.objects.filter(
        is_published=True,
        start_time__gt=now,
        start_time__lte=now + timedelta(hours=24),
    )
    for session in closing_sessions:
        # Skicka påminnelse till bekräftade deltagare och rensa dem ur generella kön
        confirmed_bookings = Booking.objects.filter(
            session=session, status=Booking.Status.CONFIRMED, reminder_sent=False
        ).select_related("user")

        for b in confirmed_bookings:
            notify_user(
                b.user,
                f"Påminnelse: Imorgon har du plats på {session} i rum {session.room}.",
                email_subject=f"Påminnelse: {session}",
            )
            b.reminder_sent = True
            b.save(update_fields=["reminder_sent"])

            # Ta bort ur generella förturskön när passet låses med bekräftad plats
            GeneralQueue.objects.filter(category=session.category, user=b.user).delete()

        # Skicka stängningsbesked till reserver som inte fick plats
        waitlist_bookings = Booking.objects.filter(
            session=session, status=Booking.Status.WAITLIST, reminder_sent=False
        ).select_related("user")

        for b in waitlist_bookings:
            notify_user(
                b.user,
                f"Anmälan till {session} har nu stängt och tyvärr blev ingen plats ledig. Du står kvar med din plats i den generella förturskön inför nästa tillfälle!",
                email_subject=f"Anmälan stängd: {session}",
            )
            b.reminder_sent = True
            b.save(update_fields=["reminder_sent"])
