from django import template

register = template.Library()

@register.filter
def starts_with(value, arg):
    return value.startswith(arg)

@register.filter
def ends_with(value, arg):
    return value.endswith(arg)

@register.filter
def get_document_name(value):
    if hasattr(value, 'dokument'):
        return value.dokument.name.split('/')[-1]
    return value

@register.filter
def get_short_link(value):
    try:
        from urllib.parse import urlparse
        parsed = urlparse(value)
        return parsed.netloc
    except:
        return value
    
# Known services for link cards: domain (or parent domain) -> (Bootstrap icon,
# label, colour class in link-card.css). Everything else gets a coloured initial.
LINK_CARD_SERVICES = {
    'drive.google.com': ('bi-google', 'Google Drive', 'google'),
    'docs.google.com': ('bi-google', 'Google Docs', 'google'),
    'google.com': ('bi-google', 'Google', 'google'),
    'youtube.com': ('bi-youtube', 'YouTube', 'youtube'),
    'youtu.be': ('bi-youtube', 'YouTube', 'youtube'),
    'github.com': ('bi-github', 'GitHub', 'github'),
    'dropbox.com': ('bi-dropbox', 'Dropbox', 'dropbox'),
    'onedrive.live.com': ('bi-microsoft', 'OneDrive', 'microsoft'),
    '1drv.ms': ('bi-microsoft', 'OneDrive', 'microsoft'),
    'sharepoint.com': ('bi-microsoft', 'SharePoint', 'microsoft'),
    'office.com': ('bi-microsoft', 'Microsoft 365', 'microsoft'),
    'teams.microsoft.com': ('bi-microsoft-teams', 'Microsoft Teams', 'microsoft'),
    'wikipedia.org': ('bi-wikipedia', 'Wikipedia', 'wikipedia'),
    'instagram.com': ('bi-instagram', 'Instagram', 'instagram'),
    'facebook.com': ('bi-facebook', 'Facebook', 'facebook'),
    'linkedin.com': ('bi-linkedin', 'LinkedIn', 'linkedin'),
    'spotify.com': ('bi-spotify', 'Spotify', 'spotify'),
    'vimeo.com': ('bi-vimeo', 'Vimeo', 'vimeo'),
    'chat.whatsapp.com': ('bi-whatsapp', 'WhatsApp', 'whatsapp'),
    't.me': ('bi-telegram', 'Telegram', 'telegram'),
}
# Number of .link-card-color-N classes in link-card.css
LINK_CARD_COLORS = 8


@register.filter
def link_card(value):
    """Data for the link card of an external link (components/link_card.html).

    Built from the URL only: nothing is loaded from the linked site (no
    favicon), so visitors' IP addresses are not sent to third parties and the
    Content Security Policy needs no external image sources.
    """
    from hashlib import md5
    from urllib.parse import urlparse

    try:
        parsed = urlparse(value or '')
        domain = (parsed.hostname or '').lower()
    except ValueError:
        parsed, domain = None, ''
    if domain.startswith('www.'):
        domain = domain[4:]

    card = {'domain': domain or value, 'icon': '', 'label': '', 'initial': '', 'color': ''}
    parts = domain.split('.')
    # The domain itself or one of its parent domains (e.g. de.wikipedia.org -> wikipedia.org)
    for i in range(len(parts) - 1):
        service = LINK_CARD_SERVICES.get('.'.join(parts[i:]))
        if service:
            card['icon'], card['label'], brand = service
            card['color'] = f'link-card-brand-{brand}'
            return card

    if parsed is not None and parsed.path.lower().endswith('.pdf'):
        card['icon'], card['label'], card['color'] = 'bi-file-earmark-pdf', 'PDF', 'link-card-brand-pdf'
        return card

    # Same domain, same colour: derived from the domain, not random.
    index = int(md5(domain.encode(), usedforsecurity=False).hexdigest()[:8], 16) % LINK_CARD_COLORS
    card['color'] = f'link-card-color-{index}'
    card['initial'] = next((char.upper() for char in domain if char.isalnum()), '?')
    return card