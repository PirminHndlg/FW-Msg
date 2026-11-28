import base64
import html as html_lib
import imaplib
import re
import email
import time
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formatdate
from django.utils import timezone
from django.core.mail import get_connection, send_mail, EmailMultiAlternatives
from django.template.loader import render_to_string
import logging
from django.conf import settings
from django.urls import reverse

logger = logging.getLogger(__name__)

from .push_notification import send_push_notification_to_user
from .notifications import EMAIL, NotificationType, get_type_unsubscribe_url, notify_user, wants_notification


_DROP_BLOCKS_RE = re.compile(r'<(head|style|script|title)\b[^>]*>.*?</\1\s*>', re.IGNORECASE | re.DOTALL)
_COMMENT_RE = re.compile(r'<!--.*?-->', re.DOTALL)
_LINK_RE = re.compile(r'<a\b[^>]*?href\s*=\s*["\']([^"\']+)["\'][^>]*>(.*?)</a\s*>', re.IGNORECASE | re.DOTALL)
_LINE_BREAK_RE = re.compile(r'<br\s*/?>', re.IGNORECASE)
_BLOCK_END_RE = re.compile(r'</?(p|div|tr|table|h[1-6]|ul|ol|blockquote|section|header|footer)\b[^>]*>', re.IGNORECASE)
_LIST_ITEM_RE = re.compile(r'<li\b[^>]*>', re.IGNORECASE)
_TAG_RE = re.compile(r'<[^>]+>')
_LOOKS_LIKE_HTML_RE = re.compile(r'<[a-zA-Z/!][^>]*>')


def html_to_text(html_content):
    """
    Turn an HTML email body into a readable plain-text alternative.

    Spam filters penalise mails whose text/plain part contains raw HTML, CSS,
    or is empty, so every HTML mail gets a proper text version derived here.
    """
    if not html_content:
        return ''
    text = _COMMENT_RE.sub('', str(html_content))
    text = _DROP_BLOCKS_RE.sub('', text)

    def _link(match):
        href = match.group(1).strip()
        label = html_lib.unescape(_TAG_RE.sub('', match.group(2))).strip()
        if href.lower().startswith('mailto:') or not label or label == href:
            return label or href
        return f'{label} ({href})'

    text = _LINK_RE.sub(_link, text)
    text = _LINE_BREAK_RE.sub('\n', text)
    text = _LIST_ITEM_RE.sub('\n- ', text)
    text = _BLOCK_END_RE.sub('\n', text)
    text = _TAG_RE.sub('', text)
    text = html_lib.unescape(text).replace('\xa0', ' ')

    lines = [re.sub(r'[ \t]+', ' ', line).strip() for line in text.splitlines()]
    text = '\n'.join(lines)
    return re.sub(r'\n{3,}', '\n\n', text).strip()


def plain_text_body(message, html_message):
    """Use ``message`` as text part unless it is empty or actually HTML."""
    if html_message and (not message or _LOOKS_LIKE_HTML_RE.search(message)):
        return html_to_text(html_message)
    return message


def unsubscribe_headers(unsubscribe_url):
    """RFC 2369 / RFC 8058 headers required by Gmail and Yahoo for bulk mail."""
    if not unsubscribe_url:
        return {}
    return {
        'List-Unsubscribe': f'<{unsubscribe_url}>',
        'List-Unsubscribe-Post': 'List-Unsubscribe=One-Click',
    }


