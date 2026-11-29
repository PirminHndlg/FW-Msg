from django.utils.http import url_has_allowed_host_and_scheme


def safe_redirect_url(request, url):
    """Return ``url`` if it stays on this site, else None.

    For redirect targets taken from the request (``?next=``, Referer):
    rejects other hosts (open redirect) and schemes like ``javascript:``.
    """
    if url and url_has_allowed_host_and_scheme(
        url,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return url
    return None
