"""Protection shared by the shop, Seller Hub and Django admin: the visitor's real
address, sign-in lockouts, picture checks and the safety headers on every page."""
import hashlib
import logging
import os

from django.core.cache import cache
from django.db.utils import DataError
from django.http import HttpResponse, HttpResponseBadRequest, JsonResponse
from django.shortcuts import redirect
from django.template.loader import render_to_string
from django.urls import reverse

logger = logging.getLogger(__name__)


def client_ip(request):
    """The visitor's address. X-Forwarded-For can be typed in by anyone, so it is
    only read on Render, and then only the last part, which Render itself adds."""
    meta = request.META
    if os.environ.get('RENDER'):
        ip = (meta.get('HTTP_CF_CONNECTING_IP') or meta.get('HTTP_X_FORWARDED_FOR', '').split(',')[-1]).strip()
        if ip:
            return ip[:45]
    return (meta.get('REMOTE_ADDR') or 'anon')[:45]


# ─── Counting tries ──────────────────────────────────────────────────────────
def _key(*parts):
    return 'guard:' + hashlib.sha256('|'.join(str(p).lower() for p in parts).encode('utf-8', 'replace')).hexdigest()


def tries(*parts):
    return cache.get(_key(*parts), 0)


def add_try(seconds, *parts):
    key = _key(*parts)
    if not cache.add(key, 1, seconds):
        try:
            cache.incr(key)
        except ValueError:      # ran out between the two lines
            cache.set(key, 1, seconds)


class SignInLimit:
    """Stops password guessing. Wrong passwords are counted three ways, so that
    guessing one account, trying one password on many accounts, and guessing from
    many addresses are all stopped, while a stranger's wrong guesses elsewhere do
    not lock the real person out."""
    SECONDS = 900

    def __init__(self, request, where, name, per_person=5, per_address=20, per_name=50):
        ip = client_ip(request)
        self.limits = [((where, 'person', ip, name), per_person), ((where, 'address', ip), per_address), ((where, 'name', name), per_name)]

    def blocked(self):
        return any(tries(*parts) >= most for parts, most in self.limits)

    def wrong(self):
        for parts, _ in self.limits:
            add_try(self.SECONDS, *parts)

    def count(self):
        return tries(*self.limits[0][0])

    def right(self):
        cache.delete(_key(*self.limits[0][0]))


# ─── Pictures ────────────────────────────────────────────────────────────────
PICTURES = ('JPEG', 'PNG', 'WEBP', 'GIF')
_HEIC = (b'heic', b'heix', b'hevc', b'heim', b'heis', b'hevm', b'hevs', b'mif1', b'msf1')


def is_real_image(f):
    """True when the file's contents, not just its name, are a picture."""
    from PIL import Image
    try:
        f.seek(0)
        head = f.read(16)
        f.seek(0)
        if head[4:8] == b'ftyp':        # iPhone photos, which Pillow can't open
            return head[8:12] in _HEIC
        with Image.open(f, formats=PICTURES) as img:
            kind = img.format
            img.verify()
        return kind in PICTURES or kind == 'MPO'        # MPO: a JPEG from some phones
    except Exception:
        return False
    finally:
        try:
            f.seek(0)
        except Exception:
            pass


# ─── Every request ───────────────────────────────────────────────────────────
PRIVATE = ('/manage/', '/admin/', '/accounts/', '/account/', '/addresses/', '/my-orders/', '/order-placed/', '/payment/', '/checkout/')
# Scripts stay as they are (the pages use inline ones); this blocks plug-ins, changing
# where links point, and showing the site inside another one.
CSP = "object-src 'none'; base-uri 'self'; frame-ancestors 'none'"
PERMISSIONS = 'camera=(), microphone=(), geolocation=()'


def _refuse(request):
    return HttpResponseBadRequest(render_to_string('400.html'))


class GuardMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        # A zero byte is never real text, and makes the database fail
        from manage_portal import blocking
        ip = client_ip(request)
        if '\x00' in request.path or '%00' in request.META.get('QUERY_STRING', ''):
            response = _refuse(request)
        elif blocking.is_blocked(ip) and not request.path.startswith(blocking.NEVER):
            response = blocking.refuse(request, ip)        # Seller Hub → Security → Blocked addresses
        elif request.method == 'POST' and request.path == '/admin/login/':
            response = self._admin_sign_in(request)
        else:
            response = self.get_response(request)
        response.headers.setdefault('Content-Security-Policy', CSP)
        response.headers.setdefault('Permissions-Policy', PERMISSIONS)
        if request.path.startswith(PRIVATE) and 'Cache-Control' not in response.headers:
            response.headers['Cache-Control'] = 'no-store, private'     # not kept for the next person on this computer
        return response

    def process_view(self, request, view, args, kwargs):
        if request.method == 'POST' and request.content_type in ('application/x-www-form-urlencoded', 'multipart/form-data') \
                and any('\x00' in v for vals in request.POST.lists() for v in vals[1]):
            return _refuse(request)
        return self._blocked_customer(request)

    def _blocked_customer(self, request):
        """Seller Hub → Customers → Block: they are signed out, and can't sign in or order.
        Payment pages still answer, so money already paid is never lost track of."""
        if request.path.startswith(('/manage/', '/admin/', '/payment/', '/static/', '/media/')):
            return None
        user = getattr(request, 'user', None)
        if user is None or not user.is_authenticated or user.is_staff:
            return None
        from store.models import UserProfile
        if not UserProfile.objects.filter(user=user, is_blocked=True).exists():
            return None
        from django.contrib import messages
        from django.contrib.auth import logout
        logout(request)
        messages.error(request, 'This account has been blocked by the store. Please contact us if you think this is a mistake.')
        login_url = reverse('store:login')
        if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
            return JsonResponse({'success': False, 'need_login': True, 'redirect': login_url,
                                 'message': 'This account has been blocked.'}, status=401)
        return redirect(login_url)

    def process_exception(self, request, exc):
        """Numbers far too big for the database, typed into an address or form."""
        if isinstance(exc, (OverflowError, DataError)):
            logger.warning('Refused a value the database cannot hold: %s (%s)', request.path, exc)
            return _refuse(request)

    def _admin_sign_in(self, request):
        from manage_portal import security
        limit = SignInLimit(request, 'admin', request.POST.get('username', '').strip())
        if limit.blocked():
            security.record(request, 'locked', username=request.POST.get('username', ''), detail='Django admin: too many wrong passwords')
            return HttpResponse(render_to_string('admin_locked.html'), status=429)
        response = self.get_response(request)
        if response.status_code == 200:         # the form came back: not signed in
            limit.wrong()
        elif response.status_code == 302:
            limit.right()
        return response
