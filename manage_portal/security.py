"""Records attempts to get into Seller Hub or Django admin without permission.

Most of what is recorded was refused; `outcome` keeps what the site really answered, and
opening the Django admin (the database) is recorded too, so the owner can tell the two apart.
Passwords are never stored. Repeats within an hour add to one row's count, so a
script hammering the site cannot fill the database. A scanner trying many pages in
an hour is one row too: the pages it tried are listed on that row."""
import random
import re
from datetime import timedelta
from urllib.parse import unquote_plus

from django.db import transaction
from django.db.models import F
from django.utils import timezone

REPEAT_WINDOW = timedelta(hours=1)
MAX_ROWS_PER_ADDRESS = 40       # new rows per address per hour; after that, counts only
KEEP_DAYS = 180

# Text used to attack a database or page, never needed by a real shopper
_INJECT = re.compile(
    r"union\s+(all\s+)?select\b|information_schema|sqlite_master|'\s*(or|and)\s+'?\w+'?\s*=\s*'?\w|;\s*drop\s+table|"
    r"\b(sleep|benchmark|pg_sleep)\s*\(\s*\d|waitfor\s+delay|<script\b|\.\./\.\./|/etc/passwd", re.I)
# Files and admin pages of other software that scanners look for
_SCAN = re.compile(
    r"/\.(env|git|aws|ssh|svn|htpasswd)\b|\.(sql|sqlite3?|bak)(\.gz|\.zip)?$|/(wp-login|wp-admin|xmlrpc|phpmyadmin|pma|adminer)\b|"
    r"\.php\d?$|/(backup|dump|database|db)\.(zip|tar|gz|tgz|rar|7z)$", re.I)


def attack_kind(path, query=''):
    """'inject', 'scan' or '' for a requested address."""
    text = unquote_plus(f'{path}?{query}' if query else path)[:2000]
    if _INJECT.search(text):
        return 'inject'
    return 'scan' if _SCAN.search(unquote_plus(path)[:500]) else ''


def _outcome(kind, status):
    from .models import SecurityEvent as E
    if kind in (E.OPENED, E.AFTER):
        return E.WENT_IN
    if status is None:
        return '' if kind in (E.SCAN, E.INJECT) else E.REFUSED
    if status >= 500:
        return E.FAILED
    # An attack typed into a normal page still gets that page; the text itself is never run
    return E.WENT_IN if 200 <= status < 300 and kind != E.INJECT else E.REFUSED


def _familiar(ip):
    """An address the team signed in from, or one the owner said was theirs."""
    from .blocking import team_addresses
    from .models import SecurityEvent as E
    return ip in team_addresses() or E.objects.filter(ip_address=ip, kind=E.OPENED, confirmed=True).exists()


def _severity(kind, count, post, outcome='', ip=''):
    from .models import SecurityEvent as E
    if kind == E.OPENED:
        return E.LOW if _familiar(ip) else E.HIGH
    if outcome == E.FAILED or (outcome == E.WENT_IN and kind != E.AFTER):
        return E.HIGH
    if kind in (E.LOCKED, E.INJECT):
        return E.HIGH
    if kind in (E.PASSWORD, E.ADMIN):
        return E.HIGH if count >= 5 else E.MEDIUM
    if kind in (E.SCAN, E.AFTER):
        return E.MEDIUM
    if kind == E.ACCESS and post:
        return E.MEDIUM
    return E.MEDIUM if count >= 20 else E.LOW


PAGES_MORE = ' …'


def _add_page(detail, first, path):
    """The other pages a scanner tried, space-separated, kept within the field's 255 characters."""
    pages = detail.split(' ') if detail else []
    if path == first or path in pages or detail.endswith(PAGES_MORE):
        return detail
    out = ' '.join(pages + [path])
    return out if len(out) <= 250 else (detail + PAGES_MORE)[:255]


def record(request, kind, username='', staff=None, section='', detail='', path=None, status=None, method=None):
    """Write down one attempt, with the status code the site answered if known. Never raises: it must not break a page."""
    try:
        with transaction.atomic():
            _record(request, kind, username, staff, section, detail, path, status, method or request.method)
    except Exception:
        pass


