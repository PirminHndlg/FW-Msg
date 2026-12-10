from django.conf import settings
from django.db import models, transaction
from django.contrib.auth.models import User
from django.dispatch import receiver
from django.core import validators
import random
import string
import shutil
from simple_history.models import HistoricalRecords
import os.path
from django.db.models.signals import post_save, post_delete, pre_delete
from FWMsg.middleware import get_current_request
import os
from ORG.models import Organisation
from Global.notifications import NotificationType
import uuid

# Add HEIC support to PIL/Pillow
try:
    from pillow_heif import register_heif_opener
    register_heif_opener()
except ImportError:
    pass  # HEIC support not available
from datetime import datetime, timedelta
from django.core import signing
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
import logging

logger = logging.getLogger(__name__)

from PIL import Image, ImageOps  # Make sure this is from PIL, not Django models
from django.core.files.base import ContentFile
import io
from django.urls import reverse
from django.core import signing


def get_random_hash(unique_value, length=16):
        import secrets
        import hashlib
        import time

        unique_value = f"{unique_value}_{time.time()}_{secrets.token_hex(length)}"

        # Create a SHA-256 hash of this value
        hash_obj = hashlib.sha512(unique_value.encode())
        return hash_obj.hexdigest()


class OrgManager(models.Manager):
    def get_queryset(self):
        request = get_current_request()
        if request and hasattr(request, 'user') and hasattr(request.user, 'org') and not request.user.is_superuser:
            return super().get_queryset().filter(org=request.user.org)
        return super().get_queryset()



class OrgModel(models.Model):
    org = models.ForeignKey(Organisation, on_delete=models.CASCADE, verbose_name=_('Organisation'))
    objects = OrgManager()

    class Meta:
        abstract = True


class PersonCluster(OrgModel):
    view_choices = [
        ('A', 'Admin'),
        ('O', 'Organisation'),
        ('F', 'Freiwillige:r'),
        ('E', 'Ehemalige:r'),
        ('T', 'Team'),
        ('B', 'Bewerber:in')
    ]

    name = models.CharField(max_length=50, verbose_name=_('Benutzergruppe'), help_text=_('Name der Benutzergruppe, z.B. "Freiwillige 2023" oder "Teamleitung"'))

    aufgaben = models.BooleanField(default=False, verbose_name=_('Aufgaben anzeigen'), help_text=_('Aktivieren, um Aufgaben für diese Gruppe anzuzeigen'))
    calendar = models.BooleanField(default=False, verbose_name=_('Kalender anzeigen'), help_text=_('Aktivieren, um den Kalender für diese Gruppe anzuzeigen'))
    dokumente = models.BooleanField(default=False, verbose_name=_('Dokumente anzeigen'), help_text=_('Aktivieren, um Dokumente für diese Gruppe anzuzeigen'))
    ampel = models.BooleanField(default=False, verbose_name=_('Ampelmeldungen abgeben'), help_text=_('Aktivieren, um die Ampelmeldungen für diese Gruppe abgeben zu können'))
    notfallkontakt = models.BooleanField(default=False, verbose_name=_('Notfallkontakt anlegen'), help_text=_('Aktivieren, um Notfallkontakte für diese Gruppe anlegen zu können'))
    bilder = models.BooleanField(default=False, verbose_name=_('Bilder hochladen'), help_text=_('Aktivieren, um Bilder für diese Gruppe hochladen zu können'))
    posts = models.BooleanField(default=False, verbose_name=_('Posts verfassen'), help_text=_('Aktivieren, um Posts für diese Gruppe verfassen zu können'))
    map = models.BooleanField(default=False, verbose_name=_('Karte sichtbar'), help_text=_('Aktivieren, um die Standortkarte für diese Gruppe sichtbar zu machen'))

    view = models.CharField(max_length=1, choices=view_choices, default='F', verbose_name=_('Standardansicht'), help_text=_('Bestimmt die Standardansicht für Mitglieder dieser Gruppe'))
    active = models.BooleanField(default=True, verbose_name=_('Aktiv'), help_text=_('Wenn deaktiviert, können sich Benutzer in dieser Gruppe nicht mehr anmelden und die Benutzergruppe wird nicht mehr angezeigt'))

    own_signin_token = models.CharField(max_length=255, blank=True, null=True, verbose_name=_('Anmeldetoken zum eigenen Registrieren'), help_text=_('Wenn leer, kann sich kein Benutzer in dieser Gruppe selbst registrieren'))

    history = HistoricalRecords()

    class Meta:
        verbose_name = _('Benutzergruppe')
        verbose_name_plural = _('Benutzergruppen')

        ordering = ['view']

    def __str__(self):
        return self.name

    @classmethod
    def selectable_for_org(cls, org, **filters):
        """Return active PersonClusters that may be shown or submitted."""
        return cls.objects.filter(org=org, active=True, **filters)

    def get_users(self):
        return User.objects.filter(customuser__person_cluster=self)

    def get_own_signin_url(self):
        if not self.own_signin_token:
            self.create_own_signin_token()
            self.save()
        return f"{settings.DOMAIN_HOST}{reverse('own_signin', kwargs={'token': self.own_signin_token})}"

    def create_own_signin_token(self):
        self.own_signin_token = get_random_hash(str(self.pk), 128)
        self.save()


class CustomUser(OrgModel):
    identifier = models.CharField(max_length=255, blank=True, null=True, verbose_name=_('Identifikator'), help_text=_('Identifikator für den Benutzer'), unique=True)
    user = models.OneToOneField(User, on_delete=models.CASCADE, verbose_name=_('Benutzer:in'))
    person_cluster = models.ForeignKey(PersonCluster, on_delete=models.CASCADE, null=True, blank=True, verbose_name=_('Benutzergruppe'))
    profil_picture = models.ImageField(upload_to='profil_picture/', blank=True, null=True, verbose_name=_('Profilbild'))
    geburtsdatum = models.DateField(blank=True, null=True, verbose_name=_('Geburtsdatum'))

    mail_notifications = models.BooleanField(default=True, verbose_name=_('Mail-Benachrichtigungen'))
    mail_notifications_unsubscribe_auth_key = models.CharField(max_length=255, blank=True, null=True, verbose_name=_('Mail-Benachrichtigung Abmelde-Key'))

    einmalpasswort = models.CharField(max_length=20, blank=True, null=True, verbose_name=_('Einmalpasswort'), help_text=_('Wird automatisch erzeugt, wenn leer'))
    einmalpasswort_expires = models.DateTimeField(blank=True, null=True, verbose_name=_('Einmalpasswort abläuft am'))
    token = models.CharField(max_length=512, blank=True, null=True, verbose_name=_('Token'), help_text=_('Wird automatisch erzeugt, wenn leer'))
    calendar_token = models.CharField(max_length=512, blank=True, null=True, verbose_name=_('Kalender-Token'), help_text=_('Wird automatisch erzeugt, wenn leer'))

    last_ampel_reminder = models.DateField(
        blank=True,
        null=True,
        verbose_name=_('Letzte Ampel-Erinnerung'),
        help_text=_('Datum der letzten versendeten Ampel-Erinnerung'),
    )

    # Online status tracking
    last_seen = models.DateTimeField(blank=True, null=True, verbose_name=_('Zuletzt online'))
    is_online = models.BooleanField(default=False, verbose_name=_('Ist online'))

    history = HistoricalRecords()

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._original_profil_picture_name = self.profil_picture.name if self.profil_picture else None

    def delete(self, *args, **kwargs):
        # Delete the associated User first
        if self.user:
            self.user.delete()
        # Then delete the CustomUser
        super().delete(*args, **kwargs)

    def send_registration_email(self):
        now = timezone.now()
        if not self.einmalpasswort or not self.einmalpasswort_expires or self.einmalpasswort_expires < now:
            self.einmalpasswort = random.randint(100000, 999999)
            self.einmalpasswort_expires = now + timedelta(days=1)
            self.save()

        if self.person_cluster.view == 'F':
            from FW.tasks import send_register_email_task
            send_register_email_task.s(self.id).apply_async(countdown=2)
        else:
            from ORG.tasks import send_register_email_task
            send_register_email_task.s(self.id).apply_async(countdown=2)

    def get_unsubscribe_url(self):
        try:
            if not self.mail_notifications_unsubscribe_auth_key:
                self.mail_notifications_unsubscribe_auth_key = get_random_hash(str(self.id), 128)
                self.save()

            # Use Django's reverse function instead of hardcoding the path
            relative_url = reverse('unsubscribe_mail_notifications', kwargs={
                'user_id': self.user.id,
                'auth_key': self.mail_notifications_unsubscribe_auth_key
            })

            # Add the base domain to the relative URL
            base_url = settings.DOMAIN_HOST
            return base_url + relative_url
        except Exception as e:
            print(e)
            # Fallback to profile page if there's an error
            return f"{settings.DOMAIN_HOST}{reverse('profile')}"

    def wants_notification(self, notification_type, channel):
        from Global.notifications import wants_notification
        return wants_notification(self.user, notification_type, channel)

    @property
    def task_reminders_enabled(self):
        """True if a task reminder would reach the user via any channel."""
        from Global.notifications import EMAIL, PUSH, NotificationType
        return (self.wants_notification(NotificationType.TASK_REMINDER, EMAIL)
                or self.wants_notification(NotificationType.TASK_REMINDER, PUSH))

    def create_small_image(self):
        if self.profil_picture:
            from Global.models import calculate_small_image
            if not verify_image(self.profil_picture):
                self.profil_picture.delete()
                self.profil_picture = None
                self.save()
                return

            new_image = calculate_small_image(self.profil_picture, size=(500, 500))
            if new_image:
                self.profil_picture.delete(save=False)
                self.profil_picture = new_image
            else:
                self.profil_picture.delete()
                self.profil_picture = None
            self.save()

    def create_token(self):
        now = timezone.now()
        self.token = get_random_hash(str(self.id), 128) + ':' + str(now.timestamp())
        self.save()

    def create_calendar_token(self):
        self.calendar_token = get_random_hash(str(self.id), 128)
        self.save()

    def ensure_token(self):
        """Ensure the user has a valid token for calendar subscription."""
        if not self.token:
            self.create_token()
        return self.token

    def ensure_calendar_token(self):
        """Ensure the user has a valid token for calendar subscription."""
        if not self.calendar_token:
            self.create_calendar_token()
        return self.calendar_token

    def update_last_seen(self):
        """Update the last seen timestamp and online status."""
        from django.utils import timezone
        self.last_seen = timezone.now()
        self.is_online = True
        self.save(update_fields=['last_seen', 'is_online'])

    def is_currently_online(self):
        """Check if user is currently online (active within last 5 minutes)."""
        if not self.last_seen:
            return False
        from django.utils import timezone
        from datetime import timedelta
        return timezone.now() - self.last_seen < timedelta(minutes=5)

    def get_online_status_display(self):
        """Get a human-readable online status."""
        if self.is_currently_online():
            return "Online"
        elif self.last_seen:
            from django.utils import timezone
            from datetime import timedelta
            time_diff = timezone.now() - self.last_seen

            if time_diff.days > 0:
                return f"Vor {time_diff.days} Tag{'en' if time_diff.days > 1 else ''}"
            elif time_diff.seconds > 3600:
                hours = time_diff.seconds // 3600
                return f"Vor {hours} Stunde{'n' if hours > 1 else ''}"
            elif time_diff.seconds > 60:
                minutes = time_diff.seconds // 60
                return f"Vor {minutes} Minute{'n' if minutes > 1 else ''}"
            else:
                return "Gerade eben"
        else:
            return "Nie online gewesen"

    def update_identifier(self):
        self.identifier = get_random_hash(str(self.user.id), 64)
        while CustomUser.objects.filter(identifier=self.identifier, org=self.org).exists():
            self.identifier = get_random_hash(str(self.user.id), 64)
        self.save()

    def get_identifier(self):
        if not self.identifier:
            self.update_identifier()
        return self.identifier

    def __str__(self):
        return self.user.username

    class Meta:
        verbose_name = _('Benutzer:in')
        verbose_name_plural = _('Benutzer:innen')

