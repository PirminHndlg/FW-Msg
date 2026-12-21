"""
Tests for the chat app.

Coverage:
  - Models: __str__, get_identifier, get_last_message, mark_as_read / mark_as_read_by
  - Forms:  user queryset filtered by org
  - Views:  auth guard, chat_list, chat_direct, chat_group,
            create_chat_direct (incl. duplicate detection), create_chat_group,
            send_message_direct, send_message_group,
            ajax_chat_poll, ajax_chat_list_updates, ajax_chat_updates
  - WebSocket: ChatBadgeConsumer (unread badge push), ChatConsumer (direct read receipts)
"""

import asyncio
import io
import json
import shutil
import tempfile
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch, MagicMock

from channels.layers import get_channel_layer
from channels.testing import WebsocketCommunicator
from django.conf import settings
from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from FWMsg.asgi import application
from PIL import Image

from Global.models import CustomUser, PersonCluster
from ORG.models import Organisation

from .forms import ChatDirectForm, ChatGroupForm
from .models import (
    CHAT_MESSAGE_EDIT_WINDOW,
    ChatDirect,
    ChatGroup,
    ChatMessageDirect,
    ChatMessageGroup,
)
from .views import _chat_message_payload

# The websocket stack checks the Origin against ALLOWED_HOSTS ("localhost" in
# the development and CI secrets, see .example-secrets.json).
WS_ORIGIN_HEADER = (b"origin", b"http://localhost")
# The default 1s connect/receive timeout is too tight on slow CI runners, where the
# consumer's DB round-trips (save, mark read, broadcasts) can exceed it.
WS_TIMEOUT = 10


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def make_org(name="Test Org"):
    return Organisation.objects.create(name=name, email=f"{name}@test.de")


def make_cluster(org, view="O"):
    return PersonCluster.objects.create(name="Cluster", org=org, view=view)


def make_user(org, username, cluster=None, password="pass1234"):
    user = User.objects.create_user(username=username, password=password)
    CustomUser.objects.create(user=user, org=org, person_cluster=cluster)
    return user


def make_direct_chat(org, *users):
    chat = ChatDirect.objects.create(org=org)
    for u in users:
        chat.users.add(u)
    return chat


def make_group_chat(org, name, *users):
    group = ChatGroup.objects.create(org=org, name=name)
    for u in users:
        group.users.add(u)
    return group


# Patch target for all Celery task calls dispatched inside views
_TASK_PATCH_TARGETS = [
    "chat.views.notify_users_about_new_direct_chat_message",
    "chat.views.notify_users_about_new_group_chat_message",
]


def patch_tasks(func):
    """Decorator that silences all Celery task dispatches."""
    for target in reversed(_TASK_PATCH_TARGETS):
        func = patch(target)(func)
    return func


# ---------------------------------------------------------------------------
# Base test case
# ---------------------------------------------------------------------------