def save_email_to_sent_folder(subject, message, from_email, recipient_list, html_message=None, reply_to=None):
    """
    Save a copy of the sent email to the IMAP Sent folder.
    """
    try:
        # Get IMAP settings from Django settings
        imap_host = settings.IMAP_HOST
        imap_port = settings.IMAP_PORT
        imap_use_ssl = settings.IMAP_USE_SSL
        email_user = settings.EMAIL_HOST_USER
        email_password = settings.EMAIL_HOST_PASSWORD

        # Create email message
        msg = MIMEMultipart('alternative')
        msg['Subject'] = subject
        msg['From'] = from_email
        msg['To'] = ', '.join(recipient_list)
        if reply_to:
            msg['Reply-To'] = ', '.join(reply_to)
        msg['Date'] = formatdate(localtime=True)

        if message:
            text_part = MIMEText(message, 'plain', 'utf-8')
            msg.attach(text_part)

        if html_message:
            html_part = MIMEText(html_message, 'html', 'utf-8')
            msg.attach(html_part)

        # Connect to IMAP server
        if imap_use_ssl:
            imap = imaplib.IMAP4_SSL(str(imap_host), imap_port)
        else:
            imap = imaplib.IMAP4(str(imap_host), imap_port)

        # Login
        imap.login(str(email_user), str(email_password))

        # Append message to Sent folder
        sent_folder = 'Volunteer.Solutions'
        imap.append(sent_folder, '\\Seen', imaplib.Time2Internaldate(time.time()), msg.as_string().encode('utf-8'))

        # Logout
        imap.logout()

        print(f"Email archived to {sent_folder}")
        return True

    except Exception as e:
        print(f"Failed to archive email to IMAP Sent folder: {e}")
        logger.error(f"Failed to archive email to IMAP Sent folder: {e}")
        return False

def send_mail(
    subject,
    message,
    from_email,
    recipient_list,
    reply_to_list=None,
    fail_silently=False,
    auth_user=None,
    auth_password=None,
    connection=None,
    html_message=None,
    unsubscribe_url=None,
):
    """
    Easy wrapper for sending a single message to a recipient list. All members
    of the recipient list will see the other recipients in the 'To' field.

    If from_email is None, use the DEFAULT_FROM_EMAIL setting.
    If auth_user is None, use the EMAIL_HOST_USER setting.
    If auth_password is None, use the EMAIL_HOST_PASSWORD setting.

    Note: The API for this method is frozen. New code wanting to extend the
    functionality should use the EmailMessage class directly.
    """
    connection = connection or get_connection(
        username=auth_user,
        password=auth_password,
        fail_silently=fail_silently,
    )
    mail = EmailMultiAlternatives(
        subject, plain_text_body(message, html_message), from_email, recipient_list,
        connection=connection, reply_to=reply_to_list,
        headers=unsubscribe_headers(unsubscribe_url),
    )
    if html_message:
        mail.attach_alternative(html_message, "text/html")

    return mail.send()


def send_email_with_archive(subject, message, from_email, recipient_list, html_message=None, reply_to_list=None, save_to_sent=True, unsubscribe_url=None):
    """
    Enhanced email sending function that saves emails to IMAP Sent folder for archiving.
    This ensures sent emails appear in the mail server and external email programs.
    """
    message = plain_text_body(message, html_message)
    try:
        # Send the email normally first
        result = send_mail(
            subject=subject,
            message=message,
            from_email=from_email,
            recipient_list=recipient_list,
            html_message=html_message,
            reply_to_list=reply_to_list,
            unsubscribe_url=unsubscribe_url,
        )

        # If email was sent successfully and archiving is enabled, save to Sent folder
        if result and save_to_sent:
            save_email_to_sent_folder(
                subject=subject,
                message=message,
                from_email=from_email,
                recipient_list=recipient_list,
                html_message=html_message,
                reply_to=reply_to_list
                )

        return result

    except Exception as e:
        print(f"Email sending failed: {e}")
        return False

def format_aufgaben_email(aufgabe_name, aufgabe_deadline, image_url, org_color, org_name, user_name, action_url, aufgabe_beschreibung='', unsubscribe_url=None):
    context = {
        'aufgabe_name': aufgabe_name,
        'aufgabe_beschreibung': aufgabe_beschreibung,
        'aufgabe_deadline': aufgabe_deadline.strftime('%d.%m.%Y') if aufgabe_deadline else '',
        'image_url': image_url,
        'org_color': org_color,
        'org_name': org_name,
        'user_name': user_name,
        'action_url': action_url,
        'unsubscribe_url': unsubscribe_url
    }
    return render_to_string('mail/task_reminder.html', context)