def get_or_create_new_user(email, firstname, lastname, org, person_cluster, create_einmalpasswort=False, create_customuser=True):
    username = firstname.lower().replace(' ', '_')

    while User.objects.filter(username=username).exclude(email=email).exists():
        username = username + str(random.randint(1, 9))

    user, created = User.objects.get_or_create(
        email=email,
        defaults={
        'username': username,
        'first_name': firstname,
        'last_name': lastname
        }
    )

    if create_customuser:
        post_save.disconnect(post_save_handler_customuser, sender=CustomUser)
        customuser, created = CustomUser.objects.get_or_create(
            user=user,
            org=org
        )

        if created:
            customuser.person_cluster = person_cluster
            customuser.save()

        if create_einmalpasswort:
            einmalpasswort = random.randint(10000000, 99999999)
            customuser.einmalpasswort = einmalpasswort
            customuser.einmalpasswort_expires = timezone.now() + timedelta(days=1)
            customuser.save()

        post_save.connect(post_save_handler_customuser, sender=CustomUser)
    return user


@receiver(post_save, sender=CustomUser)
def post_save_handler_customuser(sender, instance, created, **kwargs):

    original_name = getattr(instance, '_original_profil_picture_name', None)
    current_name = instance.profil_picture.name if instance.profil_picture else None

    if (instance.profil_picture
            and current_name != original_name
            and not hasattr(instance, '_processing_profil_picture')):
        instance._processing_profil_picture = True
        instance.create_small_image()
        delattr(instance, '_processing_profil_picture')
        instance._original_profil_picture_name = instance.profil_picture.name if instance.profil_picture else None

    from FW.models import Freiwilliger
    from TEAM.models import Team
    from BW.models import Bewerber
    from Ehemalige.models import Ehemalige

    if instance.person_cluster:
        if instance.person_cluster.view == 'F' and not hasattr(instance.user, 'freiwilliger'):
            Freiwilliger.objects.get_or_create(user=instance.user, org=instance.org)
        elif instance.person_cluster.view == 'T' and not hasattr(instance.user, 'team'):
            Team.objects.get_or_create(user=instance.user, org=instance.org)
        elif instance.person_cluster.view == 'B' and not hasattr(instance.user, 'bewerber'):
            Bewerber.objects.get_or_create(user=instance.user, org=instance.org)
        elif instance.person_cluster.view == 'E' and not hasattr(instance.user, 'ehemaliger'):
            Ehemalige.objects.get_or_create(user=instance.user, org=instance.org)


# Add property to User model to access org
User.add_to_class('org', property(lambda self: self.customuser.org if hasattr(self, 'customuser') else None))
User.add_to_class('view', property(lambda self: self.customuser.person_cluster.view if hasattr(self, 'customuser') and self.customuser.person_cluster else None))
User.add_to_class('role', property(lambda self: self.customuser.person_cluster.view if hasattr(self, 'customuser') and self.customuser.person_cluster else None))
User.add_to_class('person_cluster', property(lambda self: self.customuser.person_cluster if hasattr(self, 'customuser') and self.customuser.person_cluster else None))

def user_str_method(self):
    if hasattr(self, 'first_name') and hasattr(self, 'last_name') and self.first_name and self.last_name:
        return f"{self.first_name} {self.last_name}"
    return self.username

User.__str__ = user_str_method

class Feedback(models.Model):
    text = models.TextField(verbose_name=_('Feedback-Text'))
    user = models.ForeignKey(User, on_delete=models.CASCADE, verbose_name=_('Benutzer:in'), null=True, blank=True)
    anonymous = models.BooleanField(default=False, verbose_name=_('Anonym einreichen'))

    def __str__(self):
        return f'Feedback von {self.user.username}' if not self.anonymous and self.user else 'Anonymes Feedback'

@receiver(post_save, sender=Feedback)
def post_save_handler(sender, instance, created, **kwargs):
    if instance.anonymous and instance.user:
        instance.user = None
        instance.save()

    if created:
        from ORG.tasks import send_feedback_email_task
        send_feedback_email_task.s(instance.id).apply_async(countdown=10)

class KalenderEvent(OrgModel):
    user = models.ManyToManyField(User, verbose_name=_('Teilnehmer:innen'), help_text=_('Personen, die an diesem Termin teilnehmen'), related_name='calendar_events')
    title = models.CharField(max_length=255, verbose_name=_('Titel'), help_text=_('Titel des Termins'))
    start = models.DateTimeField(verbose_name=_('Beginnt am'), help_text=_('Startdatum und -uhrzeit des Termins'))
    end = models.DateTimeField(verbose_name=_('Endet am'), help_text=_('Enddatum und -uhrzeit des Termins'))
    location = models.CharField(max_length=255, verbose_name=_('Ort'), null=True, blank=True, help_text=_('Ort des Termins (optional)'))
    description = models.TextField(verbose_name=_('Beschreibung'), null=True, blank=True, help_text=_('Ausführliche Beschreibung des Termins (optional)'))
    mail_reminder_sent_to = models.ManyToManyField(User, blank=True, verbose_name=_('Mail-Erinnerung gesendet an'), help_text=_('Personen, an die eine Mail-Erinnerung gesendet wurde'), related_name='calendar_reminders')

    history = HistoricalRecords()

    class Meta:
        verbose_name = _('Kalender-Termin')
        verbose_name_plural = _('Kalender-Termine')

    def __str__(self):
        return self.title


class Ordner2(OrgModel):
    ordner_name = models.CharField(max_length=255, verbose_name=_('Ordnername'), help_text=_('Name des Ordners'))
    typ = models.ManyToManyField(PersonCluster, verbose_name=_('Sichtbar für'), help_text=_('Benutzergruppen, die diesen Ordner sehen können'))
    color = models.ForeignKey('DokumentColor2', on_delete=models.SET_NULL, null=True, blank=True, verbose_name=_('Farbkennzeichnung'), help_text=_('Farbliche Markierung des Ordners'))

    history = HistoricalRecords()

    def __str__(self):
        return self.ordner_name

    def register_token(self):
        return signing.dumps({'ordner_id': self.id})


@receiver(post_save, sender=Ordner2)
def create_folder(sender, instance, **kwargs):
    # Sanitize folder and org names
    safe_ordner_name = instance.ordner_name.replace('/', '').replace('\\', '').replace('..', '')
    safe_org_name = instance.org.name.replace('/', '').replace('\\', '').replace('..', '')

    path = os.path.join(safe_ordner_name)
    os.makedirs(os.path.join(settings.MEDIA_ROOT_NAME, 'dokument', safe_org_name, path), exist_ok=True)


@receiver(post_delete, sender=Ordner2)
def remove_folder(sender, instance, **kwargs):
    safe_ordner_name = (
        instance.ordner_name
        .replace('/', '')
        .replace('\\', '')
        .replace('..', '')
    )
    safe_org_name = (
        instance.org.name
        .replace('/', '')
        .replace('\\', '')
        .replace('..', '')
    )

    folder_path = os.path.abspath(os.path.join(
        settings.MEDIA_ROOT,
        'dokument',
        safe_org_name,
        safe_ordner_name,
    ))

    if not os.path.isdir(folder_path):
        return

    try:
        if not os.listdir(folder_path):
            os.rmdir(folder_path)
            return

        trash_path = os.path.join(settings.MEDIA_ROOT, 'trash')
        os.makedirs(trash_path, exist_ok=True)

        trash_name = f'{safe_org_name}_{safe_ordner_name}'
        destination = os.path.join(trash_path, trash_name)

        while os.path.exists(destination):
            destination = os.path.join(
                trash_path,
                f'{trash_name}_{uuid.uuid4().hex[:8]}',
            )

        shutil.move(folder_path, destination)

        logger.warning(
            'Moved non-empty deleted document folder to trash: %s -> %s',
            folder_path,
            destination,
        )
    except OSError:
        logger.exception(
            'Could not remove or move deleted document folder: %s',
            folder_path,
        )



