"""Storefront visit tracking for Seller Hub's Visitors & insights page.

Records one SiteVisit per storefront page a person opens, plus one per
successful add-to-cart. A visitor is an anonymous random id kept in a
first-party cookie (cx_vid); no IP address is stored. Not recorded:
bots and link previews, Seller Hub staff, Django admin users, prefetches,
AJAX calls, errors, and browsers that send Do Not Track or Global Privacy
Control."""
import random
import re
import secrets
from datetime import timedelta
from urllib.parse import urlparse

from django.utils import timezone

COOKIE = 'cx_vid'
COOKIE_AGE = 60 * 60 * 24 * 365
KEEP_DAYS = 400

_BOT = re.compile(r'bot|crawl|spider|slurp|preview|facebookexternalhit|whatsapp/|telegram|discord|curl|wget|'
                  r'python-|httpx|axios|headless|lighthouse|pingdom|uptime|monitor|scrapy|okhttp', re.I)
_SKIP_PREFIXES = ('/manage/', '/admin/', '/static/', '/media/', '/api/', '/razorpay/', '/favicon', '/robots',
                  '/sitemap', '/cart/drawer/', '/cart/update/', '/cart/coupon', '/cart/remove-coupon',
                  '/cart/save-notes', '/cart/gift-wrap', '/favorites/toggle/', '/reviews/', '/__')
_SOURCES = [
    ('google.', 'Google'), ('bing.', 'Bing'), ('yahoo.', 'Yahoo'), ('duckduckgo.', 'DuckDuckGo'),
    ('instagram.', 'Instagram'), ('facebook.', 'Facebook'), ('fb.', 'Facebook'), ('whatsapp.', 'WhatsApp'),
    ('wa.me', 'WhatsApp'), ('youtube.', 'YouTube'), ('youtu.be', 'YouTube'), ('t.co', 'X (Twitter)'),
    ('twitter.', 'X (Twitter)'), ('x.com', 'X (Twitter)'), ('linkedin.', 'LinkedIn'), ('pinterest.', 'Pinterest'),
    ('reddit.', 'Reddit'), ('telegram.', 'Telegram'),
]


def _device(ua):
    if re.search(r'iPad|Tablet|(Android(?!.*Mobile))', ua):
        return 'tablet'
    if re.search(r'Mobi|iPhone|Android', ua):
        return 'mobile'
    return 'desktop'


def _source(request):
    utm = (request.GET.get('utm_source') or '').strip().lower()[:40]
    ref = request.META.get('HTTP_REFERER', '')
    host = urlparse(ref).hostname or '' if ref else ''
    if host and host == request.get_host().split(':')[0]:
        return 'internal'
    probe = utm or host
    if not probe:
        return 'Direct'
    for key, name in _SOURCES:
        if key in probe:
            return name
    return (utm.title() if utm else host.replace('www.', ''))[:40]


def _page_type(url_name, request):
    if url_name == 'home':
        return 'home'
    if url_name == 'product_detail':
        return 'product'
    if url_name in ('products', 'categories'):
        return 'search' if request.GET.get('q') else 'listing'
    if url_name == 'cart':
        return 'cart'
    if url_name in ('checkout', 'payment', 'manage_addresses', 'add_address', 'edit_address', 'order_placed'):
        return 'checkout'
    if url_name in ('account', 'profile', 'my_orders', 'order_detail', 'my_favorites', 'login', 'register'):
        return 'account'
    return 'other'


class VisitTrackingMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        try:
            self._track(request, response)
        except Exception:
            pass   # tracking must never break a page
        return response

    def _skip(self, request):
        path = request.path
        if path.startswith(_SKIP_PREFIXES):
            return True
        m = request.META
        ua = m.get('HTTP_USER_AGENT', '')
        if not ua or _BOT.search(ua):
            return True
        if m.get('HTTP_DNT') == '1' or m.get('HTTP_SEC_GPC') == '1':
            return True
        if m.get('HTTP_SEC_PURPOSE', '').startswith('prefetch') or m.get('HTTP_PURPOSE') == 'prefetch':
            return True
        if hasattr(request, 'session') and request.session.get('staff_logged_in'):
            return True
        user = getattr(request, 'user', None)
        if user is not None and user.is_authenticated and (user.is_staff or user.is_superuser):
            return True
        return False

    def _track(self, request, response):
        match = getattr(request, 'resolver_match', None)
        if not match or match.namespace != 'store':
            return
        url_name = match.url_name or ''
        is_cart_add = request.method == 'POST' and url_name == 'add_to_cart'
        if is_cart_add:
            if response.status_code >= 400:
                return
            if 'json' in response.get('Content-Type', '') and b'"success": true' not in response.content \
                    and b'"success":true' not in response.content:
                return
        else:
            if request.method != 'GET' or response.status_code != 200:
                return
            if 'text/html' not in response.get('Content-Type', ''):
                return
            if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
                return
        if self._skip(request):
            return

        from .models import Category, Product, SiteVisit
        vid = request.COOKIES.get(COOKIE, '')
        new = not (len(vid) == 32 and vid.isalnum())
        if new:
            vid = secrets.token_hex(16)
        user = request.user if getattr(request, 'user', None) is not None and request.user.is_authenticated else None
        product = category = None
        kw = match.kwargs or {}
        if url_name == 'product_detail' and kw.get('slug'):
            product = Product.objects.filter(slug=kw['slug']).only('id', 'category_id').first()
        elif is_cart_add and kw.get('product_id'):
            product = Product.objects.filter(pk=kw['product_id']).only('id', 'category_id').first()
        if product is not None:
            category = product.category_id
        elif url_name == 'products':
            slugs = [c for c in request.GET.getlist('category') if c]
            if len(slugs) == 1:
                category = Category.objects.filter(slug=slugs[0]).values_list('id', flat=True).first()
        SiteVisit.objects.create(
            visitor_id=vid, user=user,
            kind=SiteVisit.KIND_CART if is_cart_add else SiteVisit.KIND_PAGE,
            # A Buy Now click is logged as 'checkout', so it isn't mistaken for a real cart
            page_type=('checkout' if request.POST.get('buy_now') == '1' else 'product') if is_cart_add else _page_type(url_name, request),
            path=request.path[:255], product=product, category_id=category,
            search_term=(request.GET.get('q') or '').strip()[:100] if url_name in ('products', 'categories') else '',
            source='' if is_cart_add else _source(request),
            device=_device(request.META.get('HTTP_USER_AGENT', '')),
            is_new_visitor=new and not is_cart_add,
        )
        if new:
            response.set_cookie(COOKIE, vid, max_age=COOKIE_AGE, httponly=True, samesite='Lax',
                                secure=request.is_secure())
        if random.random() < 0.002:
            SiteVisit.objects.filter(created_at__lt=timezone.now() - timedelta(days=KEEP_DAYS)).delete()