def format_birthday_reminder_email(birthday_user_name, user_email, birthday, org_name, image_url, org_color, is_tomorrow=True):
    context = {
        'user_name': org_name,
        'birthday_user_name': birthday_user_name,
        'user_email': user_email,
        'birthday': birthday,
        'birthday_formatted': birthday.strftime('%d.%m.%Y') if birthday else '',
        'org_name': org_name,
        'image_url': image_url,
        'org_color': org_color,
        'is_tomorrow': is_tomorrow
    }
    return render_to_string('mail/birthday_reminder.html', context)

def format_new_aufgaben_email(aufgaben, image_url, org_color, org_name, user_name, action_url, unsubscribe_url=None):
    aufgaben_name = ', '.join([aufgabe.aufgabe.name for aufgabe in aufgaben])
    context = {
        'aufgaben_name': aufgaben_name,
        'image_url': image_url,
        'org_name': org_name,
        'org_color': org_color,
        'user_name': user_name,
        'action_url': action_url,
        'unsubscribe_url': unsubscribe_url
    }
    return render_to_string('mail/new_tasks.html', context)

def format_aufgabe_erledigt_email(aufgabe_name, aufgabe_deadline, org_color, org_name, user_name, action_url, requires_confirmation=False, has_file_upload=False, aufgabe_beschreibung='', unsubscribe_url=None):
    # Convert boolean values to Yes/No text in German
    requires_confirmation_text = "Ja" if requires_confirmation else "Nein"
    has_file_upload_text = "Ja" if has_file_upload else "Nein"

    context = {
        'aufgabe_name': aufgabe_name,
        'aufgabe_beschreibung': aufgabe_beschreibung,
        'aufgabe_deadline': aufgabe_deadline.strftime('%d.%m.%Y') if aufgabe_deadline else '',
        'org_name': org_name,
        'org_color': org_color,
        'user_name': user_name,
        'requires_confirmation': requires_confirmation_text,
        'has_file_upload': has_file_upload_text,
        'unsubscribe_url': unsubscribe_url,
        'action_button': has_file_upload,
        'action_url': action_url
    }
    return render_to_string('mail/task_completed.html', context)

def format_register_email_fw(einmalpasswort, action_url, image_url, org_color, org_name, user_name, username):
    context = {
        'einmalpasswort': einmalpasswort,
        'action_url': action_url,
        'image_url': image_url,
        'org_color': org_color,
        'org_name': org_name,
        'user_name': user_name,
        'username': username
    }
    return render_to_string('mail/register_volunteer.html', context)

def format_mail_calendar_reminder_email(title, start, end, location, description, action_url, unsubscribe_url, user_name, org_name, image_url, org_color):
    event_name = title
    event_start = start.astimezone(timezone.get_current_timezone()).strftime('%d.%m.%Y %H:%M') if start else ''
    event_end = end.astimezone(timezone.get_current_timezone()).strftime('%d.%m.%Y %H:%M') if end else ''
    event_location = location if location else ''
    event_description = description if description else ''

    context = {
        'event_name': event_name,
        'event_start': event_start,
        'event_end': event_end,
        'event_location': event_location,
        'event_description': event_description,
        'action_url': action_url,
        'unsubscribe_url': unsubscribe_url,
        'image_url': image_url,
        'org_name': org_name,
        'org_color': org_color,
        'user_name': user_name
    }
    return render_to_string('mail/calendar_reminder.html', context)

def format_new_post_email(post_title, post_text, author_name, post_date, has_image, has_survey, action_url, unsubscribe_url, user_name, org_name, image_url, org_color, attachment_type=None):
    """Format email for new post notifications"""
    # Format the post date
    formatted_date = post_date.astimezone(timezone.get_current_timezone()).strftime('%d.%m.%Y %H:%M') if post_date else ''

    # Truncate post text if it's too long for email
    max_length = 300
    truncated_text = post_text if len(post_text) <= max_length else post_text[:max_length] + '...'

    context = {
        'post_title': post_title,
        'post_text': truncated_text,
        'author_name': author_name,
        'post_date': formatted_date,
        'has_survey': has_survey,
        'has_image': has_image,
        'attachment_type': attachment_type,
        'action_url': action_url,
        'unsubscribe_url': unsubscribe_url,
        'user_name': user_name,
        'org_name': org_name,
        'image_url': image_url,
        'org_color': org_color
    }
    return render_to_string('mail/new_post.html', context)

