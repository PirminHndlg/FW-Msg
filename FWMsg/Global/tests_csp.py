import html as html_lib
import json
import re
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from ORG.models import Organisation

INLINE_SCRIPT_RE = re.compile(r'<script\b(?![^>]*\bsrc=)(?![^>]*application/(?:ld\+)?json)([^>]*)>', re.I)
SCRIPT_BLOCK_RE = re.compile(r'<script\b[^>]*>.*?</script>', re.I | re.S)
INLINE_HANDLER_RE = re.compile(r'<[a-z][^>]*\son[a-z]+\s*=', re.I)
DATA_ARGS_RE = re.compile(r'\sdata-args=(?:"([^"]*)"|\'([^\']*)\')')


class ContentSecurityPolicyTests(TestCase):
    """script-src without 'unsafe-inline': inline scripts need the nonce,
    inline event handlers (onclick=...) would be blocked."""

    def setUp(self):
        with patch('ORG.tasks.send_register_email_task'):
            self.org = Organisation.objects.create(name='CSP test org', email='org@example.com')
        self.user = User.objects.get(customuser__org=self.org)
        cluster = self.user.person_cluster
        for flag in ('aufgaben', 'calendar', 'dokumente', 'ampel', 'bilder', 'posts', 'map'):
            setattr(cluster, flag, True)
        cluster.save()

    def assert_page_csp_compatible(self, response):
        self.assertEqual(response.status_code, 200)
        policy = response.headers['Content-Security-Policy']
        html = response.content.decode()
        inline_scripts = INLINE_SCRIPT_RE.findall(html)
        # Django only adds the nonce to the header once a template used it.
        nonce_match = re.search(r"'nonce-([^']+)'", policy)
        if inline_scripts:
            self.assertIsNotNone(nonce_match, 'inline scripts, but no nonce in the policy')
        for attrs in inline_scripts:
            self.assertIn(f'nonce="{nonce_match.group(1)}"', attrs, f'inline <script{attrs}> without the nonce')
        markup = SCRIPT_BLOCK_RE.sub('', html)
        handler = INLINE_HANDLER_RE.search(markup)
        self.assertIsNone(handler, f'inline event handler: {handler and handler.group(0)[:200]}')
        # data-args of actions.js must be a JSON array
        for double_quoted, single_quoted in DATA_ARGS_RE.findall(markup):
            value = html_lib.unescape(double_quoted or single_quoted)
            self.assertIsInstance(json.loads(value), list, value)

    def test_policy_headers(self):
        self.client.force_login(self.user)
        response = self.client.get(reverse('dokumente'))
        policy = response.headers['Content-Security-Policy']
        self.assertIn("script-src 'self' 'nonce-", policy)
        self.assertNotIn('unsafe-inline', policy.split('script-src', 1)[1].split(';', 1)[0])
        self.assertIn("object-src 'none'", policy)
        self.assertIn("frame-ancestors 'none'", policy)
        self.assertIn('report-uri /csp-report/', policy)
        self.assertIn("default-src 'self'", response.headers['Content-Security-Policy-Report-Only'])

    def test_login_page(self):
        self.assert_page_csp_compatible(self.client.get(reverse('login')))

    def test_org_pages(self):
        self.client.force_login(self.user)
        for name in ('index_home', 'org_home', 'dokumente', 'bilder', 'list_aufgaben_table', 'list_ampel',
                     'posts_overview', 'kalender', 'karte', 'settings', 'push_settings', 'copy_links'):
            with self.subTest(page=name):
                response = self.client.get(reverse(name), follow=True)
                self.assert_page_csp_compatible(response)


class CspReportTests(TestCase):
    def post_report(self, body):
        return self.client.post(reverse('csp_report'), data=body, content_type='application/csp-report')

    def test_report_is_logged(self):
        report = {'csp-report': {
            'document-uri': 'https://example.com/page/',
            'violated-directive': 'script-src-elem',
            'blocked-uri': 'inline',
            'line-number': 12,
        }}
        with self.assertLogs('csp', level='WARNING') as logs:
            response = self.post_report(json.dumps(report))
        self.assertEqual(response.status_code, 204)
        self.assertIn('script-src-elem', logs.output[0])

    def test_long_values_are_cut(self):
        report = {'csp-report': {'blocked-uri': 'x' * 5000}}
        with self.assertLogs('csp', level='WARNING') as logs:
            self.post_report(json.dumps(report))
        self.assertLess(len(logs.output[0]), 1500)

    def test_invalid_report(self):
        self.assertEqual(self.post_report('no json').status_code, 400)
        self.assertEqual(self.post_report('[]').status_code, 400)
        self.assertEqual(self.post_report('{"csp-report": "x"}').status_code, 400)

    def test_get_not_allowed(self):
        self.assertEqual(self.client.get(reverse('csp_report')).status_code, 405)


class LinkCardTests(TestCase):
    """Link cards are built from the URL: no favicon or other request to the linked site."""

    def test_known_service(self):
        from Global.templatetags.dokument_filter import link_card
        card = link_card('https://de.wikipedia.org/wiki/Berlin')
        self.assertEqual(card['icon'], 'bi-wikipedia')
        self.assertEqual(card['domain'], 'de.wikipedia.org')
        self.assertEqual(link_card('https://www.youtube.com/watch?v=x')['domain'], 'youtube.com')

    def test_other_domain_gets_stable_initial_and_colour(self):
        from Global.templatetags.dokument_filter import link_card
        card = link_card('https://www.tatsachen-ueber-deutschland.de/de')
        self.assertEqual(card['initial'], 'T')
        self.assertEqual(card['icon'], '')
        self.assertRegex(card['color'], r'^link-card-color-[0-7]$')
        self.assertEqual(card, link_card('https://tatsachen-ueber-deutschland.de/other'))

    def test_pdf_link(self):
        from Global.templatetags.dokument_filter import link_card
        self.assertEqual(link_card('https://example.org/files/plan.PDF')['icon'], 'bi-file-earmark-pdf')

    def test_document_page_loads_nothing_from_the_linked_site(self):
        from Global.models import Dokument2, Ordner2
        with patch('ORG.tasks.send_register_email_task'):
            org = Organisation.objects.create(name='Link org', email='link@example.com')
        user = User.objects.get(customuser__org=org)
        user.person_cluster.dokumente = True
        user.person_cluster.save()
        ordner = Ordner2.objects.create(org=org, ordner_name='Links')
        ordner.typ.add(user.person_cluster)
        Dokument2.objects.create(org=org, ordner=ordner, titel='Fakten', link='https://www.tatsachen-ueber-deutschland.de/de')
        self.client.force_login(user)
        response = self.client.get(reverse('dokumente', args=[ordner.id]))
        self.assertContains(response, 'link-card-badge')
        # The linked site only appears as link target, never as image/style source.
        self.assertNotContains(response, 'tatsachen-ueber-deutschland.de/favicon.ico')
        self.assertNotRegex(response.content.decode(), r'(src=|url\()[\'"]?https://(www\.)?tatsachen-ueber-deutschland')
