from .models import StoreSettings
from django.db.models import Q, F


def cart_count(request):
    count = 0
    cart_items = []
    cart_lines = {}
    cart = None
    available_coupons = []
    try:
        from .models import Cart, Coupon
        from django.utils import timezone
        if request.user.is_authenticated:
            cart = getattr(request.user, 'cart', None)
        else:
            session_key = request.session.session_key
            if session_key:
                cart = Cart.objects.filter(session_key=session_key).first()
        if cart:
            count = cart.item_count
            cart_items = list(cart.items.select_related('product').prefetch_related('product__images').all())
            seen = {}
            for it in cart_items:
                plain = not it.selected_size and not (it.customization_data or {}).get('choices')
                seen.setdefault(it.product_id, []).append([it.pk, it.quantity] if plain else None)
            # Only products in the cart as exactly one plain line get a counter on their card
            cart_lines = {pid: rows[0] for pid, rows in seen.items() if len(rows) == 1 and rows[0]}
        # Active coupons — use Q() to avoid .union() which breaks on SQLite
        now = timezone.now()
        available_coupons = list(
            Coupon.objects.filter(is_active=True, is_secret=False).filter(
                Q(valid_until__isnull=True) | Q(valid_until__gte=now)
            ).filter(
                Q(valid_from__isnull=True) | Q(valid_from__lte=now)      # started
            ).filter(
                Q(max_uses=0) | Q(used_count__lt=F('max_uses'))          # not used up
            ).order_by('code')[:5]
        )
    except Exception:
        pass
    return {
        'cart_count': count,
        'cart_items': cart_items,
        'cart_lines': cart_lines,
        'cart': cart,
        'available_coupons': available_coupons,
    }


def store_settings(request):
    try:
        settings = StoreSettings.objects.first()
    except Exception:
        # Never let a StoreSettings query (e.g. a column added by a migration
        # that hasn't been applied to this DB yet) take down every page on
        # the site — fall back to defaults instead of a 500.
        settings = None
    if not settings:
        settings = StoreSettings()
    return {'store_settings': settings}


def favorites(request):
    favorite_product_ids = set()
    favorite_count = 0
    try:
        if request.user.is_authenticated:
            from .models import Favorite
            favorite_product_ids = set(
                Favorite.objects.filter(user=request.user).values_list('product_id', flat=True)
            )
            favorite_count = len(favorite_product_ids)
    except Exception:
        pass
    return {
        'favorite_product_ids': favorite_product_ids,
        'favorite_count': favorite_count,
    }


def nav_categories(request):
    """Active categories for the mobile nav drawer's category list."""
    try:
        from .models import Category
        categories = list(Category.objects.filter(is_active=True).order_by('display_order', 'name')[:8])
    except Exception:
        categories = []
    return {'nav_categories': categories}


def deliver_to(request):
    """The signed-in customer's default saved address, for the "Deliver to" strip."""
    addr = None
    try:
        if request.user.is_authenticated:
            from .models import SavedAddress
            addr = SavedAddress.objects.filter(user=request.user).only(
                'full_name', 'city', 'pincode', 'is_default').first()
    except Exception:
        addr = None
    return {'deliver_address': addr}


# Used when a field on Seller Hub → Contact Info is left blank (these were the
# values written into the footer before it read Contact Info).
FOOTER_FALLBACK = {
    'email': 'supportcraftx3dstudio@gmail.com',
    'whatsapp': '917708726112',
    'hours': 'Mon–Sat, 9:00 AM – 5:00 PM',
}


def site_contact(request):
    """Footer contact details from Contact Info (Seller Hub), with fallbacks."""
    if request.path.startswith('/manage/'):
        return {}
    return {'site_contact': contact_details()}


def contact_details():
    try:
        from .models import ContactInfo
        info = ContactInfo.objects.first()
    except Exception:
        info = None
    import re
    email = (getattr(info, 'email', '') or '').strip() or FOOTER_FALLBACK['email']
    wa = re.sub(r'\D', '', getattr(info, 'whatsapp_number', '') or '') or FOOTER_FALLBACK['whatsapp']
    hours = (getattr(info, 'business_hours', '') or '').strip() or FOOTER_FALLBACK['hours']
    phone = (getattr(info, 'phone', '') or '').strip()
    if len(wa) == 12 and wa.startswith('91'):
        wa_pretty = '+91 %s %s' % (wa[2:7], wa[7:])
    else:
        wa_pretty = '+' + wa
    return {'email': email, 'whatsapp': wa, 'whatsapp_pretty': wa_pretty,
                             'hours': hours, 'phone': phone}
