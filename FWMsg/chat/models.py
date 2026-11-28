import uuid
from datetime import timedelta
from pathlib import Path

from django.db import models
from django.contrib.auth.models import User
from django.utils import timezone
from Global.models import OrgModel
from simple_history.models import HistoricalRecords
from Global.models import get_random_hash
from Global.models import Ampel2
_CHAT_IMAGE_EXTS = frozenset({".jpg", ".jpeg", ".png", ".gif", ".webp"})
# Document attachments by extension -> attachment type.
_CHAT_DOCUMENT_TYPES = {
    ".pdf": "pdf",
    ".doc": "word",
    ".docx": "word",
    ".xls": "excel",
    ".xlsx": "excel",
}
_CHAT_ATTACHMENT_EXTS = _CHAT_IMAGE_EXTS | set(_CHAT_DOCUMENT_TYPES)
_PDF_MAGIC = b"%PDF-"
# Own messages can be edited and deleted within this window after sending.
CHAT_MESSAGE_EDIT_WINDOW = timedelta(minutes=60)


def chat_message_image_upload_to(instance, filename):
    """Store files as ``chat_images/<uuid>.<ext>``; sets ``image_identifier`` when missing."""
    ext = Path(filename).suffix.lower()
    if ext not in _CHAT_ATTACHMENT_EXTS:
        ext = ""
    if instance.image_identifier is None:
        instance.image_identifier = uuid.uuid4()
    return f"chat_images/{instance.image_identifier}{ext}"


def _sync_chat_message_image_identifier(instance):
    if not instance.image:
        instance.image_identifier = None
    elif instance.image_identifier is None:
        instance.image_identifier = uuid.uuid4()


def _normalize_chat_message_text(text):
    if not text:
        return text
    return text.replace('\r\n', '\n').replace('\r', '\n')


def chat_attachment_type(fieldfile):
    """``"pdf"``, ``"word"``, ``"excel"``, ``"image"`` or ``None`` (no attachment).

    Uses the file extension; legacy uploads stored without extension are
    sniffed via the PDF magic bytes (they are either images or PDFs).
    """
    if not fieldfile or not fieldfile.name:
        return None
    ext = Path(fieldfile.name).suffix.lower()
    if ext:
        return _CHAT_DOCUMENT_TYPES.get(ext, "image")
    try:
        with fieldfile.storage.open(fieldfile.name, "rb") as fh:
            is_pdf = fh.read(len(_PDF_MAGIC)) == _PDF_MAGIC
    except (OSError, ValueError):
        is_pdf = False
    return "pdf" if is_pdf else "image"


def chat_attachment_is_pdf(fieldfile):
    """True if the stored attachment is a PDF."""
    return chat_attachment_type(fieldfile) == "pdf"


class ChatMessageImageUrlMixin:
    """Opaque attachment URLs (UUID); never expose storage paths to clients.

    The ``image`` field holds either an image or a document (PDF, Word, Excel).
    """

    def get_image_public_url(self):
        from django.urls import reverse

        if (
            not getattr(self, "image", None)
            or not self.image.name
            or not getattr(self, "image_identifier", None)
        ):
            return None
        return reverse(
            "serve_chat_image",
            kwargs={"image_identifier": self.image_identifier},
        )

    def get_attachment_type(self):
        """``"pdf"``, ``"word"``, ``"excel"``, ``"image"`` or ``None`` (no attachment)."""
        if not getattr(self, "image", None) or not self.image.name:
            return None
        cached = getattr(self, "_attachment_type_cache", None)
        if cached is None or cached[0] != self.image.name:
            self._attachment_type_cache = (self.image.name, chat_attachment_type(self.image))
        return self._attachment_type_cache[1]

    def is_pdf_attachment(self):
        return self.get_attachment_type() == "pdf"

    def is_document_attachment(self):
        """True for PDF, Word and Excel attachments (shown as file card, not image)."""
        return self.get_attachment_type() in ("pdf", "word", "excel")

    def get_attachment_download_url(self):
        url = self.get_image_public_url()
        return f"{url}?download=1" if url else None

    def can_be_edited(self):
        """Return True if the message is still within the edit time window."""
        return timezone.now() - self.created_at <= CHAT_MESSAGE_EDIT_WINDOW

    def can_be_deleted(self):
        """Deleting shares the edit time window."""
        return self.can_be_edited()