def dokument_storage_dir(org):
    """Storage name of the directory that holds all documents of org."""
    safe_org_name = org.name.replace('/', '').replace('\\', '').replace('..', '')
    return os.path.join(settings.MEDIA_ROOT_NAME, 'dokument', safe_org_name)


def upload_to_folder(instance, filename):
    import os
    # Sanitize filename to prevent path traversal
    filename = os.path.basename(filename)
    # Remove any remaining path separators
    filename = filename.replace('/', '').replace('\\', '')

    order = instance.ordner
    # Sanitize folder name as well
    safe_ordner_name = order.ordner_name.replace('/', '').replace('\\', '').replace('..', '')

    path = os.path.join(safe_ordner_name, filename)
    return os.path.join(dokument_storage_dir(instance.org), path)


def upload_to_preview_image(instance, filename):
    import os
    # Sanitize filename
    filename = os.path.basename(filename)
    filename = filename.replace('/', '').replace('\\', '')

    filename = filename.split('/')[-1]
    filename = filename.split('.')[0]

    # Sanitize org name
    safe_org_name = instance.org.name.replace('/', '').replace('\\', '').replace('..', '')

    folder = os.path.join(settings.MEDIA_ROOT_NAME, 'dokument', safe_org_name, 'preview_image')
    os.makedirs(folder, exist_ok=True)
    return os.path.join(folder, filename + '.jpg')


class Dokument2(models.Model):
    org = models.ForeignKey(Organisation, on_delete=models.CASCADE)
    identifier = models.CharField(max_length=255, null=True, blank=True, verbose_name=_('Identifier'), help_text=_('Eindeutige Kennung der Datei'))
    ordner = models.ForeignKey(Ordner2, on_delete=models.CASCADE)
    dokument = models.FileField(upload_to=upload_to_folder, max_length=255, null=True, blank=True)
    link = models.URLField(null=True, blank=True, verbose_name=_('Link'), help_text=_('Link zu einer externen Datei'))
    date_created = models.DateTimeField(auto_now_add=True, verbose_name=_('Erstellt am'), help_text=_('Datum der Erstellung der Datei'))
    date_modified = models.DateTimeField(auto_now=True, verbose_name=_('Zuletzt geändert am'), help_text=_('Datum der letzten Änderung der Datei'))
    titel = models.CharField(max_length=255, null=True, blank=True, verbose_name=_('Titel'), help_text=_('Titel der Datei'))
    beschreibung = models.TextField(null=True, blank=True, verbose_name=_('Beschreibung'), help_text=_('Beschreibung der Datei'))
    darf_bearbeiten = models.ManyToManyField(PersonCluster, verbose_name=_('Darf bearbeiten'), help_text=_('Benutzergruppen, die diese Datei bearbeiten können'))
    preview_image = models.ImageField(upload_to=upload_to_preview_image, max_length=255, null=True, blank=True)

    history = HistoricalRecords()

    def __str__(self):
        return self.titel or self.dokument.name or self.link

    def update_identifier(self):
        self.identifier = get_random_hash(str(self.id), 64)
        while Dokument2.objects.filter(identifier=self.identifier, org=self.org).exists():
            self.identifier = get_random_hash(str(self.id), 64)
        self.save()

    def get_identifier(self):
        if not self.identifier:
            self.update_identifier()
        return self.identifier

    def get_document_type(self):
        if self.dokument:
            import mimetypes
            file_path = self.dokument.path
            # Guess the MIME type based on file extension
            mime_type, _ = mimetypes.guess_type(file_path)

            return mime_type or 'unknown'
        else:
            return 'unknown'

    def get_document_suffix(self):
        if self.dokument:
            return self.dokument.name.split('.')[-1]
        else:
            return 'unknown'

    def get_preview_image(self):
        if self.preview_image and os.path.exists(self.preview_image.path):
            return self.preview_image.path
        else:
            return self.get_preview_converted()


    def get_preview_converted(self):
        import subprocess
        import hashlib

        def pdf_to_image(doc_path, img_path):
                from pdf2image import convert_from_path
                image = convert_from_path(doc_path, first_page=1, last_page=1)[0]
                image.save(img_path)
                if os.path.exists(img_path):
                    return img_path
                else:
                    return None

        def video_to_image(video_path, img_path):
            # Grab a single frame and scale it down so the overview never has
            # to download the full video. Try 1s in first (skips black intro
            # frames), then fall back to the first frame for very short clips.
            for seek in ('1', '0'):
                command = [
                    'ffmpeg', '-y', '-loglevel', 'error',
                    '-ss', seek, '-i', video_path,
                    '-frames:v', '1',
                    '-vf', "scale='min(640,iw)':-2",
                    '-q:v', '4',
                    img_path,
                ]
                try:
                    subprocess.run(command, check=True, capture_output=True, timeout=60)
                except Exception as e:
                    logger.warning(f"Error creating video preview for {video_path}: {e}")
                    continue
                if os.path.exists(img_path) and os.path.getsize(img_path) > 0:
                    return img_path
            return None

        def excel_to_image(excel_path, img_path):
            from openpyxl import load_workbook
            from PIL import Image, ImageDraw, ImageFont
            import numpy as np

            # Load the workbook
            wb = load_workbook(excel_path, data_only=True)
            ws = wb.active

            # Define image parameters
            cell_width = 100
            cell_height = 30
            max_rows = 10
            max_cols = 6
            padding = 10

            # Calculate actual dimensions needed
            used_rows = min(ws.max_row, max_rows)
            used_cols = min(ws.max_column, max_cols)

            # Create image with white background
            img_width = (cell_width * used_cols) + padding * 2
            img_height = (cell_height * (used_rows + 1)) + padding * 2  # +1 for header
            img = Image.new('RGB', (img_width, img_height), 'white')
            draw = ImageDraw.Draw(img)

            try:
                # Try to load Arial font, fall back to default if not available
                font = ImageFont.truetype('Arial', 12)
            except:
                font = ImageFont.load_default()

            # Draw grid and cell contents
            for row in range(used_rows):
                for col in range(used_cols):
                    # Calculate cell position
                    x1 = col * cell_width + padding
                    y1 = row * cell_height + padding
                    x2 = x1 + cell_width
                    y2 = y1 + cell_height

                    # Draw cell border
                    draw.rectangle([x1, y1, x2, y2], outline='gray')

                    # Get cell value
                    cell = ws.cell(row=row+1, column=col+1)
                    value = str(cell.value if cell.value is not None else '')
                    if len(value) > 15:
                        value = value[:12] + '...'

                    # Draw text
                    draw.text((x1 + 5, y1 + 5), value, fill='black', font=font)

            # Save the image
            img.save(img_path)
            return img_path

        def get_hashed_filename(filename):
            """Create a shorter, hashed filename while preserving extension"""
            name, ext = os.path.splitext(filename)
            hash_object = hashlib.md5(name.encode())
            hashed_name = hash_object.hexdigest()[:8]  # Use first 8 chars of hash
            return f"{hashed_name}{ext}"

        if not self.dokument:
            return None

        mimetype = self.get_document_type()

        # Create hashed filename for preview image
        hashed_name = get_hashed_filename(self.dokument.name)
        preview_image_path = upload_to_preview_image(self, hashed_name + '.jpg')

        if mimetype and mimetype.startswith('image'):
            return self.dokument.path

        if mimetype and mimetype.startswith('video'):
            # Reuse an existing thumbnail instead of running ffmpeg on every save/request.
            if os.path.exists(preview_image_path) and os.path.getsize(preview_image_path) > 0:
                return preview_image_path
            return video_to_image(self.dokument.path, preview_image_path)

        if mimetype and mimetype == 'application/pdf':
            return pdf_to_image(self.dokument.path, preview_image_path)

        elif self.dokument.name.endswith('.docx') or self.dokument.name.endswith('.doc') or self.dokument.name.endswith('.odt'):
            # When shell=False (default), subprocess.run safely handles arguments
            command = ["abiword", "--to=pdf", self.dokument.path]
            try:
                subprocess.run(command, check=True, capture_output=True, timeout=30)
                doc_path = str(self.dokument.path)  # Create string copy
                if self.dokument.name.endswith('.docx'):
                    doc_path = doc_path.replace('.docx', '.pdf')
                elif self.dokument.name.endswith('.odt'):
                    doc_path = doc_path.replace('.odt', '.pdf')
                elif self.dokument.name.endswith('.doc'):
                    doc_path = doc_path.replace('.doc', '.pdf')
                pdf_to_image(doc_path, preview_image_path)
            except Exception as e:
                print(e)
                return None

        elif self.dokument.name.endswith('.xlsx') or self.dokument.name.endswith('.xls'):
            try:
                return excel_to_image(self.dokument.path, preview_image_path)
            except Exception as e:
                print(f"Error creating Excel preview: {e}")
                return None

        if os.path.exists(preview_image_path):
            if not self.preview_image:
                self.preview_image = preview_image_path
                self.save()
            return preview_image_path
        else:
            return None

@receiver(post_save, sender=Dokument2)
def create_preview_image(sender, instance, **kwargs):
    # Skip if we're already processing the preview image.
    if hasattr(instance, '_creating_preview'):
        return

    # Image documents are already their own preview. Saving the original file
    # path into preview_image is unnecessary and may exceed the field length.
    document_type = instance.get_document_type()
    if document_type.startswith('image/'):
        return

    img_path = instance.get_preview_converted()
    if img_path:
        try:
            # Set flag to prevent recursive save
            instance._creating_preview = True
            instance.preview_image = img_path
            instance.save()
        except Exception as e:
            logger.error(f"Error creating preview image: {e}")
        finally:
            # Always remove the flag, even if an error occurs
            delattr(instance, '_creating_preview')