def _record(request, kind, username, staff, section, detail, path, status, method):
    from .middleware import _device, client_ip
    from .models import SecurityEvent
    now = timezone.now()
    ip, username = client_ip(request), (username or '').strip()[:100]
    path = (path if path is not None else request.path)[:255]
    post = method == 'POST'
    outcome = _outcome(kind, status)
    recent = SecurityEvent.objects.filter(ip_address=ip, last_at__gte=now - REPEAT_WINDOW)
    same = recent.filter(kind=kind, username__iexact=username, staff=staff)
    if kind != SecurityEvent.OPENED:
        same = same.filter(method=method)
    if kind in (SecurityEvent.SCAN, SecurityEvent.NO_LOGIN):
        same = same.filter(outcome=outcome)       # a page that did open is never hidden inside a refused sweep
    # Wrong passwords for one username are one story, whatever page they came from; so is one scanner's sweep
    row = (same if kind in (SecurityEvent.PASSWORD, SecurityEvent.LOCKED, SecurityEvent.SCAN, SecurityEvent.OPENED) else same.filter(path=path)).first()
    if row is None and recent.filter(first_at__gte=now - REPEAT_WINDOW).count() >= MAX_ROWS_PER_ADDRESS:
        row = recent.filter(kind=kind, outcome=outcome).first()
    if row:
        extra = {}
        if row.kind in (SecurityEvent.SCAN, SecurityEvent.OPENED):
            extra['detail'] = _add_page(row.detail, row.path, path)
        if row.kind == SecurityEvent.OPENED:
            if post:
                extra['method'] = 'POST'
            severity = row.severity               # decided once; the owner's “This was me” stays
        else:
            severity = max(row.severity, _severity(kind, row.count + 1, post, outcome))
            if outcome == SecurityEvent.FAILED:
                extra['outcome'] = outcome
        SecurityEvent.objects.filter(pk=row.pk).update(count=F('count') + 1, last_at=now, seen=False, severity=severity, **extra)
        _auto(ip, kind)
        return
    SecurityEvent.objects.create(
        kind=kind, severity=_severity(kind, 1, post, outcome, ip), outcome=outcome, username=username, staff=staff,
        staff_name=staff.display_name if staff else '', section=section, detail=detail[:255], path=path,
        method=method[:8], ip_address=ip, device=_device(request),
        user_agent=request.META.get('HTTP_USER_AGENT', '')[:400], first_at=now, last_at=now)
    _auto(ip, kind)
    if random.random() < 0.02:
        SecurityEvent.objects.filter(last_at__lt=now - timedelta(days=KEEP_DAYS)).delete()


def _auto(ip, kind):
    from .models import SecurityEvent
    if kind in (SecurityEvent.SCAN, SecurityEvent.INJECT):
        from .blocking import maybe_auto_block
        maybe_auto_block(ip, dict(SecurityEvent.KIND_CHOICES)[kind])


def watch(request, response):
    """Middleware hook for everything outside /manage/: Django admin and known attacks."""
    from .models import SecurityEvent
    path = request.path
    if path.startswith('/admin/'):
        user = getattr(request, 'user', None)
        if user is not None and user.is_authenticated and user.is_staff:
            _admin_used(request, response, user)
            return
    kind = attack_kind(path, request.META.get('QUERY_STRING', ''))
    if kind:
        full = path + ('?' + request.META['QUERY_STRING'] if kind == 'inject' and request.META.get('QUERY_STRING') else '')
        record(request, kind, path=full, status=response.status_code)
        return
    if not path.startswith('/admin/'):
        return
    if request.method == 'POST' and path == '/admin/login/':
        if response.status_code == 200:       # the form came back: not signed in
            record(request, SecurityEvent.ADMIN, username=request.POST.get('username', ''), detail='Django admin sign-in refused')
    elif path not in ('/admin/', '/admin/login/', '/admin/logout/', '/admin/jsi18n/'):
        record(request, SecurityEvent.NO_LOGIN, detail='Django admin page', status=response.status_code)


def _admin_used(request, response, user):
    """Someone is signed in to Django admin: one record per person, address and hour."""
    from .models import SecurityEvent
    path, status = request.path, response.status_code
    if path in ('/admin/logout/', '/admin/jsi18n/'):
        return
    saved = request.method == 'POST' and status == 302 and path != '/admin/login/'
    signed_in = request.method == 'POST' and status == 302 and path == '/admin/login/'
    if status == 200 or saved or signed_in:
        record(request, SecurityEvent.OPENED, username=user.get_username(), method='POST' if saved else 'GET')
