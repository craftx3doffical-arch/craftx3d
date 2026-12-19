from django.db.models import Q

from store.models import Order, Review, Enquiry


def manage_sidebar_counts(request):
    """Inject sidebar badge counts for manage portal pages."""
    if not request.path.startswith('/manage/') or not request.session.get('staff_id'):
        return {}
    try:
        return {
            'pending_orders_count': Order.objects.filter(payment_status='paid', status='pending').count(),
            'pending_reviews_count': Review.objects.filter(status=Review.STATUS_PENDING).count(),
            'new_enquiries_count': Enquiry.objects.filter(status='new', enquiry_type='general').count(),
            'new_custom_enquiries_count': Enquiry.objects.filter(status='new', enquiry_type='customization').count(),
        }
    except Exception:
        return {}


def _bell(can, n_ready=0):
    """What the bell lists: only the alerts switched on in Store Settings, and only
    for sections this person can open."""
    from django.urls import reverse
    from store.models import Product, StoreSettings
    from .catalog_views import STOCK_FILTERS
    s = StoreSettings.objects.first() or StoreSettings()
    rows = [(n_ready, f"approved change{'' if n_ready == 1 else 's'} waiting for your OK", reverse('manage:approvals') + '?tab=ready', 'check-circle')]
    if s.new_order_alerts and can.get('orders'):
        n = Order.objects.filter(payment_status='paid', status='pending').count()
        rows.append((n, f"new order{'' if n == 1 else 's'} to start", reverse('manage:orders') + '?status=pending', 'truck'))
    if s.review_notifications and can.get('reviews'):
        n = Review.objects.filter(status=Review.STATUS_PENDING).count()
        rows.append((n, f"review{'' if n == 1 else 's'} to approve", reverse('manage:reviews'), 'star'))
    if s.low_stock_alerts and can.get('inventory'):
        n = Product.objects.filter(STOCK_FILTERS['attention'], is_active=True).count()
        rows.append((n, f"product{'' if n == 1 else 's'} low or out of stock", reverse('manage:inventory'), 'box'))
    rows = [r for r in rows if r[0]]
    return {'rows': rows, 'total': sum(r[0] for r in rows)}


def storefront_tabs(request):
    """Counts for the Storefront tab bar on the home-page editing screens."""
    if not request.path.startswith('/manage/') or not request.session.get('staff_id'):
        return {}
    name = getattr(getattr(request, 'resolver_match', None), 'url_name', '') or ''
    if not any(k in name for k in ('hero_slide', 'deal_section', 'home_product', 'home_tile', 'banner', 'todays_deals')):
        return {}
    try:
        from django.utils import timezone
        from django.db.models import Q
        from store.models import HeroSlide, DealSection, HomeProductPick, HomeTile
        now = timezone.now()
        return {'sf_counts': {
            'hero': HeroSlide.objects.filter(is_active=True).count(),
            'deals': DealSection.objects.filter(is_active=True).filter(Q(ends_at__isnull=True) | Q(ends_at__gt=now)).count(),
            'picks': HomeProductPick.objects.filter(hidden=False, product__is_active=True).exclude(list_name='deals').count(),
            'todays': HomeProductPick.objects.filter(list_name='deals', product__is_active=True).count(),
            'tiles': HomeTile.objects.filter(is_active=True, section=HomeTile.SECTION_PRICE).count(),
        }}
    except Exception:
        return {}


def staff_access(request):
    """`can.<section>` ('', 'view', 'edit', 'full') for the signed-in Seller Hub
    account, plus who they are and when they checked in — drives the sidebar,
    the view-only notice and the check-in chip."""
    if not request.path.startswith('/manage/') or not request.session.get('staff_id'):
        return {}
    try:
        from . import access
        from .middleware import current_staff
        from .models import StaffSession
        staff = current_staff(request)
        if not staff:
            return {}
        can = {key: access.level_for(staff, key) for key in access.SECTION_KEYS}
        can['team'] = 'full' if staff.is_owner else ''
        sid = request.session.get('staff_session_id')
        sess = StaffSession.objects.filter(pk=sid).first() if sid else None
        level = getattr(request, 'staff_level', 'full')
        section = getattr(request, 'staff_section', '')
        from .models import ApprovalRequest
        reqs = ApprovalRequest.objects.all() if staff.is_owner else ApprovalRequest.objects.filter(staff=staff)
        n_wait = reqs.filter(status=ApprovalRequest.PENDING).count()
        n_ready = 0 if staff.is_owner else reqs.filter(status=ApprovalRequest.READY).count()
        match = getattr(request, 'resolver_match', None)
        url_name = (match.url_name if match else '') or ''
        here = []
        if url_name in ('product_edit', 'category_edit'):
            here = list(reqs.filter(status__in=[ApprovalRequest.PENDING, ApprovalRequest.READY], section=section, object_pk=str(match.kwargs.get('pk')))[:5])
        alerts = 0
        if staff.is_owner:
            from .models import SecurityEvent
            alerts = SecurityEvent.objects.filter(seen=False, severity__gte=SecurityEvent.MEDIUM).count()
        return {
            'bell': _bell(can, n_ready),
            'approvals_ready': n_ready,
            'security_alerts': alerts,
            'approvals_waiting': n_wait,
            'approvals_badge': n_wait if staff.is_owner else reqs.filter(Q(seen=False) | Q(status=ApprovalRequest.READY)).count(),
            'approvals_here': here,
            # Saves on this page go to the owner first
            'needs_ok': not staff.is_owner,
            'page_needs_ok': not staff.is_owner and level in ('edit', 'full') and section in ('products', 'categories'),
            'me_staff': staff,
            'can': can,
            'is_owner': staff.is_owner,
            'my_checkin': sess,
            'page_view_only': bool(section) and level == 'view',
            'page_section_label': access.SECTION_LABELS.get(section, ''),
        }
    except Exception:
        return {}
