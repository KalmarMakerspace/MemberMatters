from datetime import timedelta
from django.conf import settings
from django.core.mail import send_mail
from django.db import transaction
from django.utils import timezone
from django.core.exceptions import ValidationError

from .models import (
    WorkshopCategory,
    WorkshopSession,
    Booking,
    GeneralQueue,
    UserQualification,
    Notification,
)


def notify_user(user, message, link="", email_subject=None):
    """Skapar en notis på webbplatsen och försöker skicka e-post."""
    Notification.objects.create(user=user, message=message, link=link)

    if email_subject and getattr(user, "email", None):
        try:
            send_mail(
                subject=email_subject,
                message=message,
                from_email=getattr(
                    settings, "DEFAULT_FROM_EMAIL", "noreply@makerspace.local"
                ),
                recipient_list=[user.email],
                fail_silently=True,
            )
        except Exception:
            # Förhindrar att bokningen kraschar om SMTP inte är konfigurerat lokalt
            pass


def _has_active_membership(user):
    """Kontrollerar om användaren har aktivt årsmedlemskap i MemberMatters."""
    profile = getattr(user, "profile", None)
    if not profile:
        return False
    # MemberMatters använder vanligtvis state == 'active'
    return getattr(profile, "state", "") == "active"


def _has_lab_membership(user):
    """Kontrollerar labbmedlemskap (anpassa fältnamnet om ni har en specifik MemberTier)."""
    profile = getattr(user, "profile", None)
    if not profile:
        return False
    return getattr(profile, "state", "") == "active"


def check_user_eligibility(user, session):
    """
    Kontrollerar om en användare får boka ett visst pass.
    Returnerar (True, "") om behörig, annars (False, "Anledning").
    """
    if not session.is_published:
        return False, "Passet är inte publicerat ännu."

    if session.is_locked:
        return False, "Anmälan är stängd (mindre än 24 timmar kvar till start)."

    # 1. Medlemskapskrav
    if not session.open_for_all:
        if session.requires_annual_membership and not _has_active_membership(user):
            return False, "Kräver aktivt årsmedlemskap."
        if session.requires_lab_membership and not _has_lab_membership(user):
            return False, "Kräver aktivt labbmedlemskap."

    # 2. Krav på Allmän introduktion (antingen badge ELLER bokad Allmän intro före/samma dag)
    if session.requires_general_intro:
        has_badge = UserQualification.objects.filter(
            user=user, category__is_general_intro=True
        ).exists()

        has_valid_booking = Booking.objects.filter(
            user=user,
            session__category__is_general_intro=True,
            status=Booking.Status.CONFIRMED,
            session__start_time__date__lte=session.start_time.date(),
        ).exists()

        if not (has_badge or has_valid_booking):
            return (
                False,
                "Kräver genomförd Allmän introduktion eller en bekräftad bokning på Allmän introduktion före eller samma dag.",
            )

    # 3. Krav på specifikt annat märke (t.ex. Intro Trä för CNC)
    if session.required_badge:
        has_req_badge = UserQualification.objects.filter(
            user=user, category=session.required_badge
        ).exists()
        if not has_req_badge:
            return False, f"Kräver märket: {session.required_badge.name}."

    # 4. Förtursfas-kontroll
    if session.priority_phase == WorkshopSession.PriorityPhase.STEP_1:
        top_n_user_ids = list(
            GeneralQueue.objects.filter(category=session.category)
            .order_by("joined_at")
            .values_list("user_id", flat=True)[: session.max_seats]
        )
        if user.id not in top_n_user_ids:
            return False, "Passet är i exklusiv förtursfas (Steg 1)."

    elif session.priority_phase == WorkshopSession.PriorityPhase.STEP_2:
        in_queue = GeneralQueue.objects.filter(
            category=session.category, user=user
        ).exists()
        if not in_queue:
            return (
                False,
                "Passet är i utökad förtursfas (Steg 2) för personer i den generella kön.",
            )

    return True, ""


@transaction.atomic
def book_session(user, session_id):
    """Bokar ordinarie plats eller reservplats med databaslås för att förhindra dubbelbokning."""
    session = WorkshopSession.objects.select_for_update().get(id=session_id)

    # Dubbelbokningsspärr
    if (
        Booking.objects.filter(session=session, user=user)
        .exclude(status=Booking.Status.CANCELLED)
        .exists()
    ):
        raise ValidationError("Du är redan anmäld till detta tillfälle.")

    eligible, reason = check_user_eligibility(user, session)
    if not eligible:
        raise ValidationError(reason)

    confirmed_count = Booking.objects.filter(
        session=session, status=Booking.Status.CONFIRMED
    ).count()

    if confirmed_count < session.max_seats:
        booking = Booking.objects.create(
            session=session, user=user, status=Booking.Status.CONFIRMED
        )
        msg = f"Du har fått en bekräftad plats på {session}."
        if session.category.is_general_intro:
            msg += " Kom ihåg att betala årsavgiften (Swish) och ta med ett aktivt betalkort för kortregistrering."
        notify_user(user, msg, email_subject=f"Bokningsbekräftelse: {session}")
    else:
        booking = Booking.objects.create(
            session=session, user=user, status=Booking.Status.WAITLIST
        )
        # Lägg automatiskt till i den generella förturskön
        GeneralQueue.objects.get_or_create(category=session.category, user=user)

        waitlist_pos = Booking.objects.filter(
            session=session,
            status=Booking.Status.WAITLIST,
            created_at__lte=booking.created_at,
        ).count()
        notify_user(
            user,
            f"Passet {session} är fullbokat. Du har reservplats #{waitlist_pos} och står även med i den generella förturskön för {session.category.name}.",
            email_subject=f"Reservplatsbekräftelse: {session}",
        )

    return booking