@receiver(post_delete, sender=Dokument2)
def remove_file(sender, instance, **kwargs):
    paths = [field.path for field in (instance.dokument, instance.preview_image) if field]

    def remove():
        for path in paths:
            if os.path.isfile(path):
                os.remove(path)

    # Only once the deletion is committed: if it is rolled back, the files must remain
    transaction.on_commit(remove)

class DokumentColor2(models.Model):
    name = models.CharField(max_length=50, verbose_name=_('Farbname'))
    color = models.CharField(max_length=7, verbose_name=_('Farbcodes'))

    history = HistoricalRecords()

    def __str__(self):
        return self.name

    def luminance(self):
        """Wahrgenommene Helligkeit (0 = schwarz, 1 = weiß) aus dem Hex-Farbcode.

        Ungültige Farbcodes liefern 2, damit sie beim Sortieren am Ende landen.
        """
        code = (self.color or '').strip().lstrip('#')
        if len(code) == 3:
            code = ''.join(ch * 2 for ch in code)
        try:
            r, g, b = (int(code[i:i + 2], 16) / 255 for i in (0, 2, 4))
        except ValueError:
            return 2
        if len(code) != 6:
            return 2
        return 0.2126 * r + 0.7152 * g + 0.0722 * b

def verify_image(image):
    from PIL import Image
    try:
        img = Image.open(image)
        img.verify()
        return True
    except Exception:
        return False

def remove_meta_data(image):
    from PIL import Image, ImageOps

    img = Image.open(image)

    # Apply EXIF orientation before stripping metadata so the rotation is
    # baked into the pixel data and not lost when EXIF is removed.
    img = ImageOps.exif_transpose(img)

    # JPEG does not support transparency; flatten RGBA/P onto a white background
    if img.mode in ("RGBA", "P"):
        background = Image.new("RGB", img.size, (255, 255, 255))
        background.paste(img, mask=img.split()[-1] if img.mode == "RGBA" else None)
        img = background
    elif img.mode != "RGB":
        img = img.convert("RGB")

    data = list(img.getdata())
    image_without_exif = Image.new(img.mode, img.size)
    image_without_exif.putdata(data)

    # Encode as optimized/progressive JPEG
    img_io = io.BytesIO()
    image_without_exif.save(img_io, format="JPEG", optimize=True)

    # Ensure the returned filename has .jpg extension
    base = image.name.split('/')[-1] if hasattr(image, 'name') else 'image'
    base = os.path.splitext(base)[0] + '.jpg'
    return ContentFile(img_io.getvalue(), name=base)


def calculate_small_image(image, size=(750, 750), jpeg_quality=85, background_color=(255, 255, 255)):
    # Open the image
    img = Image.open(image)

    # Apply EXIF-based orientation correction (handles 1-8)
    try:
        img = ImageOps.exif_transpose(img)
    except Exception:
        pass

    # Ensure RGB for JPEG; handle transparency if present
    if img.mode not in ("RGB", "L"):
        try:
            if "A" in img.getbands():
                background = Image.new("RGB", img.size, background_color)
                background.paste(img, mask=img.split()[-1])
                img = background
            else:
                img = img.convert("RGB")
        except Exception:
            img = img.convert("RGB")

    # Create thumbnail with high-quality resampling
    try:
        img.thumbnail(size, resample=Image.LANCZOS)
    except Exception:
        img.thumbnail(size)

    # Encode as optimized/progressive JPEG
    img_io = io.BytesIO()
    img.save(img_io, format="JPEG", quality=jpeg_quality, optimize=True, progressive=True)

    # Ensure the returned filename has .jpg extension
    base = image.name.split('/')[-1] if hasattr(image, 'name') else 'image'
    base = os.path.splitext(base)[0] + '.jpg'
    return ContentFile(img_io.getvalue(), name=base)


class Einsatzland2(OrgModel):
    name = models.CharField(max_length=50, verbose_name=_('Einsatzland'))
    code = models.CharField(max_length=2, verbose_name=_('Einsatzland-Code'), help_text=_('Zweistelliger ISO-Code des Einsatzlandes (z.B. DE, CH, AT, ...)'))

    notfallnummern = models.TextField(verbose_name=_('Notfallnummern'), null=True, blank=True)
    arztpraxen = models.TextField(verbose_name=_('Arztpraxen'), null=True, blank=True)
    apotheken = models.TextField(verbose_name=_('Apotheken'), null=True, blank=True)
    informationen = models.TextField(verbose_name=_('Weitere Informationen'), null=True, blank=True)

    history = HistoricalRecords()
    class Meta:
        verbose_name = _('Einsatzland')
        verbose_name_plural = _('Einsatzländer')
        ordering = ['name', 'code']

    def __str__(self):
        return self.name

class Einsatzstelle2(OrgModel):
    name = models.CharField(max_length=50, verbose_name=_('Einsatzstelle'))
    land = models.ForeignKey(Einsatzland2, on_delete=models.CASCADE, verbose_name=_('Einsatzland'), null=True, blank=True)

    partnerorganisation = models.TextField(verbose_name=_('Partnerorganisation'), null=True, blank=True)
    arbeitsvorgesetzter = models.TextField(verbose_name=_('Arbeitsvorgesetzte:r'), null=True, blank=True)
    mentor = models.TextField(verbose_name=_('Mentor:in'), null=True, blank=True)
    botschaft = models.TextField(verbose_name=_('Botschaft'), null=True, blank=True)
    konsulat = models.TextField(verbose_name=_('Konsulat'), null=True, blank=True)
    informationen = models.TextField(verbose_name=_('Weitere Informationen'), null=True, blank=True)

    start_geplant = models.CharField(max_length=6, blank=True, null=True, verbose_name=_('Start geplant'), help_text=_('Das Datum wann der Einsatzstart geplant ist (Format: DD.MM. (z.B. 15.03.))'))
    ende_geplant = models.CharField(max_length=6, blank=True, null=True, verbose_name=_('Ende geplant'), help_text=_('Das Datum wann das Einsatzende geplant ist (Format: DD.MM. (z.B. 15.03.))'))

    max_freiwillige = models.IntegerField(blank=True, null=True, default=1, verbose_name=_('Maximale Anzahl Freiwillige'))


    history = HistoricalRecords()

    class Meta:
        verbose_name = _('Einsatzstelle')
        verbose_name_plural = _('Einsatzstellen')

    def __str__(self):
        return f"{self.name} ({self.land.name})"


    def get_notiz_count(self):
        return EinsatzstelleNotiz.objects.filter(einsatzstelle=self).count()

class Attribute(OrgModel):
    TYPE_CHOICES = [
        ('T', 'Text'),
        ('L', 'Langer Text'),
        ('N', 'Zahl'),
        ('D', 'Datum'),
        ('B', 'Wahrheitswert (Ja/Nein)'),
        ('E', 'E-Mail'),
        ('P', 'Telefon'),
        ('C', 'Auswahl')
    ]

    name = models.CharField(max_length=50, verbose_name=_('Bezeichnung'), help_text=_('Name des benutzerdefinierten Datenfelds'))
    type = models.CharField(max_length=1, choices=TYPE_CHOICES, verbose_name=_('Datentyp'), default='T', help_text=_('Art der Daten, die in diesem Feld gespeichert werden'))
    value_for_choices = models.CharField(null=True, blank=True, max_length=250, verbose_name=_('Auswahloptionen'), help_text=_('Nur für Datentyp "Auswahl": Kommagetrennte Optionen, z.B. "Vegan, Vegetarisch, Konventionell"'))
    person_cluster = models.ManyToManyField(PersonCluster, verbose_name=_('Für Benutzergruppen'), help_text=_('Benutzergruppen, für die dieses Feld relevant ist'))
    visible_in_profile = models.BooleanField(default=True, verbose_name=_('Im Profil anzeigen'), help_text=_('Aktivieren, um das Feld im Profil auch für die Freiwillige sichtbar zu machen'))

    class Meta:
        verbose_name = _('Eigenes Feld')
        verbose_name_plural = _('Eigene Felder')

    def __str__(self):
        return self.name


class UserAttribute(OrgModel):
    user = models.ForeignKey(User, on_delete=models.CASCADE, verbose_name=_('Benutzer:in'))
    attribute = models.ForeignKey(Attribute, on_delete=models.CASCADE, verbose_name=_('Eigenes Feld'))
    value = models.TextField(verbose_name=_('Wert'), null=True, blank=True)

    class Meta:
        verbose_name = _('Eigenes Feld Benutzer:in')
        verbose_name_plural = _('Eigene Felder Benutzer:innen')

    def __str__(self):
        return self.user.first_name + ' ' + self.user.last_name + ' - ' + self.attribute.name


class Notfallkontakt2(OrgModel):
    first_name = models.CharField(max_length=50, verbose_name=_('Vorname'), help_text=_('Vorname des Notfallkontakts'))
    last_name = models.CharField(max_length=50, verbose_name=_('Nachname'), help_text=_('Nachname des Notfallkontakts'))
    phone_work = models.CharField(max_length=20, blank=True, null=True, verbose_name=_('Telefon (Arbeit)'), help_text=_('Geschäftliche Telefonnummer'))
    phone = models.CharField(max_length=20, blank=True, null=True, verbose_name=_('Telefon (Mobil)'), help_text=_('Mobiltelefonnummer'))
    email = models.EmailField(max_length=100, blank=True, null=True, verbose_name=_('E-Mail'), help_text=_('E-Mail-Adresse des Notfallkontakts'))
    user = models.ForeignKey(User, on_delete=models.CASCADE, verbose_name=_('Benutzer:in'), null=True, blank=True, help_text=_('Zugehörige:r Benutzer:in, für den dieser Notfallkontakt gilt'))

    class Meta:
        verbose_name = _('Notfallkontakt')
        verbose_name_plural = _('Notfallkontakte')

    def __str__(self):
        return self.first_name + ' ' + self.last_name