class ChatDirect(OrgModel):
    identifier = models.CharField(max_length=255, unique=True, null=True, blank=True)
    users = models.ManyToManyField(User, related_name='chat_directs')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    history = HistoricalRecords()

    def get_identifier(self):
        identifier = self.identifier
        if not identifier:
            identifier = get_random_hash(str(self.users.all().values_list('id', flat=True)), 64)
            # hash collision check
            while ChatDirect.objects.filter(identifier=identifier, org=self.org).exists():
                identifier = get_random_hash(str(self.users.all().values_list('id', flat=True)), 64)
            self.identifier = identifier
            self.save()
        return identifier
    
    def get_last_message(self):
        first = ChatMessageDirect.objects.filter(chat=self).order_by('-created_at').first()
        if first:
            return first.created_at 
        return timezone.now()

    def __str__(self):
        return f"{', '.join([u.username for u in self.users.all()])}"
    
    
class ChatGroup(OrgModel):
    identifier = models.CharField(max_length=255, unique=True, null=True, blank=True)
    users = models.ManyToManyField(User, related_name='chat_groups')
    name = models.CharField(max_length=255)
    created_by = models.ForeignKey(
        User, on_delete=models.SET_NULL,
        related_name='created_chat_groups',
        null=True, blank=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    history = HistoricalRecords()
    
    def get_identifier(self):
        identifier = self.identifier
        if not identifier:
            identifier = get_random_hash(str(self.users.all().values_list('id', flat=True)), 64)
            # hash collision check
            while ChatGroup.objects.filter(identifier=identifier, org=self.org).exists():
                identifier = get_random_hash(str(self.users.all().values_list('id', flat=True)), 64)
            self.identifier = identifier
            self.save()
        return identifier
    
    def get_last_message(self):
        first = ChatMessageGroup.objects.filter(chat=self).order_by('-created_at').first()
        if first:
            return first.created_at 
        return timezone.now()

    def __str__(self):
        return self.name


class ChatMessageDirect(ChatMessageImageUrlMixin, OrgModel):
    chat = models.ForeignKey(ChatDirect, on_delete=models.CASCADE)
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    message = models.TextField()
    image = models.ImageField(
        upload_to=chat_message_image_upload_to, blank=True, null=True
    )
    image_identifier = models.UUIDField(
        null=True, blank=True, editable=False, db_index=True
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    read = models.BooleanField(default=False)
    is_edited = models.BooleanField(default=False, db_default=False)
    answer_to_ampel = models.ForeignKey(Ampel2, on_delete=models.SET_NULL, null=True, blank=True)
    
    history = HistoricalRecords()

    def save(self, *args, **kwargs):
        _sync_chat_message_image_identifier(self)
        self.message = _normalize_chat_message_text(self.message)
        super().save(*args, **kwargs)

    def mark_as_read(self):
        self.read = True
        self.save()

    def __str__(self):
        return self.message
    
    
class ChatMessageGroup(ChatMessageImageUrlMixin, OrgModel):
    chat = models.ForeignKey(ChatGroup, on_delete=models.CASCADE)
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    message = models.TextField()
    image = models.ImageField(
        upload_to=chat_message_image_upload_to, blank=True, null=True
    )
    image_identifier = models.UUIDField(
        null=True, blank=True, editable=False, db_index=True
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    is_edited = models.BooleanField(default=False, db_default=False)
    read_by = models.ManyToManyField(User, related_name='chat_message_group_read_by')
    
    history = HistoricalRecords()

    def save(self, *args, **kwargs):
        _sync_chat_message_image_identifier(self)
        self.message = _normalize_chat_message_text(self.message)
        super().save(*args, **kwargs)

    def mark_as_read_by(self, user):
        self.read_by.add(user)
        self.save()
        
    def __str__(self):
        return self.message