def format_post_response_email(post_title, response_text, has_image, author_name, action_url, unsubscribe_url, user_name, org_name, image_url, org_color):
    context = {
        'post_title': post_title,
        'response_text': response_text,
        'has_image': has_image,
        'author_name': author_name,
        'action_url': action_url,
        'unsubscribe_url': unsubscribe_url,
        'user_name': user_name,
        'org_name': org_name,
        'image_url': image_url,
        'org_color': org_color
    }
    return render_to_string('mail/new_post_response.html', context)

def format_register_email_org(einmalpasswort, action_url, org_name, user_name, username, image_url, org_color):
    context = {
        'image_url': image_url,
        'org_color': org_color,
        'einmalpasswort': einmalpasswort,
        'action_url': action_url,
        'org_name': org_name,
        'user_name': user_name,
        'username': username
    }
    return render_to_string('mail/register_organization.html', context)

def format_ampel_email(user_name, ampel_user_name, ampel_user_email, status, comment, ampel_date, action_url, unsubscribe_url, org_name, image_url, org_color):
    """Format email for ampel status notifications to organization"""
    # Format the ampel date
    formatted_date = ampel_date.astimezone(timezone.get_current_timezone()).strftime('%d.%m.%Y %H:%M') if ampel_date else ''

    context = {
        'user_name': user_name,
        'ampel_user_name': ampel_user_name,
        'ampel_user_email': ampel_user_email,
        'status': status,
        'comment': comment,
        'ampel_date': formatted_date,
        'action_url': action_url,
        'unsubscribe_url': unsubscribe_url,
        'org_name': org_name,
        'image_url': image_url,
        'org_color': org_color
    }
    return render_to_string('mail/ampel_notification.html', context)


def format_ampel_reminder_email(user_name, message_text, action_url, unsubscribe_url, org_name, image_url, org_color, language='de'):
    """Format email reminder for volunteers to submit an ampel status (single language)."""
    context = {
        'user_name': user_name,
        'message_text': message_text,
        'action_url': action_url,
        'unsubscribe_url': unsubscribe_url,
        'org_name': org_name,
        'image_url': image_url,
        'org_color': org_color,
        'language': language or 'de',
    }
    return render_to_string('mail/ampel_reminder.html', context)


def send_ampel_reminder(user, config):
    """Send ampel reminder email/push to a volunteer and stamp last_ampel_reminder."""
    org = config.org
    customuser = user.customuser
    action_url = f'{settings.DOMAIN_HOST}{reverse("ampel")}'
    unsubscribe_url = get_type_unsubscribe_url(user, NotificationType.AMPEL_REMINDER)
    user_name = f'{user.first_name} {user.last_name}'.strip() or user.username
    language = getattr(config, 'language', 'de') or 'de'
    subject = 'Reminder: Status check-in' if language == 'en' else 'Erinnerung: Ampelmeldung'
    push_content = config.message_text

    email_content = format_ampel_reminder_email(
        user_name=user_name,
        message_text=config.message_text,
        action_url=action_url,
        unsubscribe_url=unsubscribe_url,
        org_name=org.name,
        image_url=get_logo_url(org),
        org_color=get_org_color(org),
        language=language,
    )

    notify_user(
        user, NotificationType.AMPEL_REMINDER, subject,
        email_html=email_content, push_body=push_content, url=action_url,
        reply_to=[org.email] if org.email else None,
    )

    customuser.last_ampel_reminder = timezone.now().date()
    customuser.save(update_fields=['last_ampel_reminder'])
    return True