@transaction.atomic
def cancel_booking(booking_id, user=None, force=False):
    """
    Avbokar en plats, uppgraderar nästa reserv automatiskt,
    behåller/lägger till i generell kö och hanterar korskoppling för Allmän intro.
    """
    booking = Booking.objects.select_related(
        "session", "session__category", "user"
    ).get(id=booking_id)
    session = WorkshopSession.objects.select_for_update().get(id=booking.session_id)

    if user and booking.user != user and not force:
        raise ValidationError("Du kan bara avboka din egen plats.")

    if session.is_locked and not force:
        raise ValidationError(
            "Anmälan är låst (<24h innan start). Kontakta ansvarig ledare direkt."
        )

    was_confirmed = booking.status == Booking.Status.CONFIRMED
    booking.status = Booking.Status.CANCELLED
    booking.save(update_fields=["status"])

    # Om man tvingas avboka ordinarie plats behåller/får man plats i generella kön
    if was_confirmed:
        GeneralQueue.objects.get_or_create(category=session.category, user=booking.user)
        _promote_next_waitlist(session)

    # Korskoppling: Om Allmän intro avbokas och användaren saknar Allmän-badge
    if session.category.is_general_intro:
        has_badge = UserQualification.objects.filter(
            user=booking.user, category__is_general_intro=True
        ).exists()
        if not has_badge:
            future_dependent_bookings = Booking.objects.filter(
                user=booking.user,
                session__requires_general_intro=True,
                session__start_time__gte=timezone.now(),
            ).exclude(status=Booking.Status.CANCELLED)

            for dep_booking in future_dependent_bookings:
                dep_session = WorkshopSession.objects.select_for_update().get(
                    id=dep_booking.session_id
                )
                dep_was_confirmed = dep_booking.status == Booking.Status.CONFIRMED
                dep_booking.status = Booking.Status.CANCELLED
                dep_booking.save(update_fields=["status"])
                if dep_was_confirmed:
                    _promote_next_waitlist(dep_session)
                notify_user(
                    booking.user,
                    f"Din bokning på {dep_session} har avbokats automatiskt eftersom du avbokade din Allmänna introduktion.",
                    email_subject=f"Automatisk avbokning: {dep_session}",
                )


def _promote_next_waitlist(session):
    """Flyttar upp person #1 på reservlistan till ordinarie plats."""
    if session.is_locked:
        return

    next_in_line = (
        Booking.objects.filter(session=session, status=Booking.Status.WAITLIST)
        .order_by("created_at")
        .first()
    )
    if next_in_line:
        next_in_line.status = Booking.Status.CONFIRMED
        next_in_line.save(update_fields=["status"])
        notify_user(
            next_in_line.user,
            f"Goda nyheter! En plats blev ledig och du har nu flyttats upp till ordinarie plats på {session}.",
            email_subject=f"Uppgraderad till ordinarie plats: {session}",
        )


@transaction.atomic
def mark_attendance(booking_id, attended, leader_user):
    """Ledare bockar av närvaro. 'Deltagit' ger automatiskt badge på profilen."""
    booking = Booking.objects.select_related(
        "session", "session__category", "user"
    ).get(id=booking_id)
    booking.status = Booking.Status.ATTENDED if attended else Booking.Status.NO_SHOW
    booking.save(update_fields=["status"])

    if attended:
        UserQualification.objects.get_or_create(
            user=booking.user,
            category=booking.session.category,
            defaults={"granted_by": leader_user},
        )
        notify_user(
            booking.user,
            f"Grattis! Du har tilldelats märket för {booking.session.category.name}.",
            email_subject=f"Nytt märke tilldelat: {booking.session.category.name}",
        )


@transaction.atomic
def publish_session(session_id):
    """Publicerar ett pass och startar förtursmotorn (Steg 0 eller Steg 1)."""
    session = WorkshopSession.objects.select_for_update().get(id=session_id)
    now = timezone.now()
    session.is_published = True

    # Säkerhetsspärr: Förturslogik körs aldrig om < 24h kvar till start
    if session.start_time - now < timedelta(hours=24):
        session.priority_phase = WorkshopSession.PriorityPhase.NONE
        session.priority_expires_at = None
        session.save()
        return

    queue_entries = list(
        GeneralQueue.objects.filter(category=session.category)
        .select_related("user")
        .order_by("joined_at")
    )

    if len(queue_entries) == 0:
        # Steg 0: Tom kö -> öppna direkt för alla
        session.priority_phase = WorkshopSession.PriorityPhase.NONE
        session.priority_expires_at = None
        session.save()
    else:
        # Steg 1: De första N personerna får exklusiv förtur i 24h
        expires = now + timedelta(hours=24)
        session.priority_phase = WorkshopSession.PriorityPhase.STEP_1
        session.priority_expires_at = expires
        session.save()

        invited = queue_entries[: session.max_seats]
        for entry in invited:
            notify_user(
                entry.user,
                f"Du har exklusiv förtur att boka {session}! Din förtur gäller fram till {expires.strftime('%Y-%m-%d %H:%M')}.",
                email_subject=f"Förtursinbjudan (Steg 1): {session}",
            )
