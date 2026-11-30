import uuid
from django.conf import settings
from django.db import models
from django.utils import timezone


class WorkshopCategory(models.Model):
    """T.ex. Allmän introduktion, Träslöjd, Metall, Keramik, CNC."""

    name = models.CharField(max_length=100, unique=True, verbose_name="Namn")
    slug = models.SlugField(max_length=100, unique=True)
    description = models.TextField(blank=True, verbose_name="Beskrivning")
    is_general_intro = models.BooleanField(
        default=False,
        verbose_name="Är Allmän introduktion",
        help_text="Kryssa i om detta är grundintroduktionen som krävs för andra verkstäder.",
    )

    class Meta:
        verbose_name = "Introduktionskategori"
        verbose_name_plural = "Introduktionskategorier"
        ordering = ["name"]

    def __str__(self):
        return self.name


class UserQualification(models.Model):
    """Digitala märken (badges) som låser upp behörighet till verkstäder/kurser."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="workshop_qualifications",
    )
    category = models.ForeignKey(
        WorkshopCategory,
        on_delete=models.CASCADE,
        related_name="qualified_users",
    )
    granted_at = models.DateTimeField(default=timezone.now)
    granted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="granted_qualifications",
    )

    class Meta:
        verbose_name = "Märke / Behörighet"
        verbose_name_plural = "Märken / Behörigheter"
        constraints = [
            models.UniqueConstraint(
                fields=["user", "category"],
                name="unique_user_qualification",
            )
        ]

    def __str__(self):
        return f"{self.user} – {self.category.name}"


class WorkshopSession(models.Model):
    """Ett specifikt datum/tillfälle för en introduktion eller workshop."""

    class PriorityPhase(models.TextChoices):
        NONE = "NONE", "Öppen för alla"
        STEP_1 = "STEP_1", "Steg 1 (Exklusiv förtur 24h)"
        STEP_2 = "STEP_2", "Steg 2 (Utökad förtur 24h)"

    category = models.ForeignKey(
        WorkshopCategory,
        on_delete=models.PROTECT,
        related_name="sessions",
        verbose_name="Kategori",
    )
    title = models.CharField(
        max_length=200,
        blank=True,
        verbose_name="Titel (valfri, annars används kategorinamn)",
    )
    start_time = models.DateTimeField(verbose_name="Starttid")
    end_time = models.DateTimeField(verbose_name="Sluttid")
    room = models.CharField(max_length=150, verbose_name="Plats / Rum")
    max_seats = models.PositiveIntegerField(default=6, verbose_name="Max antal platser")

    # Ledare & kontakt
    leader = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="led_workshops",
        verbose_name="Ansvarig ledare",
    )
    leader_contact = models.CharField(
        max_length=200,
        blank=True,
        verbose_name="Kontaktuppgifter till ledare",
    )

    # Behörighetskriterier
    open_for_all = models.BooleanField(
        default=False, verbose_name="Öppen för alla (även icke-medlemmar)"
    )
    requires_annual_membership = models.BooleanField(
        default=True, verbose_name="Kräver aktivt årsmedlemskap"
    )
    requires_lab_membership = models.BooleanField(
        default=False, verbose_name="Kräver labbmedlemskap"
    )
    requires_general_intro = models.BooleanField(
        default=False, verbose_name="Kräver genomförd/bokad Allmän intro"
    )
    required_badge = models.ForeignKey(
        WorkshopCategory,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="unlocks_sessions",
        verbose_name="Kräver specifikt annat märke",
    )

    # Publicering & Förtursmotor
    is_published = models.BooleanField(default=False, verbose_name="Publicerad")
    publish_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name="Schemalagd publicering",
        help_text="Lämna tomt för manuell/direkt publicering.",
    )
    priority_phase = models.CharField(
        max_length=10,
        choices=PriorityPhase.choices,
        default=PriorityPhase.NONE,
    )
    priority_expires_at = models.DateTimeField(null=True, blank=True)

    # Koppling för återkommande serier (så man kan redigera/radera hela serien)
    series_id = models.UUIDField(null=True, blank=True, db_index=True)

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Introduktionstillfälle"
        verbose_name_plural = "Introduktionstillfällen"
        ordering = ["start_time"]

    def __str__(self):
        name = self.title or self.category.name
        return f"{name} ({self.start_time.strftime('%Y-%m-%d %H:%M')})"

    @property
    def is_locked(self):
        """Passet låses 24 timmar innan start."""
        return timezone.now() >= (self.start_time - timezone.timedelta(hours=24))


class Booking(models.Model):
    """En medlems bokning eller reservplats på ett specifikt tillfälle."""

    class Status(models.TextChoices):
        CONFIRMED = "CONFIRMED", "Bekräftad"
        WAITLIST = "WAITLIST", "Reservlista"
        CANCELLED = "CANCELLED", "Avbokad"
        ATTENDED = "ATTENDED", "Deltagit"
        NO_SHOW = "NO_SHOW", "Utebliven"

    session = models.ForeignKey(
        WorkshopSession,
        on_delete=models.CASCADE,
        related_name="bookings",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="workshop_bookings",
    )
    status = models.CharField(
        max_length=15,
        choices=Status.choices,
        default=Status.CONFIRMED,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    reminder_sent = models.BooleanField(default=False)

    class Meta:
        verbose_name = "Bokning"
        verbose_name_plural = "Bokningar"
        ordering = ["created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["session", "user"],
                condition=~models.Q(status="CANCELLED"),
                name="unique_active_booking_per_session",
            )
        ]

    def __str__(self):
        return f"{self.user} -> {self.session} ({self.get_status_display()})"


class GeneralQueue(models.Model):
    """Generell förturskö per kategori. Sortering på joined_at ger exakt köplats."""

    category = models.ForeignKey(
        WorkshopCategory,
        on_delete=models.CASCADE,
        related_name="general_queue",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="workshop_queues",
    )
    joined_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Generell förturskö"
        verbose_name_plural = "Generella förtursköer"
        ordering = ["joined_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["category", "user"],
                name="unique_user_per_category_queue",
            )
        ]

    def __str__(self):
        return f"{self.user} i kö för {self.category.name}"


class Notification(models.Model):
    """Notiscenter på webbplatsen för användaren."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="workshop_notifications",
    )
    message = models.TextField()
    link = models.CharField(max_length=255, blank=True)
    is_read = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Notis"
        verbose_name_plural = "Notiser"
        ordering = ["-created_at"]

    def __str__(self):
        return f"Notis till {self.user} ({'Läst' if self.is_read else 'Oläst'})"