def user_needs_ampel_reminder(user, config, today=None):
    """
    Return True if the user should receive an ampel reminder for this config.
    Due when: days since last Ampel2 >= interval AND (never reminded OR days since
    last_ampel_reminder >= interval). Never submitted counts as overdue.
    Interval 0 disables reminders. Outside optional start/end dates: no reminder.
    """
    if not config or not config.enabled or config.reminder_interval_days <= 0:
        return False

    today = today or timezone.now().date()
    if not config.is_within_reminder_period(today):
        return False

    interval = config.reminder_interval_days

    from Global.models import Ampel2
    last_ampel = Ampel2.objects.filter(user=user).order_by('-date').first()
    if last_ampel:
        last_ampel_date = last_ampel.date
        if timezone.is_aware(last_ampel_date):
            last_ampel_date = timezone.localtime(last_ampel_date).date()
        else:
            last_ampel_date = last_ampel_date.date() if hasattr(last_ampel_date, 'date') else last_ampel_date
        if (today - last_ampel_date).days < interval:
            return False

    last_reminder = getattr(user.customuser, 'last_ampel_reminder', None)
    if last_reminder is not None and (today - last_reminder).days < interval:
        return False

    return True


def format_image_uploaded_email(bild_titel, bild_beschreibung, uploader_name, image_count, action_url, unsubscribe_url, user_name, org_name, image_url, org_color):
    """Format email for newly uploaded image notification to organization"""
    context = {
        'bild_titel': bild_titel,
        'bild_beschreibung': bild_beschreibung,
        'uploader_name': uploader_name,
        'image_count': image_count,
        'action_url': action_url,
        'unsubscribe_url': unsubscribe_url,
        'user_name': user_name,
        'org_name': org_name,
        'image_url': image_url,
        'org_color': org_color
    }
    return render_to_string('mail/image_uploaded.html', context)

def format_change_request_new_email(change_type, object_name, requester_name, reason, action_url, user_name, org_name, image_url, org_color):
    """Format email for new change request notification to organization members"""
    context = {
        'change_type': change_type,
        'object_name': object_name,
        'requester_name': requester_name,
        'reason': reason,
        'action_url': action_url,
        'user_name': user_name,
        'org_name': org_name,
        'image_url': image_url,
        'org_color': org_color
    }
    return render_to_string('mail/change_request_new.html', context)

def format_change_request_decision_email(status, status_display, change_type, object_name, reviewer_name, review_comment, action_url, unsubscribe_url, user_name, org_name, image_url, org_color):
    """Format email for change request decision notification to requester"""
    context = {
        'status': status,
        'status_display': status_display,
        'change_type': change_type,
        'object_name': object_name,
        'reviewer_name': reviewer_name,
        'review_comment': review_comment,
        'action_url': action_url,
        'unsubscribe_url': unsubscribe_url,
        'user_name': user_name,
        'org_name': org_name,
        'image_url': image_url,
        'org_color': org_color
    }
    return render_to_string('mail/change_request_decision.html', context)


def format_own_signin_new_email(applicant_name, applicant_email, person_cluster_name, land_name, action_url, user_name, org_name, image_url, org_color):
    context = {
        'applicant_name': applicant_name,
        'applicant_email': applicant_email,
        'person_cluster_name': person_cluster_name,
        'land_name': land_name,
        'action_url': action_url,
        'user_name': user_name,
        'org_name': org_name,
        'image_url': image_url,
        'org_color': org_color,
    }
    return render_to_string('mail/own_signin_new.html', context)


def format_own_signin_accepted_email(applicant_name, action_url, org_name, image_url, org_color):
    context = {
        'user_name': applicant_name,
        'action_url': action_url,
        'org_name': org_name,
        'image_url': image_url,
        'org_color': org_color,
    }
    return render_to_string('mail/own_signin_accepted.html', context)


def format_own_signin_denied_email(applicant_name, org_name, image_url, org_color):
    context = {
        'user_name': applicant_name,
        'org_name': org_name,
        'image_url': image_url,
        'org_color': org_color,
    }
    return render_to_string('mail/own_signin_denied.html', context)


def user_display_name(user):
    return f"{user.first_name} {user.last_name}".strip() or user.username


def format_chat_new_message_email(
    *,
    sender_name,
    message_text,
    has_image,
    group_name,
    attachment_type=None,
    action_url,
    unsubscribe_url,
    user_name,
    org_name,
    image_url,
    org_color,
):
    context = {
        'sender_name': sender_name,
        'message_text': (message_text or '').strip(),
        'has_image': has_image,
        'attachment_type': attachment_type,
        'group_name': group_name,
        'action_url': action_url,
        'unsubscribe_url': unsubscribe_url,
        'user_name': user_name,
        'org_name': org_name,
        'image_url': image_url,
        'org_color': org_color,
    }
    return render_to_string('mail/chat_new_message.html', context)