class Ampel2(OrgModel):
    CHOICES = [
        ('G', 'Grün'),
        ('Y', 'Gelb'),
        ('R', 'Rot'),
    ]

    user = models.ForeignKey(User, on_delete=models.CASCADE, verbose_name=_('Benutzer:in'), help_text=_('Benutzer:in, für den dieser Status gilt'))
    status = models.CharField(max_length=1, choices=CHOICES, verbose_name=_('Status'), help_text=_('Aktueller Status (Grün = alles in Ordnung, Gelb = Aufmerksamkeit nötig, Rot = unmittelbare Hilfe erforderlich)'))
    comment = models.TextField(blank=True, null=True, verbose_name=_('Kommentar'), help_text=_('Kommentar zur Erläuterung des Status'))
    date = models.DateTimeField(default=timezone.now, verbose_name=_('Erstellt am'))
    read = models.BooleanField(default=False, verbose_name=_('Gelesen'), help_text=_('Zeigt an, ob die Ampel als gelesen markiert ist'))
    create_manuell = models.BooleanField(default=False, verbose_name=_('Manuell eingetragen'), help_text=_('Von der Organisation eingetragen'))
    submission_key = models.UUIDField(null=True, blank=True)

    class Meta:
        verbose_name = _('Ampelmeldung')
        verbose_name_plural = _('Ampelmeldungen')

    def __str__(self):
        return self.user.first_name + ' ' + self.user.last_name + ' - ' + self.status

    def save(self, *args, **kwargs):
        # Manuell von der Organisation eingetragene Meldungen gelten immer als gelesen
        if self.create_manuell:
            self.read = True
            update_fields = kwargs.get('update_fields')
            if update_fields is not None and 'read' not in update_fields:
                kwargs['update_fields'] = [*update_fields, 'read']
        super().save(*args, **kwargs)


AMPEL_REMINDER_DEFAULT_TEXT = (
    'Bitte gib zeitnah deine Ampelmeldung ab. '
    'So wissen wir, wie es dir geht und können dich bei Bedarf unterstützen.'
)


class AmpelConfiguration(OrgModel):
    person_cluster = models.OneToOneField(
        PersonCluster,
        on_delete=models.CASCADE,
        related_name='ampel_configuration',
        verbose_name=_('Benutzergruppe'),
    )
    enabled = models.BooleanField(
        default=False,
        verbose_name=_('Aktiv'),
        help_text=_('Wenn aktiviert, werden Ampel-Erinnerungen im konfigurierten Zeitraum gesendet.'),
    )
    LANGUAGE_CHOICES = [
        ('de', _('Deutsch')),
        ('en', _('Englisch')),
    ]
    language = models.CharField(
        max_length=2,
        choices=LANGUAGE_CHOICES,
        default='de',
        verbose_name=_('Sprache'),
        help_text=_('Sprache der Erinnerungs-E-Mail (nur diese Sprache wird angezeigt).'),
    )
    reminder_interval_days = models.IntegerField(
        default=14,
        validators=[validators.MinValueValidator(0)],
        verbose_name=_('Intervall (Tage)'),
        help_text=_('Anzahl der Tage zwischen Ampel-Erinnerungen. 0 = Erinnerungen deaktiviert.'),
    )
    reminder_start_date = models.DateField(
        blank=True,
        null=True,
        verbose_name=_('Erinnerungen ab'),
        help_text=_('Ab diesem Datum werden Erinnerungen gesendet. Leer = kein Startdatum.'),
    )
    reminder_end_date = models.DateField(
        blank=True,
        null=True,
        verbose_name=_('Erinnerungen bis'),
        help_text=_('Bis zu diesem Datum werden Erinnerungen gesendet. Leer = kein Enddatum.'),
    )
    message_text = models.TextField(
        default=AMPEL_REMINDER_DEFAULT_TEXT,
        verbose_name=_('Nachrichtentext'),
        help_text=_('Text für E-Mail- und Push-Erinnerungen an Ampelmeldungen'),
    )

    class Meta:
        verbose_name = _('Ampel-Erinnerung')
        verbose_name_plural = _('Ampel-Erinnerungen')

    def __str__(self):
        return f'{self.person_cluster.name} – Ampel-Erinnerung'

    def is_within_reminder_period(self, today=None):
        """True if today is within optional start/end dates (unset = no restriction)."""
        today = today or timezone.now().date()
        if self.reminder_start_date and today < self.reminder_start_date:
            return False
        if self.reminder_end_date and today > self.reminder_end_date:
            return False
        return True

    def reminders_are_active(self, today=None):
        """True when enabled and today is within the reminder period."""
        return self.enabled and self.is_within_reminder_period(today=today)


class AufgabenCluster(OrgModel):
    TYPE_CHOICES = [
        ('V', 'Vor Einsatz'),
        ('W', 'Während Einsatz'),
        ('N', 'Nach Einsatz'),
    ]

    name = models.CharField(max_length=50, verbose_name=_('Kategoriename'), help_text=_('Name der Aufgabenkategorie'))
    person_cluster = models.ManyToManyField(PersonCluster, verbose_name=_('Für Benutzergruppen'), help_text=_('Benutzergruppen, für die diese Kategorie relevant ist'))
    type = models.CharField(max_length=1, choices=TYPE_CHOICES, verbose_name=_('Zeitraum'), help_text=_('Zeitraum, in dem Aufgaben dieser Kategorie anfallen (nur für Freiwillige)'), null=True, blank=True)
    class Meta:
        verbose_name = _('Aufgabenkategorie')
        verbose_name_plural = _('Aufgabenkategorien')

    def __str__(self):
        return self.name + ' - ' + ', '.join([pc.name for pc in self.person_cluster.all()])

class Aufgabe2(OrgModel):

    name = models.CharField(max_length=50, verbose_name=_('Name'), help_text=_('Name der Aufgabe'))
    beschreibung = models.TextField(null=True, blank=True, verbose_name=_('Beschreibung'), help_text=_('Ausführliche Beschreibung der Aufgabe'))
    mitupload = models.BooleanField(default=True, verbose_name=_('Datei-Upload erforderlich'), help_text=_('Ermöglicht und erfordert das Hochladen von Dateien bei dieser Aufgabe'))
    requires_submission = models.BooleanField(default=True, verbose_name=_('Bestätigung erforderlich'), help_text=_('Wenn aktiviert, wird die Aufgabe nach Erledigung als pending markiert und muss manuell als erledigt bestätigt werden'))
    with_email_notification = models.BooleanField(default=True, verbose_name=_('E-Mail-Benachrichtigung'), help_text=_('Wenn aktiviert, wird eine E-Mail-Benachrichtigung an die Organisation gesendet, wenn die Aufgabe erledigt ist'))
    faellig_art = models.ForeignKey(AufgabenCluster, on_delete=models.SET_NULL, null=True, blank=True, verbose_name=_('Kategorie'), help_text=_('Kategorie dieser Aufgabe, bestimmt den Zeitraum'))
    faellig_tag = models.IntegerField(blank=True, null=True, verbose_name=_('Fällig am Tag'), validators=[validators.MinValueValidator(1), validators.MaxValueValidator(31)], help_text=_('Tag im Monat, an dem die Aufgabe fällig ist (1-31)'))
    faellig_monat = models.IntegerField(blank=True, null=True, verbose_name=_('Fällig im Monat'), validators=[validators.MinValueValidator(1), validators.MaxValueValidator(12)], help_text=_('Monat, in dem die Aufgabe fällig ist (1-12)'))
    faellig_tage_nach_start = models.IntegerField(blank=True, null=True, verbose_name=_('Tage nach Einsatzbeginn'), validators=[validators.MinValueValidator(0)], help_text=_('Anzahl der Tage nach Einsatzbeginn, wann die Aufgabe fällig ist'))
    faellig_tage_vor_ende = models.IntegerField(blank=True, null=True, verbose_name=_('Tage vor Einsatzende'), validators=[validators.MinValueValidator(0)], help_text=_('Anzahl der Tage vor Einsatzende, wann die Aufgabe fällig ist'))
    repeat_push_days = models.IntegerField(default=7, verbose_name=_('Wartezeit bis nächste Benachrichtigung'), validators=[validators.MinValueValidator(0)], help_text=_('Anzahl der Tage, die gewartet wird, bevor eine neue Benachrichtigung für eine nicht erledigte Aufgabe gesendet wird'))
    person_cluster = models.ManyToManyField(PersonCluster, verbose_name=_('Für Benutzergruppen'), help_text=_('Benutzergruppen, für die diese Aufgabe relevant ist'))
    wiederholung = models.BooleanField(default=False, verbose_name=_('Regelmäßige Wiederholung'), help_text=_('Wenn aktiviert, wird die Aufgabe regelmäßig wiederholt'))
    wiederholung_interval_wochen = models.IntegerField(blank=True, null=True, verbose_name=_('Wiederholung alle x Wochen'), validators=[validators.MinValueValidator(0)], help_text=_('Wiederholungsintervall in Wochen'))
    wiederholung_ende = models.DateField(blank=True, null=True, verbose_name=_('Wiederholung bis'), help_text=_('Datum, bis zu dem die Aufgabe wiederholt wird'))
    attachment = models.FileField(upload_to='aufgaben_attachments/', blank=True, null=True, verbose_name=_('Anhang'), help_text=_('Optionale Datei als Anhang für diese Aufgabe'))
    visible_by_team = models.BooleanField(default=False, verbose_name=_('Für Team sichtbar'), help_text=_('Aktivieren, um die Aufgabe auch für Teammitglieder mit gleichem Land sichtbar zu machen (nur für Aufgaben für Freiwillige)'))

    history = HistoricalRecords()

    class Meta:
        verbose_name = _('Aufgabe')
        verbose_name_plural = _('Aufgaben')

    def __str__(self):
        return self.name