class ChatBaseTest(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._register_email_patcher = patch("ORG.tasks.send_register_email_task.s")
        cls._mock_register_email = cls._register_email_patcher.start()
        cls._mock_register_email.return_value.apply_async = MagicMock()

    @classmethod
    def tearDownClass(cls):
        cls._register_email_patcher.stop()
        super().tearDownClass()

    def setUp(self):
        self.org = make_org()
        self.cluster = make_cluster(self.org)
        self.alice = make_user(self.org, "alice", self.cluster)
        self.bob   = make_user(self.org, "bob",   self.cluster)
        self.carol = make_user(self.org, "carol", self.cluster)

        # Second org – used to verify cross-org isolation
        self.other_org = make_org("Other Org")
        self.other_cluster = make_cluster(self.other_org)
        self.dave = make_user(self.other_org, "dave", self.other_cluster)

        self.client = Client()

    def login(self, user, password="pass1234"):
        self.client.force_login(user)


# ===========================================================================
# Model tests
# ===========================================================================

class ChatDirectModelTest(ChatBaseTest):

    def test_str_returns_usernames(self):
        chat = make_direct_chat(self.org, self.alice, self.bob)
        names = str(chat)
        self.assertIn("alice", names)
        self.assertIn("bob", names)

    def test_get_identifier_generated_and_cached(self):
        chat = make_direct_chat(self.org, self.alice, self.bob)
        ident1 = chat.get_identifier()
        ident2 = chat.get_identifier()
        self.assertIsNotNone(ident1)
        self.assertEqual(ident1, ident2)

    def test_get_last_message_no_messages_returns_now(self):
        chat = make_direct_chat(self.org, self.alice, self.bob)
        before = timezone.now()
        result = chat.get_last_message()
        after = timezone.now()
        self.assertGreaterEqual(result, before)
        self.assertLessEqual(result, after)

    def test_get_last_message_with_messages(self):
        chat = make_direct_chat(self.org, self.alice, self.bob)
        msg = ChatMessageDirect.objects.create(
            chat=chat, user=self.alice, org=self.org, message="Hi"
        )
        self.assertEqual(chat.get_last_message(), msg.created_at)


class ChatGroupModelTest(ChatBaseTest):

    def test_str_returns_name(self):
        group = make_group_chat(self.org, "Test Group", self.alice, self.bob)
        self.assertEqual(str(group), "Test Group")

    def test_get_identifier_generated_and_cached(self):
        group = make_group_chat(self.org, "G", self.alice)
        ident = group.get_identifier()
        self.assertIsNotNone(ident)
        self.assertEqual(ident, group.get_identifier())

    def test_get_last_message_no_messages_returns_now(self):
        group = make_group_chat(self.org, "G", self.alice)
        before = timezone.now()
        result = group.get_last_message()
        after = timezone.now()
        self.assertGreaterEqual(result, before)
        self.assertLessEqual(result, after)


class ChatMessageDirectModelTest(ChatBaseTest):

    def test_mark_as_read(self):
        chat = make_direct_chat(self.org, self.alice, self.bob)
        msg = ChatMessageDirect.objects.create(
            chat=chat, user=self.alice, org=self.org, message="hello"
        )
        self.assertFalse(msg.read)
        msg.mark_as_read()
        msg.refresh_from_db()
        self.assertTrue(msg.read)

    def test_str_returns_message_text(self):
        chat = make_direct_chat(self.org, self.alice, self.bob)
        msg = ChatMessageDirect.objects.create(
            chat=chat, user=self.alice, org=self.org, message="test message"
        )
        self.assertEqual(str(msg), "test message")

    def test_is_edited_defaults_false(self):
        chat = make_direct_chat(self.org, self.alice, self.bob)
        msg = ChatMessageDirect.objects.create(
            chat=chat, user=self.alice, org=self.org, message="new"
        )
        self.assertFalse(msg.is_edited)

    def test_can_be_edited_within_window(self):
        chat = make_direct_chat(self.org, self.alice, self.bob)
        msg = ChatMessageDirect.objects.create(
            chat=chat, user=self.alice, org=self.org, message="fresh"
        )
        self.assertTrue(msg.can_be_edited())

    def test_can_be_edited_outside_window(self):
        chat = make_direct_chat(self.org, self.alice, self.bob)
        msg = ChatMessageDirect.objects.create(
            chat=chat, user=self.alice, org=self.org, message="old"
        )
        ChatMessageDirect.objects.filter(pk=msg.pk).update(
            created_at=timezone.now() - CHAT_MESSAGE_EDIT_WINDOW - timedelta(minutes=1)
        )
        msg.refresh_from_db()
        self.assertFalse(msg.can_be_edited())

    def test_save_normalizes_windows_line_endings(self):
        chat = make_direct_chat(self.org, self.alice, self.bob)
        msg = ChatMessageDirect.objects.create(
            chat=chat, user=self.alice, org=self.org, message="line1\r\nline2"
        )
        self.assertEqual(msg.message, "line1\nline2")


class ChatMessageGroupModelTest(ChatBaseTest):

    def test_mark_as_read_by(self):
        group = make_group_chat(self.org, "G", self.alice, self.bob)
        msg = ChatMessageGroup.objects.create(
            chat=group, user=self.alice, org=self.org, message="hey"
        )
        self.assertFalse(msg.read_by.filter(pk=self.bob.pk).exists())
        msg.mark_as_read_by(self.bob)
        self.assertTrue(msg.read_by.filter(pk=self.bob.pk).exists())

    def test_str_returns_message_text(self):
        group = make_group_chat(self.org, "G", self.alice)
        msg = ChatMessageGroup.objects.create(
            chat=group, user=self.alice, org=self.org, message="greetings"
        )
        self.assertEqual(str(msg), "greetings")

    def test_is_edited_defaults_false(self):
        group = make_group_chat(self.org, "G", self.alice)
        msg = ChatMessageGroup.objects.create(
            chat=group, user=self.alice, org=self.org, message="new"
        )
        self.assertFalse(msg.is_edited)


# ===========================================================================
# Form tests
# ===========================================================================

class ChatDirectFormTest(ChatBaseTest):

    def test_users_queryset_filtered_to_org(self):
        form = ChatDirectForm(org=self.org, current_user=self.alice)
        qs = form.fields["users"].queryset
        self.assertIn(self.bob, qs)
        self.assertNotIn(self.dave, qs)   # different org

    def test_current_user_excluded(self):
        form = ChatDirectForm(org=self.org, current_user=self.alice)
        self.assertNotIn(self.alice, form.fields["users"].queryset)


class ChatGroupFormTest(ChatBaseTest):

    def test_users_queryset_filtered_to_org(self):
        form = ChatGroupForm(org=self.org, current_user=self.alice)
        qs = form.fields["users"].queryset
        self.assertIn(self.bob, qs)
        self.assertNotIn(self.dave, qs)

    def test_current_user_excluded(self):
        form = ChatGroupForm(org=self.org, current_user=self.alice)
        self.assertNotIn(self.alice, form.fields["users"].queryset)


# ===========================================================================
# Auth guard tests
# ===========================================================================

class AuthGuardTest(TestCase):
    """All chat URLs must redirect unauthenticated users to the login page."""

    ANON_URLS = [
        ("chat_list", []),
        ("create_chat_direct", []),
        ("create_chat_group", []),
        ("ajax_chat_poll", []),
        ("ajax_chat_list_updates", []),
    ]

    def test_unauthenticated_redirected(self):
        client = Client()
        for name, args in self.ANON_URLS:
            with self.subTest(url=name):
                response = client.get(reverse(name, args=args))
                self.assertIn(response.status_code, [302, 301], msg=name)


# ===========================================================================
# View: chat_list
# ===========================================================================

class ChatListViewTest(ChatBaseTest):

    def test_renders_for_logged_in_user(self):
        self.login(self.alice)
        response = self.client.get(reverse("chat_list"))
        self.assertEqual(response.status_code, 200)

    def test_shows_own_direct_chat(self):
        chat = make_direct_chat(self.org, self.alice, self.bob)
        ident = chat.get_identifier()
        # The view only lists direct chats that have at least one message
        ChatMessageDirect.objects.create(chat=chat, user=self.alice, message="Hi", org=self.org)
        self.login(self.alice)
        response = self.client.get(reverse("chat_list"))
        conversations = response.context["conversations"]
        ids = [c["id"] for c in conversations]
        self.assertIn(ident, ids)

    def test_does_not_show_other_users_chat(self):
        chat = make_direct_chat(self.org, self.bob, self.carol)
        chat.get_identifier()
        self.login(self.alice)
        response = self.client.get(reverse("chat_list"))
        conversations = response.context["conversations"]
        ids = [c["id"] for c in conversations]
        self.assertNotIn(chat.identifier, ids)

    def test_unread_count_in_context(self):
        chat = make_direct_chat(self.org, self.alice, self.bob)
        ChatMessageDirect.objects.create(
            chat=chat, user=self.bob, org=self.org, message="unread"
        )
        self.login(self.alice)
        response = self.client.get(reverse("chat_list"))
        conv = next(
            c for c in response.context["conversations"] if c["type"] == "direct"
        )
        self.assertEqual(conv["unread_count"], 1)

    def test_group_chat_visible(self):
        group = make_group_chat(self.org, "MyGroup", self.alice, self.bob)
        group.get_identifier()
        self.login(self.alice)
        response = self.client.get(reverse("chat_list"))
        conversations = response.context["conversations"]
        group_ids = [c["id"] for c in conversations if c["type"] == "group"]
        self.assertIn(group.identifier, group_ids)


# ===========================================================================
# View: chat_direct
# ===========================================================================

class ChatDirectViewTest(ChatBaseTest):

    def setUp(self):
        super().setUp()
        self.chat = make_direct_chat(self.org, self.alice, self.bob)
        self.ident = self.chat.get_identifier()

    def test_get_renders_chat(self):
        self.login(self.alice)
        response = self.client.get(reverse("chat_direct", args=[self.ident]))
        self.assertEqual(response.status_code, 200)
        self.assertIn("chat_messages", response.context)

    def test_messages_marked_as_read_on_get(self):
        msg = ChatMessageDirect.objects.create(
            chat=self.chat, user=self.bob, org=self.org, message="hi"
        )
        self.assertFalse(msg.read)
        self.login(self.alice)
        self.client.get(reverse("chat_direct", args=[self.ident]))
        msg.refresh_from_db()
        self.assertTrue(msg.read)

    @patch_tasks
    def test_post_creates_message(self, *mocks):
        self.login(self.alice)
        self.client.post(
            reverse("chat_direct", args=[self.ident]),
            {"message": "Hello Bob"},
        )
        self.assertTrue(
            ChatMessageDirect.objects.filter(
                chat=self.chat, user=self.alice, message="Hello Bob"
            ).exists()
        )

    @patch_tasks
    def test_post_redirects_back_to_chat(self, *mocks):
        self.login(self.alice)
        response = self.client.post(
            reverse("chat_direct", args=[self.ident]),
            {"message": "Hey"},
        )
        self.assertRedirects(
            response, reverse("chat_direct", args=[self.ident]),
            fetch_redirect_response=False,
        )

    def test_non_member_redirected_to_list(self):
        self.login(self.carol)
        response = self.client.get(reverse("chat_direct", args=[self.ident]))
        self.assertRedirects(
            response, reverse("chat_list"), fetch_redirect_response=False
        )

    def test_other_org_user_redirected(self):
        self.login(self.dave)
        response = self.client.get(reverse("chat_direct", args=[self.ident]))
        self.assertRedirects(
            response, reverse("chat_list"), fetch_redirect_response=False
        )


# ===========================================================================
# View: chat_group
# ===========================================================================

class ChatGroupViewTest(ChatBaseTest):

    def setUp(self):
        super().setUp()
        self.group = make_group_chat(self.org, "Dev", self.alice, self.bob)
        self.ident = self.group.get_identifier()

    def test_get_renders_group(self):
        self.login(self.alice)
        response = self.client.get(reverse("chat_group", args=[self.ident]))
        self.assertEqual(response.status_code, 200)

    def test_messages_marked_as_read_on_get(self):
        msg = ChatMessageGroup.objects.create(
            chat=self.group, user=self.bob, org=self.org, message="yo"
        )
        self.login(self.alice)
        self.client.get(reverse("chat_group", args=[self.ident]))
        self.assertTrue(msg.read_by.filter(pk=self.alice.pk).exists())

    @patch_tasks
    def test_post_creates_group_message(self, *mocks):
        self.login(self.alice)
        self.client.post(
            reverse("chat_group", args=[self.ident]),
            {"message": "Group hello"},
        )
        self.assertTrue(
            ChatMessageGroup.objects.filter(
                chat=self.group, user=self.alice, message="Group hello"
            ).exists()
        )

    @patch_tasks
    def test_sender_marked_as_read_after_post(self, *mocks):
        self.login(self.alice)
        self.client.post(
            reverse("chat_group", args=[self.ident]),
            {"message": "Self-read check"},
        )
        msg = ChatMessageGroup.objects.get(chat=self.group, message="Self-read check")
        self.assertTrue(msg.read_by.filter(pk=self.alice.pk).exists())

    def test_non_member_redirected(self):
        self.login(self.carol)
        response = self.client.get(reverse("chat_group", args=[self.ident]))
        self.assertRedirects(
            response, reverse("chat_list"), fetch_redirect_response=False
        )


# ===========================================================================
# View: create_chat_direct
# ===========================================================================

class CreateChatDirectViewTest(ChatBaseTest):

    def test_get_renders_form(self):
        self.login(self.alice)
        response = self.client.get(reverse("create_chat_direct"))
        self.assertEqual(response.status_code, 200)
        self.assertIn("form", response.context)
        self.assertIn("available_users", response.context)

    @patch_tasks
    def test_post_creates_new_chat(self, *mocks):
        self.login(self.alice)
        self.client.post(
            reverse("create_chat_direct"), {"users": [self.bob.pk]}
        )
        self.assertTrue(
            ChatDirect.objects.filter(
                org=self.org, users=self.alice
            ).filter(users=self.bob).exists()
        )

    @patch_tasks
    def test_post_redirects_to_existing_chat(self, *mocks):
        existing = make_direct_chat(self.org, self.alice, self.bob)
        ident = existing.get_identifier()
        self.login(self.alice)
        response = self.client.post(
            reverse("create_chat_direct"), {"users": [self.bob.pk]}
        )
        self.assertRedirects(
            response,
            reverse("chat_direct", args=[ident]),
            fetch_redirect_response=False,
        )
        # No duplicate chat created
        count = (
            ChatDirect.objects.filter(org=self.org, users=self.alice)
            .filter(users=self.bob)
            .count()
        )
        self.assertEqual(count, 1)

    def test_available_users_excludes_current_user(self):
        self.login(self.alice)
        response = self.client.get(reverse("create_chat_direct"))
        available = list(response.context["available_users"])
        self.assertNotIn(self.alice, available)

    def test_available_users_excludes_other_org(self):
        self.login(self.alice)
        response = self.client.get(reverse("create_chat_direct"))
        available = list(response.context["available_users"])
        self.assertNotIn(self.dave, available)


# ===========================================================================
# View: create_chat_group
# ===========================================================================

class CreateChatGroupViewTest(ChatBaseTest):

    def test_get_renders_form(self):
        self.login(self.alice)
        response = self.client.get(reverse("create_chat_group"))
        self.assertEqual(response.status_code, 200)
        self.assertIn("form", response.context)

    @patch_tasks
    def test_post_creates_group(self, *mocks):
        self.login(self.alice)
        self.client.post(
            reverse("create_chat_group"),
            {"name": "New Group", "description": "", "users": [self.bob.pk]},
        )
        self.assertTrue(
            ChatGroup.objects.filter(org=self.org, name="New Group").exists()
        )

    @patch_tasks
    def test_creator_added_as_member(self, *mocks):
        self.login(self.alice)
        self.client.post(
            reverse("create_chat_group"),
            {"name": "Crew", "description": "", "users": [self.bob.pk]},
        )
        group = ChatGroup.objects.get(org=self.org, name="Crew")
        self.assertIn(self.alice, group.users.all())

    @patch_tasks
    def test_post_redirects_to_group(self, *mocks):
        self.login(self.alice)
        response = self.client.post(
            reverse("create_chat_group"),
            {"name": "Redirect Group", "description": "", "users": [self.bob.pk]},
        )
        group = ChatGroup.objects.get(org=self.org, name="Redirect Group")
        self.assertRedirects(
            response,
            reverse("chat_group", args=[group.get_identifier()]),
            fetch_redirect_response=False,
        )


# ===========================================================================
# View: send_message_direct (AJAX)
# ===========================================================================

class SendMessageDirectViewTest(ChatBaseTest):

    def setUp(self):
        super().setUp()
        self.chat = make_direct_chat(self.org, self.alice, self.bob)
        self.ident = self.chat.get_identifier()
        self.url = reverse("send_message_direct", args=[self.ident])

    @patch_tasks
    def test_post_json_creates_message_and_returns_json(self, *mocks):
        self.login(self.alice)
        response = self.client.post(
            self.url,
            data=json.dumps({"message": "Hello via AJAX"}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertIn("id", data)
        self.assertEqual(data["message"], "Hello via AJAX")
        self.assertIn("created_at", data)

    @patch_tasks
    def test_response_contains_user_str(self, *mocks):
        self.alice.first_name = "Alice"
        self.alice.last_name = "Smith"
        self.alice.save()
        self.login(self.alice)
        response = self.client.post(
            self.url,
            data=json.dumps({"message": "Test"}),
            content_type="application/json",
        )
        self.assertEqual(response.json()["user"], "Alice Smith")

    def test_empty_message_returns_400(self):
        self.login(self.alice)
        response = self.client.post(
            self.url,
            data=json.dumps({"message": "   "}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)

    def test_non_member_returns_404(self):
        self.login(self.carol)
        response = self.client.post(
            self.url,
            data=json.dumps({"message": "Hi"}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 404)

    def test_get_method_not_allowed(self):
        self.login(self.alice)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 405)

    @override_settings(
        CHANNEL_LAYERS={"default": {"BACKEND": "channels.layers.InMemoryChannelLayer"}}
    )
    @patch_tasks
    def test_response_includes_is_read_false_for_sender(self, *mocks):
        self.login(self.alice)
        response = self.client.post(
            self.url,
            data=json.dumps({"message": "Read me"}),
            content_type="application/json",
        )
        data = response.json()
        self.assertIn("is_read", data)
        self.assertFalse(data["is_read"])


# ===========================================================================
# Payload: direct read indicators
# ===========================================================================


class ChatMessagePayloadReadIndicatorTest(ChatBaseTest):

    def setUp(self):
        super().setUp()
        self.chat = make_direct_chat(self.org, self.alice, self.bob)
        self.group = make_group_chat(self.org, "G", self.alice, self.bob)

    def test_direct_sender_payload_includes_is_read(self):
        msg = ChatMessageDirect.objects.create(
            chat=self.chat, user=self.alice, org=self.org, message="hi"
        )
        payload = _chat_message_payload(msg, self.alice, viewer=self.alice)
        self.assertIn("is_read", payload)
        self.assertFalse(payload["is_read"])

    def test_direct_sender_payload_reflects_read_true(self):
        msg = ChatMessageDirect.objects.create(
            chat=self.chat, user=self.alice, org=self.org, message="hi", read=True
        )
        payload = _chat_message_payload(msg, self.alice, viewer=self.alice)
        self.assertTrue(payload["is_read"])

    def test_direct_recipient_payload_omits_is_read(self):
        msg = ChatMessageDirect.objects.create(
            chat=self.chat, user=self.bob, org=self.org, message="hi"
        )
        payload = _chat_message_payload(msg, self.bob, viewer=self.alice)
        self.assertNotIn("is_read", payload)

    def test_group_sender_payload_omits_is_read(self):
        msg = ChatMessageGroup.objects.create(
            chat=self.group, user=self.alice, org=self.org, message="hi"
        )
        payload = _chat_message_payload(msg, self.alice, viewer=self.alice)
        self.assertNotIn("is_read", payload)


# ===========================================================================
# View: send_message_group (AJAX)
# ===========================================================================

class SendMessageGroupViewTest(ChatBaseTest):

    def setUp(self):
        super().setUp()
        self.group = make_group_chat(self.org, "G", self.alice, self.bob)
        self.ident = self.group.get_identifier()
        self.url = reverse("send_message_group", args=[self.ident])

    @patch_tasks
    def test_post_creates_message(self, *mocks):
        self.login(self.alice)
        response = self.client.post(
            self.url,
            data=json.dumps({"message": "Group AJAX"}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(
            ChatMessageGroup.objects.filter(
                chat=self.group, user=self.alice, message="Group AJAX"
            ).exists()
        )

    @patch_tasks
    def test_sender_auto_read(self, *mocks):
        self.login(self.alice)
        self.client.post(
            self.url,
            data=json.dumps({"message": "Auto read"}),
            content_type="application/json",
        )
        msg = ChatMessageGroup.objects.get(chat=self.group, message="Auto read")
        self.assertTrue(msg.read_by.filter(pk=self.alice.pk).exists())

    def test_empty_message_returns_400(self):
        self.login(self.alice)
        response = self.client.post(
            self.url,
            data=json.dumps({"message": ""}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)

    def test_non_member_returns_404(self):
        self.login(self.carol)
        response = self.client.post(
            self.url,
            data=json.dumps({"message": "Sneak"}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 404)


# ===========================================================================
# Attachments: images and PDFs (upload, payload, serving)
# ===========================================================================

_PDF_BYTES = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"
_ZIP_BYTES = b"PK\x03\x04" + b"\x00" * 26  # docx/xlsx container header
_OLE_BYTES = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 24  # legacy doc/xls header
_DOCX_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
_XLSX_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _png_bytes():
    buf = io.BytesIO()
    Image.new("RGB", (2, 2), "red").save(buf, format="PNG")
    return buf.getvalue()


class ChatAttachmentTest(ChatBaseTest):

    def setUp(self):
        super().setUp()
        self._media_root = tempfile.mkdtemp()
        self._media_override = override_settings(MEDIA_ROOT=self._media_root)
        self._media_override.enable()
        self.chat = make_direct_chat(self.org, self.alice, self.bob)
        self.group = make_group_chat(self.org, "G", self.alice, self.bob)
        self.direct_url = reverse("send_message_direct", args=[self.chat.get_identifier()])
        self.group_url = reverse("send_message_group", args=[self.group.get_identifier()])

    def tearDown(self):
        self._media_override.disable()
        shutil.rmtree(self._media_root, ignore_errors=True)
        super().tearDown()

    def _post_file(self, url, name, content, content_type):
        return self.client.post(
            url,
            {"message": "", "image": SimpleUploadedFile(name, content, content_type=content_type)},
        )

    @patch_tasks
    def test_direct_pdf_upload_returns_pdf_payload(self, *mocks):
        self.login(self.alice)
        response = self._post_file(self.direct_url, "doc.pdf", _PDF_BYTES, "application/pdf")
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["attachment_type"], "pdf")
        msg = ChatMessageDirect.objects.get(pk=data["id"])
        self.assertTrue(msg.image.name.endswith(".pdf"))

    @patch_tasks
    def test_group_pdf_upload_returns_pdf_payload(self, *mocks):
        self.login(self.alice)
        response = self._post_file(self.group_url, "doc.pdf", _PDF_BYTES, "application/pdf")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["attachment_type"], "pdf")

    @patch_tasks
    def test_image_upload_returns_image_payload(self, *mocks):
        self.login(self.alice)
        response = self._post_file(self.direct_url, "pic.png", _png_bytes(), "image/png")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["attachment_type"], "image")

    @patch_tasks
    def test_unsupported_file_rejected(self, *mocks):
        self.login(self.alice)
        response = self._post_file(self.group_url, "notes.txt", b"hello", "text/plain")
        self.assertEqual(response.status_code, 400)
        self.assertFalse(ChatMessageGroup.objects.filter(chat=self.group).exists())

    @patch_tasks
    def test_pdf_served_inline_and_as_download_to_members(self, *mocks):
        self.login(self.alice)
        data = self._post_file(self.direct_url, "doc.pdf", _PDF_BYTES, "application/pdf").json()

        self.login(self.bob)
        response = self.client.get(data["image_url"])
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")
        self.assertTrue(response["Content-Disposition"].startswith("inline"))
        self.assertEqual(b"".join(response.streaming_content), _PDF_BYTES)

        response = self.client.get(data["image_url"] + "?download=1")
        self.assertTrue(response["Content-Disposition"].startswith("attachment"))
        self.assertIn(".pdf", response["Content-Disposition"])

    @patch_tasks
    def test_pdf_not_served_to_non_member(self, *mocks):
        self.login(self.alice)
        data = self._post_file(self.direct_url, "doc.pdf", _PDF_BYTES, "application/pdf").json()
        self.login(self.carol)
        self.assertEqual(self.client.get(data["image_url"]).status_code, 404)

    def test_legacy_pdf_without_extension_detected(self):
        msg = ChatMessageDirect(chat=self.chat, user=self.alice, org=self.org, message="")
        msg.image.save("upload", SimpleUploadedFile("upload", _PDF_BYTES), save=False)
        msg.save()
        self.assertEqual(Path(msg.image.name).suffix, "")
        self.assertTrue(msg.is_pdf_attachment())

        self.login(self.bob)
        response = self.client.get(msg.get_image_public_url())
        self.assertEqual(response["Content-Type"], "application/pdf")

    @patch_tasks
    def test_word_and_excel_uploads_return_document_payload(self, *mocks):
        self.login(self.alice)
        cases = [
            ("brief.docx", _ZIP_BYTES, _DOCX_TYPE, "word", ".docx"),
            ("alt.doc", _OLE_BYTES, "application/msword", "word", ".doc"),
            ("liste.XLSX", _ZIP_BYTES, _XLSX_TYPE, "excel", ".xlsx"),
            ("alt.xls", _OLE_BYTES, "application/vnd.ms-excel", "excel", ".xls"),
        ]
        for name, content, content_type, kind, ext in cases:
            with self.subTest(name=name):
                response = self._post_file(self.direct_url, name, content, content_type)
                self.assertEqual(response.status_code, 200)
                data = response.json()
                self.assertEqual(data["attachment_type"], kind)
                msg = ChatMessageDirect.objects.get(pk=data["id"])
                self.assertTrue(msg.image.name.endswith(ext))
                self.assertTrue(msg.is_document_attachment())

    @patch_tasks
    def test_office_file_with_wrong_content_rejected(self, *mocks):
        self.login(self.alice)
        response = self._post_file(self.group_url, "brief.docx", b"<html><script>", _DOCX_TYPE)
        self.assertEqual(response.status_code, 400)
        response = self._post_file(self.group_url, "liste.xlsx", _PDF_BYTES, _XLSX_TYPE)
        self.assertEqual(response.status_code, 400)
        self.assertFalse(ChatMessageGroup.objects.filter(chat=self.group).exists())

    @patch_tasks
    def test_word_always_served_as_download(self, *mocks):
        self.login(self.alice)
        data = self._post_file(self.direct_url, "brief.docx", _ZIP_BYTES, _DOCX_TYPE).json()

        self.login(self.bob)
        response = self.client.get(data["image_url"])
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], _DOCX_TYPE)
        self.assertTrue(response["Content-Disposition"].startswith("attachment"))
        self.assertIn(".docx", response["Content-Disposition"])
        self.assertEqual(response["X-Content-Type-Options"], "nosniff")

    @patch_tasks
    def test_chat_page_renders_excel_card(self, *mocks):
        self.login(self.alice)
        data = self._post_file(self.group_url, "liste.xlsx", _ZIP_BYTES, _XLSX_TYPE).json()
        response = self.client.get(reverse("chat_group", args=[self.group.get_identifier()]))
        self.assertContains(response, 'data-attachment-type="excel"')
        self.assertContains(response, "bi-file-earmark-excel")
        self.assertContains(response, data["image_url"] + "?download=1")
        self.assertContains(response, ".xlsx")  # accept attribute of the file input

    def test_push_body_names_attachment_type(self):
        from chat.tasks import _chat_push_body
        for name, content, note in [
            ("pic.png", _png_bytes(), "📷 Bild"),
            ("doc.pdf", _PDF_BYTES, "📄 PDF"),
            ("brief.docx", _ZIP_BYTES, "📝 Word-Dokument"),
            ("liste.xlsx", _ZIP_BYTES, "📈 Excel-Tabelle"),
        ]:
            with self.subTest(name=name):
                msg = ChatMessageDirect(chat=self.chat, user=self.alice, org=self.org, message="")
                msg.image.save(name, SimpleUploadedFile(name, content), save=False)
                msg.save()
                self.assertEqual(_chat_push_body(self.alice, msg), f"💬 {self.alice}: {note}")
                msg.message = "Hi"
                self.assertEqual(_chat_push_body(self.alice, msg), f"💬 {self.alice}: Hi · {note}")

    @patch_tasks
    def test_chat_page_renders_pdf_links(self, *mocks):
        self.login(self.alice)
        data = self._post_file(self.group_url, "doc.pdf", _PDF_BYTES, "application/pdf").json()
        response = self.client.get(reverse("chat_group", args=[self.group.get_identifier()]))
        self.assertContains(response, 'class="chat-bubble-file"')
        self.assertContains(response, data["image_url"] + "?download=1")


# ===========================================================================
# Unread divider on chat entry
# ===========================================================================

class ChatUnreadDividerTest(ChatBaseTest):

    def setUp(self):
        super().setUp()
        self.chat = make_direct_chat(self.org, self.alice, self.bob)
        self.group = make_group_chat(self.org, "G", self.alice, self.bob, self.carol)

    def _direct(self, user, text, read=False):
        return ChatMessageDirect.objects.create(
            chat=self.chat, user=user, org=self.org, message=text, read=read
        )

    def _group(self, user, text, read_by=()):
        msg = ChatMessageGroup.objects.create(chat=self.group, user=user, org=self.org, message=text)
        for u in read_by:
            msg.read_by.add(u)
        return msg

    def test_direct_divider_before_first_unread(self):
        self._direct(self.bob, "alt", read=True)
        self._direct(self.alice, "eigene")
        first = self._direct(self.bob, "neu 1")
        self._direct(self.bob, "neu 2")
        self.login(self.alice)
        response = self.client.get(reverse("chat_direct", args=[self.chat.get_identifier()]))
        self.assertEqual(response.context["first_unread_id"], first.id)
        self.assertEqual(response.context["unread_count"], 2)
        self.assertContains(response, "chat-unread-divider", count=1)
        self.assertContains(response, "2 neue Nachrichten")

    def test_direct_no_divider_when_all_read_or_own(self):
        self._direct(self.bob, "alt", read=True)
        self._direct(self.alice, "eigene ungelesen")
        self.login(self.alice)
        response = self.client.get(reverse("chat_direct", args=[self.chat.get_identifier()]))
        self.assertIsNone(response.context["first_unread_id"])
        self.assertNotContains(response, "chat-unread-divider")

    def test_divider_gone_on_second_visit(self):
        self._direct(self.bob, "neu")
        self.login(self.alice)
        url = reverse("chat_direct", args=[self.chat.get_identifier()])
        self.assertContains(self.client.get(url), "chat-unread-divider")
        self.assertNotContains(self.client.get(url), "chat-unread-divider")

    def test_group_divider_is_per_user(self):
        self._group(self.bob, "alt", read_by=[self.bob, self.alice])
        first_for_alice = self._group(self.bob, "neu", read_by=[self.bob])
        self.login(self.alice)
        response = self.client.get(reverse("chat_group", args=[self.group.get_identifier()]))
        self.assertEqual(response.context["first_unread_id"], first_for_alice.id)
        self.assertContains(response, "1 neue Nachricht<")

        self.login(self.carol)
        response = self.client.get(reverse("chat_group", args=[self.group.get_identifier()]))
        self.assertEqual(response.context["unread_count"], 2)


# ===========================================================================
# View: ajax_chat_poll
# ===========================================================================

class AjaxChatPollViewTest(ChatBaseTest):

    def test_returns_zero_when_no_messages(self):
        self.login(self.alice)
        response = self.client.get(reverse("ajax_chat_poll"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["number_of_unread_messages"], 0)

    def test_counts_unread_direct_messages(self):
        chat = make_direct_chat(self.org, self.alice, self.bob)
        ChatMessageDirect.objects.create(
            chat=chat, user=self.bob, org=self.org, message="unread"
        )
        self.login(self.alice)
        data = self.client.get(reverse("ajax_chat_poll")).json()
        self.assertEqual(data["number_of_unread_messages"], 1)

    def test_own_messages_not_counted(self):
        chat = make_direct_chat(self.org, self.alice, self.bob)
        ChatMessageDirect.objects.create(
            chat=chat, user=self.alice, org=self.org, message="own"
        )
        self.login(self.alice)
        data = self.client.get(reverse("ajax_chat_poll")).json()
        self.assertEqual(data["number_of_unread_messages"], 0)

    def test_counts_unread_group_messages(self):
        group = make_group_chat(self.org, "G", self.alice, self.bob)
        ChatMessageGroup.objects.create(
            chat=group, user=self.bob, org=self.org, message="group unread"
        )
        self.login(self.alice)
        data = self.client.get(reverse("ajax_chat_poll")).json()
        self.assertEqual(data["number_of_unread_messages"], 1)

    def test_read_group_messages_not_counted(self):
        group = make_group_chat(self.org, "G", self.alice, self.bob)
        msg = ChatMessageGroup.objects.create(
            chat=group, user=self.bob, org=self.org, message="already read"
        )
        msg.mark_as_read_by(self.alice)
        self.login(self.alice)
        data = self.client.get(reverse("ajax_chat_poll")).json()
        self.assertEqual(data["number_of_unread_messages"], 0)


# ===========================================================================
# View: ajax_chat_list_updates
# ===========================================================================

class AjaxChatListUpdatesViewTest(ChatBaseTest):

    def test_returns_conversation_list(self):
        chat = make_direct_chat(self.org, self.alice, self.bob)
        chat.get_identifier()
        self.login(self.alice)
        data = self.client.get(reverse("ajax_chat_list_updates")).json()
        self.assertIn("conversations", data)
        self.assertTrue(any(c["id"] == chat.identifier for c in data["conversations"]))

    def test_unread_count_correct(self):
        chat = make_direct_chat(self.org, self.alice, self.bob)
        ident = chat.get_identifier()  # ensure identifier is generated & saved
        ChatMessageDirect.objects.create(
            chat=chat, user=self.bob, org=self.org, message="hi"
        )
        self.login(self.alice)
        data = self.client.get(reverse("ajax_chat_list_updates")).json()
        conv = next(c for c in data["conversations"] if c["id"] == ident)
        self.assertEqual(conv["unread_count"], 1)

    def test_other_users_chats_not_returned(self):
        chat = make_direct_chat(self.org, self.bob, self.carol)
        chat.get_identifier()
        self.login(self.alice)
        data = self.client.get(reverse("ajax_chat_list_updates")).json()
        ids = [c["id"] for c in data["conversations"]]
        self.assertNotIn(chat.identifier, ids)


# ===========================================================================
# View: ajax_chat_updates
# ===========================================================================

class AjaxChatUpdatesViewTest(ChatBaseTest):

    def setUp(self):
        super().setUp()
        self.chat = make_direct_chat(self.org, self.alice, self.bob)
        self.ident = self.chat.get_identifier()
        self.group = make_group_chat(self.org, "G", self.alice, self.bob)
        self.gident = self.group.get_identifier()

    def _updates_url(self, chat_type, chat_id, last_id=0):
        base = reverse("ajax_chat_updates", args=[chat_type, chat_id])
        return f"{base}?last_id={last_id}"

    def test_returns_new_direct_messages(self):
        msg = ChatMessageDirect.objects.create(
            chat=self.chat, user=self.bob, org=self.org, message="new"
        )
        self.login(self.alice)
        data = self.client.get(self._updates_url("direct", self.ident, 0)).json()
        self.assertEqual(len(data["messages"]), 1)
        self.assertEqual(data["messages"][0]["id"], msg.id)

    def test_last_id_filters_already_seen_messages(self):
        msg1 = ChatMessageDirect.objects.create(
            chat=self.chat, user=self.bob, org=self.org, message="old"
        )
        msg2 = ChatMessageDirect.objects.create(
            chat=self.chat, user=self.bob, org=self.org, message="new"
        )
        self.login(self.alice)
        data = self.client.get(
            self._updates_url("direct", self.ident, msg1.id)
        ).json()
        ids = [m["id"] for m in data["messages"]]
        self.assertNotIn(msg1.id, ids)
        self.assertIn(msg2.id, ids)

    def test_direct_messages_marked_as_read(self):
        msg = ChatMessageDirect.objects.create(
            chat=self.chat, user=self.bob, org=self.org, message="mark me"
        )
        self.assertFalse(msg.read)
        self.login(self.alice)
        self.client.get(self._updates_url("direct", self.ident, 0))
        msg.refresh_from_db()
        self.assertTrue(msg.read)

    def test_returns_new_group_messages(self):
        msg = ChatMessageGroup.objects.create(
            chat=self.group, user=self.bob, org=self.org, message="group new"
        )
        self.login(self.alice)
        data = self.client.get(self._updates_url("group", self.gident, 0)).json()
        ids = [m["id"] for m in data["messages"]]
        self.assertIn(msg.id, ids)

    def test_group_messages_marked_as_read(self):
        msg = ChatMessageGroup.objects.create(
            chat=self.group, user=self.bob, org=self.org, message="read me"
        )
        self.login(self.alice)
        self.client.get(self._updates_url("group", self.gident, 0))
        self.assertTrue(msg.read_by.filter(pk=self.alice.pk).exists())

    def test_invalid_chat_type_returns_400(self):
        self.login(self.alice)
        response = self.client.get(self._updates_url("unknown", self.ident, 0))
        self.assertEqual(response.status_code, 400)

    def test_non_member_returns_404(self):
        self.login(self.carol)
        response = self.client.get(self._updates_url("direct", self.ident, 0))
        self.assertEqual(response.status_code, 404)

    def test_message_payload_fields(self):
        ChatMessageDirect.objects.create(
            chat=self.chat, user=self.bob, org=self.org, message="payload"
        )
        self.login(self.alice)
        data = self.client.get(self._updates_url("direct", self.ident, 0)).json()
        msg = data["messages"][0]
        for field in ("id", "user", "user_id", "message", "created_at"):
            self.assertIn(field, msg)


# ===========================================================================
# View: edit_message_direct / edit_message_group
# ===========================================================================

class ChatEditMessageTest(ChatBaseTest):

    def setUp(self):
        super().setUp()
        self.chat = make_direct_chat(self.org, self.alice, self.bob)
        self.ident = self.chat.get_identifier()
        self.direct_msg = ChatMessageDirect.objects.create(
            chat=self.chat, user=self.alice, org=self.org, message="Original"
        )
        self.direct_edit_url = reverse(
            "edit_message_direct",
            args=[self.ident, self.direct_msg.id],
        )

        self.group = make_group_chat(self.org, "G", self.alice, self.bob)
        self.gident = self.group.get_identifier()
        self.group_msg = ChatMessageGroup.objects.create(
            chat=self.group, user=self.alice, org=self.org, message="Original group"
        )
        self.group_edit_url = reverse(
            "edit_message_group",
            args=[self.gident, self.group_msg.id],
        )

    def _post_edit(self, url, message):
        return self.client.post(
            url,
            data=json.dumps({"message": message}),
            content_type="application/json",
        )

    def test_edit_direct_message_success(self):
        self.login(self.alice)
        response = self._post_edit(self.direct_edit_url, "Updated text")
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data["ok"])
        self.assertEqual(data["message"], "Updated text")
        self.direct_msg.refresh_from_db()
        self.assertEqual(self.direct_msg.message, "Updated text")
        self.assertTrue(self.direct_msg.is_edited)

    def test_edit_group_message_success(self):
        self.login(self.alice)
        response = self._post_edit(self.group_edit_url, "Updated group text")
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data["ok"])
        self.group_msg.refresh_from_db()
        self.assertEqual(self.group_msg.message, "Updated group text")
        self.assertTrue(self.group_msg.is_edited)

    def test_edit_direct_wrong_user_returns_403(self):
        self.login(self.bob)
        response = self._post_edit(self.direct_edit_url, "Hacked")
        self.assertEqual(response.status_code, 403)
        self.direct_msg.refresh_from_db()
        self.assertEqual(self.direct_msg.message, "Original")

    def test_edit_group_wrong_user_returns_403(self):
        self.login(self.bob)
        response = self._post_edit(self.group_edit_url, "Hacked")
        self.assertEqual(response.status_code, 403)
        self.group_msg.refresh_from_db()
        self.assertEqual(self.group_msg.message, "Original group")

    def test_edit_direct_non_member_returns_404(self):
        self.login(self.carol)
        response = self._post_edit(self.direct_edit_url, "Sneak")
        self.assertEqual(response.status_code, 404)

    def test_edit_group_non_member_returns_404(self):
        self.login(self.carol)
        response = self._post_edit(self.group_edit_url, "Sneak")
        self.assertEqual(response.status_code, 404)

    def test_edit_direct_unauthenticated_redirects(self):
        response = self._post_edit(self.direct_edit_url, "No auth")
        self.assertEqual(response.status_code, 302)

    def test_edit_direct_empty_message_returns_400(self):
        self.login(self.alice)
        response = self._post_edit(self.direct_edit_url, "   ")
        self.assertEqual(response.status_code, 400)

    def test_edit_group_empty_message_returns_400(self):
        self.login(self.alice)
        response = self._post_edit(self.group_edit_url, "")
        self.assertEqual(response.status_code, 400)

    def test_edit_direct_get_not_allowed(self):
        self.login(self.alice)
        response = self.client.get(self.direct_edit_url)
        self.assertEqual(response.status_code, 405)

    def test_edit_direct_too_old_returns_403(self):
        ChatMessageDirect.objects.filter(pk=self.direct_msg.pk).update(
            created_at=timezone.now() - CHAT_MESSAGE_EDIT_WINDOW - timedelta(minutes=1)
        )
        self.login(self.alice)
        response = self._post_edit(self.direct_edit_url, "Too late")
        self.assertEqual(response.status_code, 403)
        self.direct_msg.refresh_from_db()
        self.assertEqual(self.direct_msg.message, "Original")

    def test_edit_group_too_old_returns_403(self):
        ChatMessageGroup.objects.filter(pk=self.group_msg.pk).update(
            created_at=timezone.now() - CHAT_MESSAGE_EDIT_WINDOW - timedelta(minutes=1)
        )
        self.login(self.alice)
        response = self._post_edit(self.group_edit_url, "Too late")
        self.assertEqual(response.status_code, 403)
        self.group_msg.refresh_from_db()
        self.assertEqual(self.group_msg.message, "Original group")


class ChatDeleteMessageTest(ChatBaseTest):

    def setUp(self):
        super().setUp()
        self.chat = make_direct_chat(self.org, self.alice, self.bob)
        self.direct_msg = ChatMessageDirect.objects.create(
            chat=self.chat, user=self.alice, org=self.org, message="Weg damit"
        )
        self.direct_url = reverse(
            "delete_message_direct", args=[self.chat.get_identifier(), self.direct_msg.id]
        )
        self.group = make_group_chat(self.org, "G", self.alice, self.bob)
        self.group_msg = ChatMessageGroup.objects.create(
            chat=self.group, user=self.alice, org=self.org, message="Weg damit"
        )
        self.group_url = reverse(
            "delete_message_group", args=[self.group.get_identifier(), self.group_msg.id]
        )

    def test_delete_direct_message_success(self):
        self.login(self.alice)
        response = self.client.post(self.direct_url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"ok": True, "id": self.direct_msg.id})
        self.assertFalse(ChatMessageDirect.objects.filter(pk=self.direct_msg.pk).exists())

    def test_delete_group_message_success(self):
        self.login(self.alice)
        response = self.client.post(self.group_url)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(ChatMessageGroup.objects.filter(pk=self.group_msg.pk).exists())

    def test_delete_wrong_user_returns_403(self):
        self.login(self.bob)
        self.assertEqual(self.client.post(self.direct_url).status_code, 403)
        self.assertEqual(self.client.post(self.group_url).status_code, 403)
        self.assertTrue(ChatMessageDirect.objects.filter(pk=self.direct_msg.pk).exists())
        self.assertTrue(ChatMessageGroup.objects.filter(pk=self.group_msg.pk).exists())

    def test_delete_non_member_returns_404(self):
        self.login(self.carol)
        self.assertEqual(self.client.post(self.direct_url).status_code, 404)
        self.assertEqual(self.client.post(self.group_url).status_code, 404)

    def test_delete_too_old_returns_403(self):
        too_old = timezone.now() - CHAT_MESSAGE_EDIT_WINDOW - timedelta(minutes=1)
        ChatMessageDirect.objects.filter(pk=self.direct_msg.pk).update(created_at=too_old)
        ChatMessageGroup.objects.filter(pk=self.group_msg.pk).update(created_at=too_old)
        self.login(self.alice)
        self.assertEqual(self.client.post(self.direct_url).status_code, 403)
        self.assertEqual(self.client.post(self.group_url).status_code, 403)
        self.assertTrue(ChatMessageDirect.objects.filter(pk=self.direct_msg.pk).exists())

    def test_delete_get_not_allowed(self):
        self.login(self.alice)
        self.assertEqual(self.client.get(self.direct_url).status_code, 405)

    def test_payload_and_page_expose_delete_only_within_window(self):
        payload = _chat_message_payload(self.direct_msg, self.alice, viewer=self.alice)
        self.assertTrue(payload["can_delete"])
        self.login(self.alice)
        page = self.client.get(reverse("chat_direct", args=[self.chat.get_identifier()]))
        self.assertContains(page, "chat-delete-btn")
        self.assertContains(page, 'id="chatDeleteModal"')
        self.assertContains(page, 'id="chat-delete-attachment"')

        ChatMessageDirect.objects.filter(pk=self.direct_msg.pk).update(
            created_at=timezone.now() - CHAT_MESSAGE_EDIT_WINDOW - timedelta(minutes=1)
        )
        self.direct_msg.refresh_from_db()
        payload = _chat_message_payload(self.direct_msg, self.alice, viewer=self.alice)
        self.assertFalse(payload["can_delete"])
        page = self.client.get(reverse("chat_direct", args=[self.chat.get_identifier()]))
        self.assertNotContains(page, "chat-delete-btn")

    def test_payload_for_other_user_omits_can_delete(self):
        payload = _chat_message_payload(self.direct_msg, self.alice, viewer=self.bob)
        self.assertNotIn("can_delete", payload)


# ===========================================================================
# WebSocket: ChatBadgeConsumer
# ===========================================================================


@override_settings(
    CHANNEL_LAYERS={"default": {"BACKEND": "channels.layers.InMemoryChannelLayer"}}
)
class ChatBadgeWebSocketTest(TransactionTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._register_email_patcher = patch("ORG.tasks.send_register_email_task.s")
        cls._mock_register_email = cls._register_email_patcher.start()
        cls._mock_register_email.return_value.apply_async = MagicMock()

    @classmethod
    def tearDownClass(cls):
        cls._register_email_patcher.stop()
        super().tearDownClass()

    def setUp(self):
        self.org = make_org()
        self.cluster = make_cluster(self.org)
        self.alice = make_user(self.org, "alice_badge_ws", self.cluster)
        self.bob = make_user(self.org, "bob_badge_ws", self.cluster)
        self.client = Client()

    def _badge_ws_headers(self):
        self.client.force_login(self.alice)
        c = self.client.cookies.get(settings.SESSION_COOKIE_NAME)
        self.assertIsNotNone(c)
        cookie = f"{settings.SESSION_COOKIE_NAME}={c.value}".encode()
        return [(b"cookie", cookie), WS_ORIGIN_HEADER]

    def test_anonymous_connection_not_accepted(self):
        async def run():
            communicator = WebsocketCommunicator(application, "/ws/chat/badge/")
            connected, _ = await communicator.connect(timeout=WS_TIMEOUT)
            self.assertFalse(connected)
            await communicator.disconnect()

        asyncio.run(run())

    def test_foreign_origin_not_accepted(self):
        headers = [
            h for h in self._badge_ws_headers() if h[0] != b"origin"
        ] + [(b"origin", b"https://evil.example")]

        async def run():
            communicator = WebsocketCommunicator(
                application, "/ws/chat/badge/", headers=headers
            )
            connected, _ = await communicator.connect(timeout=WS_TIMEOUT)
            self.assertFalse(connected)
            await communicator.disconnect()

        asyncio.run(run())

    def test_authenticated_receives_initial_unread_count(self):
        chat = make_direct_chat(self.org, self.alice, self.bob)
        ChatMessageDirect.objects.create(
            chat=chat, user=self.bob, org=self.org, message="hi"
        )
        headers = self._badge_ws_headers()

        async def run():
            communicator = WebsocketCommunicator(
                application,
                "/ws/chat/badge/",
                headers=headers,
            )
            connected, _ = await communicator.connect(timeout=WS_TIMEOUT)
            self.assertTrue(connected)
            msg = await communicator.receive_json_from(timeout=WS_TIMEOUT)
            self.assertEqual(msg["number_of_unread_messages"], 1)
            await communicator.disconnect()

        asyncio.run(run())

    def test_group_send_delivers_badge_update(self):
        headers = self._badge_ws_headers()

        async def run():
            communicator = WebsocketCommunicator(
                application,
                "/ws/chat/badge/",
                headers=headers,
            )
            connected, _ = await communicator.connect(timeout=WS_TIMEOUT)
            self.assertTrue(connected)
            initial = await communicator.receive_json_from(timeout=WS_TIMEOUT)
            self.assertEqual(initial["number_of_unread_messages"], 0)

            layer = get_channel_layer()
            await layer.group_send(
                f"chat_user_{self.alice.pk}",
                {"type": "unread.badge", "number_of_unread_messages": 7},
            )
            pushed = await communicator.receive_json_from(timeout=WS_TIMEOUT)
            self.assertEqual(pushed["number_of_unread_messages"], 7)
            await communicator.disconnect()

        asyncio.run(run())


@override_settings(
    CHANNEL_LAYERS={"default": {"BACKEND": "channels.layers.InMemoryChannelLayer"}}
)
class ChatDirectWebSocketReadReceiptTest(TransactionTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._register_email_patcher = patch("ORG.tasks.send_register_email_task.s")
        cls._mock_register_email = cls._register_email_patcher.start()
        cls._mock_register_email.return_value.apply_async = MagicMock()

    @classmethod
    def tearDownClass(cls):
        cls._register_email_patcher.stop()
        super().tearDownClass()

    def setUp(self):
        self.org = make_org()
        self.cluster = make_cluster(self.org)
        self.alice = make_user(self.org, "alice_read_ws", self.cluster)
        self.bob = make_user(self.org, "bob_read_ws", self.cluster)
        self.chat = make_direct_chat(self.org, self.alice, self.bob)
        self.ident = self.chat.get_identifier()
        self.client = Client()

    def _chat_ws_headers(self, user):
        client = Client()
        client.force_login(user)
        c = client.cookies.get(settings.SESSION_COOKIE_NAME)
        self.assertIsNotNone(c)
        cookie = f"{settings.SESSION_COOKIE_NAME}={c.value}".encode()
        return [(b"cookie", cookie), WS_ORIGIN_HEADER]

    @patch("chat.consumers.notify_users_about_new_direct_chat_message")
    def test_recipient_read_notifies_sender(self, _mock_notify):
        ws_url = f"/ws/chat/direct/{self.ident}/"
        alice_headers = self._chat_ws_headers(self.alice)
        bob_headers = self._chat_ws_headers(self.bob)

        async def run():
            alice_comm = WebsocketCommunicator(
                application, ws_url, headers=alice_headers
            )
            bob_comm = WebsocketCommunicator(
                application, ws_url, headers=bob_headers
            )
            self.assertTrue((await alice_comm.connect(timeout=WS_TIMEOUT))[0])
            self.assertTrue((await bob_comm.connect(timeout=WS_TIMEOUT))[0])

            await alice_comm.send_json_to({"message": "Hello Bob"})

            alice_messages = []
            for _ in range(2):
                alice_messages.append(await alice_comm.receive_json_from(timeout=WS_TIMEOUT))

            own_msg = next(m for m in alice_messages if m.get("message") == "Hello Bob")
            read_evt = next(m for m in alice_messages if m.get("action") == "read")

            self.assertFalse(own_msg["is_read"])
            self.assertEqual(read_evt["id"], own_msg["id"])
            self.assertTrue(read_evt["is_read"])

            bob_msg = await bob_comm.receive_json_from(timeout=WS_TIMEOUT)
            self.assertEqual(bob_msg["id"], own_msg["id"])
            self.assertNotIn("is_read", bob_msg)

            await alice_comm.disconnect()
            await bob_comm.disconnect()
            return own_msg["id"]

        msg_id = asyncio.run(run())
        msg = ChatMessageDirect.objects.get(pk=msg_id)
        self.assertTrue(msg.read)


# ---------------------------------------------------------------------------
# Chat email templates
# ---------------------------------------------------------------------------

class ChatEmailTemplateTests(TestCase):
    _BASE_KWARGS = {
        'sender_name': 'Alice Sender',
        'message_text': 'Hallo!\nWie geht es?',
        'has_image': False,
        'group_name': None,
        'action_url': 'https://example.test/chat/abc/',
        'unsubscribe_url': 'https://example.test/unsubscribe/1/',
        'user_name': 'Bob Recipient',
        'org_name': 'Test Org',
        'image_url': 'https://example.test/logo.png',
        'org_color': '#336699',
    }

    def test_direct_message_email_uses_base_template_and_bubble(self):
        from Global.send_email import format_chat_new_message_email

        html = format_chat_new_message_email(**self._BASE_KWARGS)

        self.assertIn('Test Org', html)
        self.assertIn('Hallo Bob Recipient', html)
        self.assertIn('English version', html)
        self.assertIn('Hello Bob Recipient', html)
        self.assertIn('background:#f1f3f5', html)
        self.assertIn('border-bottom-left-radius:0.25rem', html)
        self.assertIn('Du hast eine neue Nachricht erhalten', html)
        self.assertIn('You received a new message', html)
        self.assertIn('Hallo!<br>Wie geht es?', html)
        self.assertIn('Zur Nachricht', html)
        self.assertIn('View message', html)

    def test_group_message_email_uses_group_intro(self):
        from Global.send_email import format_chat_new_message_email

        kwargs = {**self._BASE_KWARGS, 'group_name': 'Team Chat'}
        html = format_chat_new_message_email(**kwargs)

        self.assertIn('in der Gruppe „Team Chat"', html)
        self.assertIn('in the group "Team Chat"', html)

    def test_message_email_shows_image_badge_bilingual(self):
        from Global.send_email import format_chat_new_message_email

        kwargs = {**self._BASE_KWARGS, 'has_image': True, 'message_text': ''}
        html = format_chat_new_message_email(**kwargs)

        self.assertIn('📷 Bild', html)
        self.assertIn('📷 Image', html)

    def test_message_email_shows_document_badge_bilingual(self):
        from Global.send_email import format_chat_new_message_email

        for attachment_type, de, en in [
            ('pdf', '📄 PDF', '📄 PDF'),
            ('word', '📝 Word-Dokument', '📝 Word document'),
            ('excel', '📈 Excel-Tabelle', '📈 Excel spreadsheet'),
        ]:
            with self.subTest(attachment_type=attachment_type):
                kwargs = {**self._BASE_KWARGS, 'has_image': True, 'message_text': '', 'attachment_type': attachment_type}
                html = format_chat_new_message_email(**kwargs)
                self.assertIn(de, html)
                self.assertIn(en, html)
                self.assertNotIn('📷', html)