def get_logo_base64(org):
    with open(org.logo.path, "rb") as org_logo:
        base64_image = base64.b64encode(org_logo.read()).decode('utf-8')
    return base64_image

def get_logo_url(org):
    return f'{settings.DOMAIN_HOST}{reverse("serve_image", args=[org.id])}'

def get_org_color(org):
    return org.farbe

def send_aufgaben_email(aufgabe, org):
    # Get the organization logo URL
    action_url = f'{settings.DOMAIN_HOST}{reverse("aufgaben_detail", args=[aufgabe.aufgabe.id])}'
    unsubscribe_url = get_type_unsubscribe_url(aufgabe.user, NotificationType.TASK_REMINDER)
    org_color = get_org_color(org)
    aufg_name = aufgabe.aufgabe.name
    aufg_deadline = aufgabe.faellig
    aufg_beschreibung = aufgabe.aufgabe.beschreibung if aufgabe.aufgabe.beschreibung else ''
    user_name = f"{aufgabe.user.first_name} {aufgabe.user.last_name}"

    email_content = format_aufgaben_email(
        aufgabe_name=aufg_name,
        aufgabe_deadline=aufg_deadline,
        image_url=get_logo_url(org),
        org_color=org_color,
        org_name=org.name,
        user_name=user_name,
        action_url=action_url,
        aufgabe_beschreibung=aufg_beschreibung,
        unsubscribe_url=unsubscribe_url
    )

    subject = f'Erinnerung: {aufgabe.aufgabe.name}'

    faellig_text = ''
    if aufgabe.faellig:
        # Compare dates using Django's configured timezone.
        if aufgabe.faellig == timezone.localdate():
            faellig_text = 'heute '
            subject = f'Heute fällig: {aufgabe.aufgabe.name}'
        else:
            faellig_text = f'am {aufgabe.faellig.strftime("%d.%m.%Y")} '

    push_content = f'Die Aufgabe "{aufgabe.aufgabe.name}" ist {faellig_text}fällig.'

    notify_user(
        aufgabe.user, NotificationType.TASK_REMINDER, subject,
        email_html=email_content, push_body=push_content, url=action_url,
        reply_to=[org.email] if org.email else None,
    )

    aufgabe.last_reminder = timezone.now()
    aufgabe.currently_sending = False
    aufgabe.save()

    return True

def send_new_aufgaben_email(aufgaben, org):
    action_url = f'{settings.DOMAIN_HOST}{reverse("aufgaben")}'

    org_color = get_org_color(org)

    email_content = format_new_aufgaben_email(
        aufgaben=aufgaben,
        image_url=get_logo_url(org),
        org_color=org_color,
        org_name=org.name,
        user_name=f"{aufgaben[0].user.first_name} {aufgaben[0].user.last_name}",
        action_url=action_url,
        unsubscribe_url=get_type_unsubscribe_url(aufgaben[0].user, NotificationType.TASK_NEW)
    )

    subject = f'Neue Aufgaben: {aufgaben[0].aufgabe.name}... und mehr'
    push_content = f'Neue Aufgaben: {aufgaben[0].aufgabe.name}... und mehr'
    user = aufgaben[0].user

    wanted_email = wants_notification(user, NotificationType.TASK_NEW, EMAIL)
    sent = notify_user(
        user, NotificationType.TASK_NEW, subject,
        email_html=email_content, push_body=push_content, url=action_url,
        reply_to=[org.email] if org.email else None,
    )

    # Mark as handled unless an email was wanted but failed to send, so it is
    # retried tomorrow. Users who opted out still enter the reminder cycle.
    handled = sent['email'] or not wanted_email
    for aufgabe in aufgaben:
        if handled:
            aufgabe.last_reminder = timezone.now()
        aufgabe.currently_sending = False
        aufgabe.save()

    return handled