class UserAufgaben(OrgModel):
    WIEDERHOLUNG_CHOICES = [
        ('T', 'Täglich'),
        ('W', 'Wöchentlich'),
        ('M', 'Monatlich'),
        ('J', 'Jährlich'),
        ('N', 'Nicht wiederholen')
    ]

    user = models.ForeignKey(User, on_delete=models.CASCADE, verbose_name=_('Benutzer:in'), help_text=_('Benutzer:in, dem diese Aufgabe zugewiesen ist'), db_index=True)
    aufgabe = models.ForeignKey(Aufgabe2, on_delete=models.CASCADE, verbose_name=_('Aufgabe'), help_text=_('Die zugewiesene Aufgabe'), db_index=True)
    personalised_description = models.TextField(blank=True, null=True, verbose_name=_('Persönliche Notizen'), help_text=_('Individuelle Anmerkungen zu dieser Aufgabe'))
    erledigt = models.BooleanField(default=False, verbose_name=_('Abgeschlossen'), help_text=_('Zeigt an, ob die Aufgabe abgeschlossen ist'))
    pending = models.BooleanField(default=False, verbose_name=_('Pending'), help_text=_('Zeigt an, dass die Aufgabe begonnen aber noch nicht abgeschlossen wurde'))
    datetime = models.DateTimeField(auto_now_add=True, verbose_name=_('Erstellt am'))
    faellig = models.DateField(blank=True, null=True, verbose_name=_('Fälligkeitsdatum'), help_text=_('Datum, bis zu dem die Aufgabe erledigt sein sollte'))
    last_reminder = models.DateField(blank=True, null=True, verbose_name=_('Letzte Erinnerung'), help_text=_('Datum der letzten versendeten Erinnerung'))
    erledigt_am = models.DateField(blank=True, null=True, verbose_name=_('Abgeschlossen am'), help_text=_('Datum, an dem die Aufgabe abgeschlossen wurde'))
    file = models.FileField(upload_to='uploads/', max_length=255, blank=True, null=True, verbose_name=_('Angehängte Datei'), help_text=_('Datei, die für diese Aufgabe hochgeladen wurde'))
    file_list = models.JSONField(blank=True, null=True, verbose_name=_('Angehängte Dateien'), help_text=_('Dateien, die für diese Aufgabe hochgeladen wurden'))
    file_downloaded_of = models.ManyToManyField(User, blank=True, verbose_name=_('Dateien heruntergeladen von'), help_text=_('Benutzer, die die Dateien heruntergeladen haben'), related_name='file_downloaded_of')
    benachrichtigung_cc = models.CharField(max_length=255, blank=True, null=True, verbose_name=_('E-Mail-Kopie an'), help_text=_('Weitere E-Mail-Adressen, die Benachrichtigungen erhalten sollen (kommagetrennt)'))
    history = HistoricalRecords()

    def save(self, *args, **kwargs):
        from FW.models import Freiwilliger

        if self.aufgabe.wiederholung and self.erledigt:
            # Check if interval is properly configured
            if self.aufgabe.wiederholung_interval_wochen is not None:
                # Check if there's no end date or if the current date is before the end date
                if self.aufgabe.wiederholung_ende is None or datetime.now().date() < self.aufgabe.wiederholung_ende:
                    # Handle case where faellig might be None
                    current_date = datetime.now().date()
                    if self.faellig is None:
                        new_date = current_date
                    else:
                        new_date = max(current_date, self.faellig)

                    self.faellig = new_date + timedelta(days=self.aufgabe.wiederholung_interval_wochen * 7)
                    self.erledigt = False
                    self.pending = False

        if not self.faellig:

            faellig_date = datetime(datetime.now().year, self.aufgabe.faellig_monat or 1, self.aufgabe.faellig_tag or 1).date()
            while faellig_date < datetime.now().date():
                faellig_date = faellig_date.replace(year=faellig_date.year+1)

            if Freiwilliger.objects.filter(org=self.org, user=self.user, user__customuser__person_cluster__in=self.aufgabe.person_cluster.all()).exists():
                freiwilliger = Freiwilliger.objects.get(org=self.org, user=self.user, user__customuser__person_cluster__in=self.aufgabe.person_cluster.all())

                start_date = freiwilliger.start_real or freiwilliger.start_geplant
                end_date = freiwilliger.ende_real or freiwilliger.ende_geplant

                if self.aufgabe.faellig_tage_nach_start:
                    self.faellig = start_date + timedelta(days=self.aufgabe.faellig_tage_nach_start)
                elif self.aufgabe.faellig_tage_vor_ende:
                    self.faellig = end_date - timedelta(days=self.aufgabe.faellig_tage_vor_ende)
                elif self.aufgabe.faellig_monat:
                    year = start_date.year if start_date else datetime.now().year

                    try:
                        while self.aufgabe.faellig_art.type == 'V' and faellig_date > start_date:
                            faellig_date = faellig_date.replace(year=year-1)

                        while self.aufgabe.faellig_art.type == 'W' and faellig_date < start_date:
                            faellig_date = faellig_date.replace(year=year+1)
                        while self.aufgabe.faellig_art.type == 'W' and faellig_date > end_date:
                            faellig_date = faellig_date.replace(year=year-1)

                        while self.aufgabe.faellig_art.type == 'N' and faellig_date < end_date:
                                faellig_date = faellig_date.replace(year=year+1)
                    except:
                        pass

                    self.faellig = faellig_date

            elif self.aufgabe.faellig_monat:
                self.faellig = faellig_date


        super(UserAufgaben, self).save(*args, **kwargs)


    def send_reminder_email(self):
        from Global.send_email import send_aufgaben_email
        send_aufgaben_email(self, self.user.org)


    class Meta:
        verbose_name = _('Benutzeraufgabe')
        verbose_name_plural = _('Benutzeraufgaben')

    def __str__(self):
        return self.user.first_name + ' ' + self.user.last_name + ' - ' + self.aufgabe.name


class Post2(OrgModel):
    user = models.ForeignKey(User, on_delete=models.CASCADE, verbose_name=_('Benutzer'), help_text=_('Benutzer, der den Post erstellt hat'))
    title = models.CharField(max_length=50, verbose_name=_('Post-Titel'), help_text=_('Titel des Posts'))
    text = models.TextField(verbose_name=_('Text'), help_text=_('Text des Posts'), null=True, blank=True)
    image = models.ImageField(upload_to='posts/', blank=True, null=True, verbose_name=_('Bild'), help_text=_('Bild des Posts'))
    attachment = models.FileField(upload_to='posts/attachments/', blank=True, null=True, verbose_name=_('Anhang'), help_text=_('PDF-, Word- oder Excel-Dokument des Posts'))
    date = models.DateTimeField(auto_now_add=True, verbose_name=_('Erstellt am'))
    date_updated = models.DateTimeField(auto_now=True, verbose_name=_('Aktualisiert am'))
    has_survey = models.BooleanField(default=False, verbose_name=_('Umfrage'), help_text=_('Post enthält eine Umfrage'))
    person_cluster = models.ManyToManyField(PersonCluster, verbose_name=_('Für Benutzergruppen'), help_text=_('Benutzergruppen, für die dieser Post relevant ist'), blank=True)
    already_sent_to = models.ManyToManyField(User, verbose_name=_('Bereits gesendet an'), help_text=_('Benutzer, die diesen Post bereits erhalten haben'), blank=True, related_name='already_sent_to')

    history = HistoricalRecords()

    def get_response_count(self):
        return PostResponse.objects.filter(original_post=self).count()

    def get_all_responses(self):
        return PostResponse.objects.filter(original_post=self)

    def get_attachment_type(self):
        """``"pdf"``, ``"word"``, ``"excel"`` or ``None`` (no attachment)."""
        if not self.attachment or not self.attachment.name:
            return None
        ext = os.path.splitext(self.attachment.name)[1].lower()
        if ext == '.pdf':
            return 'pdf'
        if ext in ('.xls', '.xlsx'):
            return 'excel'
        return 'word'

    def get_attachment_filename(self):
        if not self.attachment or not self.attachment.name:
            return ''
        return os.path.basename(self.attachment.name)

    class Meta:
        verbose_name = _('Post')
        verbose_name_plural = _('Posts')

    def __str__(self):
        return self.title


@receiver(post_save, sender=Post2)
def send_new_post_email_task_receiver(sender, instance, created, **kwargs):
    if created:
        from Global.tasks import send_new_post_email_task
        send_new_post_email_task.s(instance.id).apply_async(countdown=15*60)


class PostResponse(OrgModel):
    original_post = models.ForeignKey(Post2, on_delete=models.CASCADE, verbose_name=_('Originaler Post'), help_text=_('Originaler Post, auf den dieser Post antwortet'))
    user = models.ForeignKey(User, on_delete=models.CASCADE, verbose_name=_('Benutzer'), help_text=_('Benutzer, der die Antwort erstellt hat'))
    text = models.TextField(verbose_name=_('Text'), help_text=_('Text der Antwort'), null=True, blank=True)
    image = models.ImageField(upload_to='posts/', blank=True, null=True, verbose_name=_('Bild'), help_text=_('Bild der Antwort'))
    date_created = models.DateTimeField(auto_now_add=True, verbose_name=_('Erstellt am'))
    date_updated = models.DateTimeField(auto_now=True, verbose_name=_('Aktualisiert am'))

    class Meta:
        verbose_name = _('Post Antwort')
        verbose_name_plural = _('Post Antworten')

    def __str__(self):
        return self.user.get_full_name() + ' - ' + self.original_post.title + ' - ' + self.text[:50] + '...'


class PostSurveyQuestion(OrgModel):
    post = models.OneToOneField(Post2, on_delete=models.CASCADE, related_name='survey_question', verbose_name=_('Post'))
    question_text = models.CharField(max_length=200, verbose_name=_('Frage'), help_text=_('Text der Umfragefrage'))

    class Meta:
        verbose_name = _('Umfragefrage')
        verbose_name_plural = _('Umfragefragen')

    def __str__(self):
        return self.question_text


