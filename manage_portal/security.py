"""Records attempts to get into Seller Hub or Django admin without permission.

Everything recorded here was already refused: this only writes down who tried.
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


def _severity(kind, count, post):
    from .models import SecurityEvent as E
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


def record(request, kind, username='', staff=None, section='', detail='', path=None):
    """Write down one refused attempt. Never raises: it must not break a page."""
    try:
        with transaction.atomic():
            _record(request, kind, username, staff, section, detail, path)
    except Exception:
        pass


def _record(request, kind, username, staff, section, detail, path):
    from .middleware import _device, client_ip
    from .models import SecurityEvent
    now = timezone.now()
    ip, username = client_ip(request), (username or '').strip()[:100]
    path = (path if path is not None else request.path)[:255]
    post = request.method == 'POST'
    recent = SecurityEvent.objects.filter(ip_address=ip, last_at__gte=now - REPEAT_WINDOW)
    same = recent.filter(kind=kind, username__iexact=username, staff=staff, method=request.method)
    # Wrong passwords for one username are one story, whatever page they came from; so is one scanner's sweep
    row = (same if kind in (SecurityEvent.PASSWORD, SecurityEvent.LOCKED, SecurityEvent.SCAN) else same.filter(path=path)).first()
    if row is None and recent.filter(first_at__gte=now - REPEAT_WINDOW).count() >= MAX_ROWS_PER_ADDRESS:
        row = recent.filter(kind=kind).first()
    if row:
        extra = {}
        if row.kind == SecurityEvent.SCAN:
            extra['detail'] = _add_page(row.detail, row.path, path)
        SecurityEvent.objects.filter(pk=row.pk).update(
            count=F('count') + 1, last_at=now, seen=False, severity=max(row.severity, _severity(kind, row.count + 1, post)), **extra)
        _auto(ip, kind)
        return
    SecurityEvent.objects.create(
        kind=kind, severity=_severity(kind, 1, post), username=username, staff=staff,
        staff_name=staff.display_name if staff else '', section=section, detail=detail[:255], path=path,
        method=request.method[:8], ip_address=ip, device=_device(request),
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
    kind = attack_kind(path, request.META.get('QUERY_STRING', ''))
    if kind:
        full = path + ('?' + request.META['QUERY_STRING'] if kind == 'inject' and request.META.get('QUERY_STRING') else '')
        record(request, kind, path=full)
        return
    if not path.startswith('/admin/'):
        return
    user = getattr(request, 'user', None)
    if user is not None and user.is_authenticated and user.is_staff:
        return
    if request.method == 'POST' and path == '/admin/login/':
        if response.status_code == 200:       # the form came back: not signed in
            record(request, SecurityEvent.ADMIN, username=request.POST.get('username', ''), detail='Django admin sign-in refused')
    elif path not in ('/admin/', '/admin/login/', '/admin/logout/', '/admin/jsi18n/'):
        record(request, SecurityEvent.NO_LOGIN, detail='Django admin page')