def send_new_post_email(post_id):
    from Global.models import Post2

    try:
        post = Post2.objects.get(id=post_id)
    except Post2.DoesNotExist:
        logger.error(f"Post with id {post_id} not found")
        return False

    org = post.org

    # Generate action URL for the post
    action_url = f'{settings.DOMAIN_HOST}{reverse("post_detail", args=[post.pk])}'

    # Get organization logo
    image_url = get_logo_url(org)
    org_color = get_org_color(org)

    # Get author information
    author_name = f"{post.user.first_name} {post.user.last_name}" if post.user.first_name and post.user.last_name else post.user.username

    # Email subject
    subject = f'Neuer Post: {post.title}'

    # Attachments and survey are listed in the push text, e.g. "(📷 Bild, 📄 PDF)"
    attachment_type = post.get_attachment_type()
    push_extras = []
    if post.image:
        push_extras.append('📷 Bild')
    if attachment_type == 'pdf':
        push_extras.append('📄 PDF')
    elif attachment_type == 'word':
        push_extras.append('📝 Word-Dokument')
    elif attachment_type == 'excel':
        push_extras.append('📈 Excel-Tabelle')
    if post.has_survey:
        push_extras.append('📊 Umfrage')

    # Track successful sends
    successful_sends = 0

    for person_cluster in post.person_cluster.all():
        for user in person_cluster.get_users():
            # Skip if user already received this post
            if user in post.already_sent_to.all():
                continue

            # Get user's unsubscribe URL
            unsubscribe_url = get_type_unsubscribe_url(user, NotificationType.POST) if hasattr(user, 'customuser') else None

            # Add user to already_sent_to list
            post.already_sent_to.add(user)

            # Format user name
            user_name = f"{user.first_name} {user.last_name}" if user.first_name and user.last_name else user.username

            # Generate email content
            email_content = format_new_post_email(
                post_title=post.title,
                post_text=post.text,
                author_name=author_name,
                post_date=post.date,
                has_image=bool(post.image),
                has_survey=post.has_survey,
                action_url=action_url,
                unsubscribe_url=unsubscribe_url,
                user_name=user_name,
                org_name=org.name,
                image_url=image_url,
                org_color=org_color,
                attachment_type=attachment_type,
            )

            push_content = f'Neuer Post von {author_name}: {post.title}'
            if push_extras:
                push_content += f' ({", ".join(push_extras)})'

            sent = notify_user(
                user, NotificationType.POST, subject,
                email_html=email_content, push_body=push_content, url=action_url,
            )
            if sent['email']:
                successful_sends += 1

    post.save()
    return successful_sends


def send_post_response_email(response_id):
    from Global.models import PostResponse

    try:
        response = PostResponse.objects.get(id=response_id)
    except PostResponse.DoesNotExist:
        logger.error(f"PostResponse with id {response_id} not found")
        return False

    org = response.org

    action_url = f'{settings.DOMAIN_HOST}{reverse("post_detail", args=[response.original_post.id])}'
    image_url = get_logo_url(org)
    org_color = get_org_color(org)
    author_name = f"{response.user.first_name} {response.user.last_name}" if response.user.first_name and response.user.last_name else response.user.username
    has_image = True if response.image else False
    subject = f'Neue Antwort auf den Post: {response.original_post.title}'

    for person_cluster in response.original_post.person_cluster.all():
        for user in person_cluster.get_users():
            unsubscribe_url = get_type_unsubscribe_url(user, NotificationType.POST) if hasattr(user, 'customuser') else None
            user_name = f"{user.first_name} {user.last_name}" if user.first_name and user.last_name else user.username

            email_content = format_post_response_email(
                post_title=response.original_post.title,
                response_text=response.text,
                has_image=has_image,
                author_name=author_name,
                action_url=action_url,
                unsubscribe_url=unsubscribe_url,
                user_name=user_name,
                org_name=org.name,
                image_url=image_url,
                org_color=org_color
            )

            push_content = f'Neue Antwort auf den Post: {response.original_post.title}'
            if response.original_post.has_survey:
                push_content += ' (enthält Umfrage)'

            notify_user(
                user, NotificationType.POST, subject,
                email_html=email_content, push_body=push_content, url=action_url,
            )

    return True