class PostSurveyAnswer(OrgModel):
    question = models.ForeignKey(PostSurveyQuestion, on_delete=models.CASCADE, related_name='survey_answers', verbose_name=_('Frage'))
    answer_text = models.CharField(max_length=100, verbose_name=_('Antwort'), help_text=_('Text der Antwortmöglichkeit'))
    votes = models.ManyToManyField(User, verbose_name=_('Benutzer, die an der Umfrage teilgenommen haben'), blank=True)

    class Meta:
        verbose_name = _('Umfrageantwort')
        verbose_name_plural = _('Umfrageantworten')

    def __str__(self):
        return self.answer_text


class Bilder2(OrgModel):
    user = models.ForeignKey(User, on_delete=models.CASCADE, verbose_name=_('Benutzer'))
    titel = models.CharField(max_length=100, verbose_name=_('Bildtitel'))
    beschreibung = models.TextField(blank=True, null=True, verbose_name=_('Beschreibung'))
    date_created = models.DateTimeField(auto_now_add=True, verbose_name=_('Erstellt am'))
    date_updated = models.DateTimeField(auto_now=True, verbose_name=_('Aktualisiert am'))
    submission_key = models.UUIDField(blank=True, null=True)

    history = HistoricalRecords()

    class Meta:
        verbose_name = _('Bild')
        verbose_name_plural = _('Bilder')

    def __str__(self):
        return self.titel

    def get_size(self):
        """Get the size of the image."""
        size = 0
        for gallery_object in self.bildergallery2_set.all():
            if hasattr(gallery_object.image, 'path'):
                try:
                    size += os.path.getsize(gallery_object.image.path)
                except (OSError, ValueError):
                    pass
        return size

    def get_comment_count(self):
        """Get total number of comments for this image."""
        from Global.models import BilderComment
        return BilderComment.objects.filter(bilder=self).count()

    def get_reaction_summary(self):
        """Get a summary of reactions grouped by emoji."""
        from django.db.models import Count
        from Global.models import BilderReaction
        possible_reactions = BilderReaction.EMOJI_CHOICES
        reactions = []
        for reaction in possible_reactions:
            reactions.append({
                'emoji': reaction[0],
                'count': BilderReaction.objects.filter(bilder=self, emoji=reaction[0]).count()
            })
        reactions.sort(key=lambda x: x['count'], reverse=True)
        return reactions

    def get_my_reaction(self, user):
        """Get the specified user's reaction for this image."""
        from Global.models import BilderReaction
        return BilderReaction.objects.filter(bilder=self, user=user).first()

    def get_all_reactions_with_users(self):
        """Get all reactions for this image grouped by emoji with user details."""
        from Global.models import BilderReaction
        reactions_by_emoji = {}

        for reaction in BilderReaction.objects.filter(bilder=self).select_related('user').order_by('emoji', 'date_created'):
            emoji = reaction.emoji
            if emoji not in reactions_by_emoji:
                reactions_by_emoji[emoji] = []

            reactions_by_emoji[emoji].append({
                'user_id': reaction.user.id,
                'user_identifier': reaction.user.customuser.get_identifier(),
                'user_name': reaction.user.get_full_name() or reaction.user.username,
                'date_created': reaction.date_created
            })

        return reactions_by_emoji

class BilderComment(OrgModel):
    bilder = models.ForeignKey(Bilder2, on_delete=models.CASCADE, related_name='comments', verbose_name=_('Bild'))
    user = models.ForeignKey(User, on_delete=models.CASCADE, verbose_name=_('Benutzer'))
    comment = models.TextField(max_length=500, verbose_name=_('Kommentar'))
    date_created = models.DateTimeField(auto_now_add=True, verbose_name=_('Erstellt am'))
    date_updated = models.DateTimeField(auto_now=True, verbose_name=_('Aktualisiert am'))

    history = HistoricalRecords()

    class Meta:
        verbose_name = _('Bildkommentar')
        verbose_name_plural = _('Bildkommentare')
        ordering = ['-date_created']

    def __str__(self):
        return f'{self.user.get_full_name()}: {self.comment[:50]}...'


class BilderReaction(OrgModel):
    EMOJI_CHOICES = [
        ('👍', _('Daumen hoch')),
        ('❤️', _('Herz')),
        ('😂', _('Lachen')),
        ('😮', _('Überrascht')),
        ('😢', _('Traurig')),
        ('😡', _('Wütend')),
    ]

    bilder = models.ForeignKey(Bilder2, on_delete=models.CASCADE, related_name='reactions', verbose_name=_('Bild'))
    user = models.ForeignKey(User, on_delete=models.CASCADE, verbose_name=_('Benutzer'))
    emoji = models.CharField(max_length=10, choices=EMOJI_CHOICES, verbose_name=_('Emoji'))
    date_created = models.DateTimeField(auto_now_add=True, verbose_name=_('Erstellt am'))

    history = HistoricalRecords()

    class Meta:
        verbose_name = _('Bildreaktion')
        verbose_name_plural = _('Bildreaktionen')
        unique_together = ['bilder', 'user']  # Only one reaction per user per image

    def __str__(self):
        return f'{self.user.get_full_name()}: {self.emoji} auf {self.bilder.titel}'


class BilderGallery2(OrgModel):
    image = models.ImageField(upload_to='bilder/', verbose_name=_('Bild'))

    small_image = models.ImageField(upload_to='bilder/small/', blank=True, null=True, verbose_name=_('Kleines Bild'))
    bilder = models.ForeignKey(Bilder2, on_delete=models.CASCADE, verbose_name=_('Bild'))

    history = HistoricalRecords()

    class Meta:
        verbose_name = _('Bilder Gallery')
        verbose_name_plural = _('Bilder Galleries')

    def __str__(self):
        return self.image.name

    def save(self, *args, **kwargs):
        if not verify_image(self.image):
            raise ValueError("Ungültiges Bild")
        elif self.image and not self.small_image:
            self.small_image = calculate_small_image(self.image)

        if self.image:
            self.image = remove_meta_data(self.image)
            if self.small_image and False:
                self.small_image = remove_meta_data(self.small_image)

        super().save(*args, **kwargs)


@receiver(pre_delete, sender=BilderGallery2)
def delete_bilder_files(sender, instance, **kwargs):
    """Delete image files when BilderGallery instance is deleted."""
    try:
        # Delete main image file if it exists
        if instance.image:
            if os.path.isfile(instance.image.path):
                os.remove(instance.image.path)

        # Delete small image file if it exists
        if instance.small_image:
            if os.path.isfile(instance.small_image.path):
                os.remove(instance.small_image.path)
    except Exception as e:
        print(f"Error deleting image files: {str(e)}")



class ProfilUser2(OrgModel):
    user = models.ForeignKey(User, on_delete=models.CASCADE, verbose_name=_('Benutzer'))
    attribut = models.CharField(max_length=50, verbose_name=_('Attribut'), help_text=_('Attribut, das gespeichert werden soll'))
    value = models.TextField(verbose_name=_('Wert'), help_text=_('Wert, der gespeichert werden soll'))

    history = HistoricalRecords()

    class Meta:
        verbose_name = _('Profil User')
        verbose_name_plural = _('Profil User')

    def __str__(self):
        return self.user.first_name + ' ' + self.user.last_name + ' - ' + self.attribut


class Maintenance(models.Model):
    maintenance_start_time = models.DateTimeField(verbose_name=_('Wartung startet am'))
    maintenance_end_time = models.DateTimeField(verbose_name=_('Wartung endet am'))

    class Meta:
        verbose_name = _('Wartung')
        verbose_name_plural = _('Wartungen')


class PushSubscription(models.Model):
    """
    Model to store push notification subscription information for users.
    This enables web push notifications to be sent to browsers.
    """
    user = models.ForeignKey(User, on_delete=models.CASCADE, help_text=_("User who has subscribed to push notifications"))
    org = models.ForeignKey(Organisation, on_delete=models.CASCADE, help_text=_("Organization the user belongs to"))
    endpoint = models.URLField(max_length=500, help_text=_("Push subscription endpoint URL"))
    p256dh = models.CharField(max_length=500, help_text=_("User's public key for encryption"))
    auth = models.CharField(max_length=500, help_text=_("Authentication secret"))
    name = models.CharField(max_length=255, blank=True, null=True, help_text=_("Optional name for this device/browser"))
    created_at = models.DateTimeField(auto_now_add=True, help_text=_("When this subscription was created"))
    last_used = models.DateTimeField(null=True, blank=True, help_text=_("When this subscription was last used successfully"))

    class Meta:
        verbose_name = _('Push-Abonnement')
        verbose_name_plural = _('Push-Abonnements')
        unique_together = ('user', 'endpoint')

    def __str__(self):
        device_name = self.name or "Unbenanntes Gerät"
        return f"{self.user.username} - {device_name}"


class NotificationPreference(OrgModel):
    """
    Per-user choice for one notification type (see Global.notifications).
    Only stored once the user deviates from the default; a missing row means
    the registry default applies.
    """
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='notification_preferences', verbose_name=_('Benutzer:in'))
    notification_type = models.CharField(max_length=50, choices=NotificationType.choices, verbose_name=_('Benachrichtigung'))
    email = models.BooleanField(default=True, verbose_name=_('E-Mail'))
    push = models.BooleanField(default=True, verbose_name=_('Push'))
    updated_at = models.DateTimeField(auto_now=True, verbose_name=_('Geändert am'))

    class Meta:
        verbose_name = _('Benachrichtigungseinstellung')
        verbose_name_plural = _('Benachrichtigungseinstellungen')
        unique_together = ('user', 'notification_type')

    def __str__(self):
        return f"{self.user.username} - {self.get_notification_type_display()}"


class EinsatzstelleNotiz(OrgModel):
    einsatzstelle = models.ForeignKey(Einsatzstelle2, on_delete=models.CASCADE, verbose_name=_('Einsatzstelle'))
    user = models.ForeignKey(User, on_delete=models.CASCADE, verbose_name=_('Benutzer'))
    notiz = models.TextField(verbose_name=_('Notiz'), null=True, blank=True, help_text=_('Notiz der Einsatzstelle'))
    date = models.DateTimeField(auto_now_add=True, verbose_name=_('Erstellt am'))
    pinned = models.BooleanField(default=False, verbose_name=_('Angeheftet'))

    class Meta:
        verbose_name = _('Einsatzstellen Notiz')
        verbose_name_plural = _('Einsatzstellen Notizen')

    def __str__(self):
        return f"{self.einsatzstelle.name} - {self.notiz[:10]}"


