import json
import logging

from django.contrib import messages
from django.contrib.auth import logout
from django.http import HttpResponse, HttpResponseRedirect
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

csp_logger = logging.getLogger('csp')

# Fields of a CSP violation report that are logged, each cut to this length.
CSP_REPORT_FIELDS = ('document-uri', 'violated-directive', 'effective-directive', 'blocked-uri', 'source-file', 'line-number')
CSP_REPORT_MAX_LENGTH = 300


def logout_view(request):
    logout(request)
    messages.success(request, 'You have been logged out.')
    return HttpResponseRedirect('/')


@csrf_exempt  # Browsers send the reports without session or CSRF token.
@require_POST
def csp_report(request):
    """Log Content Security Policy violations (report-uri in SECURE_CSP*).

    Only logs: changes nothing, so it is open to everyone. The values come from
    the browser and are cut to a fixed length.
    """
    try:
        report = json.loads(request.body).get('csp-report')
    except (ValueError, AttributeError):
        return HttpResponse(status=400)
    if not isinstance(report, dict):
        return HttpResponse(status=400)
    fields = {key: str(report.get(key, ''))[:CSP_REPORT_MAX_LENGTH] for key in CSP_REPORT_FIELDS}
    csp_logger.warning('CSP violation: %s', json.dumps(fields, ensure_ascii=False))
    return HttpResponse(status=204)