class StickyNote(OrgModel):
    user = models.ForeignKey(User, on_delete=models.CASCADE, verbose_name=_('Benutzer'))
    notiz = models.CharField(max_length=1000, verbose_name=_('Notiz'), null=True, blank=True, help_text=_('Notiz'))
    date = models.DateTimeField(auto_now_add=True, verbose_name=_('Erstellt am'))
    pinned = models.BooleanField(default=False, verbose_name=_('Angeheftet'))
    priority = models.IntegerField(default=0, verbose_name=_('Priorität'), help_text=_('Priorität der Notiz'))

    class Meta:
        verbose_name = _('Sticky Note')
        verbose_name_plural = _('Sticky Notes')

    def __str__(self):
        return f"{self.notiz[:10]}"


class ChangeRequest(OrgModel):
    CHANGE_TYPE_CHOICES = [
        ('einsatzland', 'Einsatzland'),
        ('einsatzstelle', 'Einsatzstelle'),
    ]

    STATUS_CHOICES = [
        ('pending', 'Ausstehend'),
        ('approved', 'Genehmigt'),
        ('rejected', 'Abgelehnt'),
        ('cancelled', 'Storniert'),
    ]

    # Core fields
    change_type = models.CharField(max_length=20, choices=CHANGE_TYPE_CHOICES, verbose_name=_('Änderungstyp'))
    object_id = models.PositiveIntegerField(verbose_name=_('Objekt-ID'))  # ID of Einsatzland2 or Einsatzstelle2
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='pending', verbose_name=_('Status'))

    # Users involved
    requested_by = models.ForeignKey(User, on_delete=models.CASCADE, related_name='change_requests_made', verbose_name=_('Angefragt von'))
    reviewed_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='change_requests_reviewed', verbose_name=_('Geprüft von'))

    # Change data
    field_changes = models.JSONField(verbose_name=_('Feldänderungen'), help_text=_('Gespeicherte Feldänderungen als JSON'))
    reason = models.TextField(blank=True, verbose_name=_('Begründung'), help_text=_('Begründung für die Änderung'))
    review_comment = models.TextField(blank=True, verbose_name=_('Prüfungskommentar'), help_text=_('Kommentar des Prüfers'))

    # Timestamps
    created_at = models.DateTimeField(auto_now_add=True, verbose_name=_('Erstellt am'))
    reviewed_at = models.DateTimeField(null=True, blank=True, verbose_name=_('Geprüft am'))

    history = HistoricalRecords()

    class Meta:
        verbose_name = _('Änderungsantrag')
        verbose_name_plural = _('Änderungsanträge')
        ordering = ['-created_at']

    def __str__(self):
        obj_name = self.get_object_name()
        return f'{self.get_change_type_display()}: {obj_name} - {self.get_status_display()}'

    def get_object(self):
        """Get the actual object being changed"""
        try:
            if self.change_type == 'einsatzland':
                return Einsatzland2.objects.filter(id=self.object_id, org=self.org).first()
            elif self.change_type == 'einsatzstelle':
                return Einsatzstelle2.objects.filter(id=self.object_id, org=self.org).first()
        except Exception as e:
            logger.error(f"Error getting object for ChangeRequest {self.id}: {e}")
        return None

    def get_object_name(self):
        """Get the name of the object being changed"""
        try:
            obj = self.get_object()
            return str(obj) if obj else '[Gelöschtes Objekt]'
        except Exception as e:
            logger.error(f"Error getting object name for ChangeRequest {self.id}: {e}")
            return '[Gelöschtes Objekt]'

    def apply_changes(self):
        """Apply the approved changes to the actual object"""
        if self.status != 'approved':
            raise ValueError('Nur genehmigte Änderungsanträge können angewendet werden')

        try:
            # Get object without org filtering for proper security check
            if self.change_type == 'einsatzland':
                obj = Einsatzland2.objects.filter(id=self.object_id).first()
            elif self.change_type == 'einsatzstelle':
                obj = Einsatzstelle2.objects.filter(id=self.object_id).first()
            else:
                obj = None

            if not obj:
                raise ValueError(f'Objekt mit ID {self.object_id} wurde nicht gefunden')

            # Verify object belongs to same org for security
            if obj.org != self.org:
                raise ValueError('Sicherheitsfehler: Objekt gehört zu einer anderen Organisation')

            for field, new_value in self.field_changes.items():
                # Verify field exists on model
                if not hasattr(obj, field):
                    logger.warning(f"Field {field} does not exist on {obj.__class__.__name__}")
                    continue
                setattr(obj, field, new_value)
            obj.save()
            return True
        except Exception as e:
            logger.error(f"Error applying changes for ChangeRequest {self.id}: {e}")
            raise

    def get_field_changes_display(self):
        """Get a human-readable display of field changes"""
        changes = []
        try:
            obj = self.get_object()
            if obj:
                for field, new_value in self.field_changes.items():
                    try:
                        current_value = getattr(obj, field, '') or ''
                        field_obj = obj._meta.get_field(field)
                        field_verbose = field_obj.verbose_name
                        changes.append({
                            'field': field_verbose,
                            'current': current_value,
                            'new': new_value
                        })
                    except Exception as e:
                        logger.warning(f"Error getting field {field} display: {e}")
                        changes.append({
                            'field': field,
                            'current': 'Fehler beim Laden',
                            'new': new_value
                        })
        except Exception as e:
            logger.error(f"Error getting field changes display for ChangeRequest {self.id}: {e}")
        return changes


class BewerberKommentar(OrgModel):
    from BW.models import Bewerber

    bewerber = models.ForeignKey(Bewerber, on_delete=models.CASCADE, verbose_name=_('Bewerber:in'))
    user = models.ForeignKey(User, on_delete=models.CASCADE, null=True, verbose_name=_('Erstellt von'))
    comment = models.TextField(verbose_name=_('Kommentar'))
    date_created = models.DateTimeField(auto_now_add=True, null=True, verbose_name=_('Erstellt am'))

    class Meta:
        verbose_name = _('Bewerber Kommentar')
        verbose_name_plural = _('Bewerber Kommentare')
        ordering = ['-date_created']

    def __str__(self):
        return f'{self.user.get_full_name() if self.user else "Unknown"}: {self.comment[:50]}...'


class MapLocation(OrgModel):
    VISIBILITY_CHOICES = [
        ('P', 'Für alle sichtbar'),
        ('F', 'Nur für andere Freiwillige/Ehemalige in meinem Jahrgang'),
        ('O', 'Nur für Organisation')
    ]

    user = models.ForeignKey(User, on_delete=models.CASCADE, null=True, verbose_name=_('Erstellt von'))
    date_created = models.DateTimeField(auto_now_add=True, null=True, verbose_name=_('Erstellt am'))
    zip_code = models.CharField(max_length=10, verbose_name=_('PLZ'), null=True, blank=True)
    city = models.CharField(max_length=100, verbose_name=_('Stadt'))
    country = models.CharField(max_length=100, verbose_name=_('Land'), default='Deutschland')
    latitude = models.DecimalField(max_digits=9, decimal_places=6, verbose_name=_('Breitengrad'), null=True, blank=True)
    longitude = models.DecimalField(max_digits=9, decimal_places=6, verbose_name=_('Längengrad'), null=True, blank=True)
    visibility = models.CharField(max_length=1, choices=VISIBILITY_CHOICES, default='F', verbose_name=_('Sichtbarkeit'))

    class Meta:
        verbose_name = _('Karte')
        verbose_name_plural = _('Karten')
        ordering = ['-date_created']

    def __str__(self):
        return f'{self.city}, {self.country}'


class DeepTalkFrage(OrgModel):
    """Eine Deep-Talk-Frage als täglicher Impuls (siehe Global/deeptalk.py)."""
    text = models.TextField(max_length=500, verbose_name=_('Frage'), help_text=_('Text der Deep-Talk-Frage'))
    text_normalized = models.CharField(max_length=500, editable=False, verbose_name=_('Vergleichstext'), help_text=_('Normalisierter Text zur Erkennung von Duplikaten'))
    active = models.BooleanField(default=True, verbose_name=_('Aktiv'), help_text=_('Nur aktive Fragen werden als Frage des Tages ausgewählt'))
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, verbose_name=_('Erstellt von'))
    date_created = models.DateTimeField(auto_now_add=True, verbose_name=_('Erstellt am'))

    class Meta:
        verbose_name = _('Deep-Talk-Frage')
        verbose_name_plural = _('Deep-Talk-Fragen')
        ordering = ['-date_created', '-id']
        constraints = [
            models.UniqueConstraint(fields=['org', 'text_normalized'], name='unique_deeptalk_frage_per_org'),
        ]

    def __str__(self):
        return self.text[:80]

    def save(self, *args, **kwargs):
        from Global.deeptalk import normalize_for_compare
        self.text = (self.text or '').strip()
        self.text_normalized = normalize_for_compare(self.text)
        super().save(*args, **kwargs)


class DeepTalkTag(OrgModel):
    """Festgelegte Deep-Talk-Frage eines Tages – genau eine pro Organisation und Datum."""
    datum = models.DateField(verbose_name=_('Datum'))
    frage = models.ForeignKey(DeepTalkFrage, on_delete=models.CASCADE, related_name='tage', verbose_name=_('Frage'))

    class Meta:
        verbose_name = _('Deep-Talk-Frage des Tages')
        verbose_name_plural = _('Deep-Talk-Fragen der Tage')
        ordering = ['-datum']
        constraints = [
            models.UniqueConstraint(fields=['org', 'datum'], name='unique_deeptalk_tag_per_org'),
        ]

    def __str__(self):
        return f'{self.datum}: {self.frage}'
