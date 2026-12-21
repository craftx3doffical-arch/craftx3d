"""Seller Hub home: what needs doing now, how the store is selling, and who is around."""
from datetime import timedelta

from django.db.models import Count, DecimalField, ExpressionWrapper, F, Q, Sum
from django.db.models.functions import TruncDate
from django.shortcuts import render
from django.utils import timezone

from store.models import Enquiry, Order, OrderItem, Product, Review, SiteVisit

from .decorators import staff_required
from .middleware import current_staff
from .models import StaffActivity, StaffSession
from .order_views import _base_qs, _decorate

PERIODS = [('1', 'Today'), ('7', '7 days'), ('30', '30 days')]


def _sales_qs(start, end):
    return Order.objects.filter(payment_status='paid', created_at__gte=start, created_at__lt=end).exclude(status='cancelled')


def _summary(start, end):
    orders = _sales_qs(start, end)
    n = orders.count()
    sales = float(orders.aggregate(s=Sum('total'))['s'] or 0)
    units = OrderItem.objects.filter(order__in=orders).aggregate(u=Sum('quantity'))['u'] or 0
    visitors = SiteVisit.objects.filter(kind='page', created_at__gte=start, created_at__lt=end).values('visitor_id').distinct().count()
    return {'sales': sales, 'orders': n, 'units': units, 'aov': sales / n if n else 0, 'visitors': visitors,
            'conversion': round(n * 100 / visitors, 1) if visitors else None}


def _delta(cur, prev):
    if not prev:
        return None
    return round((cur - prev) * 100 / prev)


@staff_required
def dashboard(request):
    try:
        from store.views import expire_stale_unpaid_orders
        expire_stale_unpaid_orders(request=None)
    except Exception:
        pass
    period = request.GET.get('d', '7')
    if period not in dict(PERIODS):
        period = '7'
    days = int(period)
    tz = timezone.get_current_timezone()
    now = timezone.now()
    today = timezone.localtime().replace(hour=0, minute=0, second=0, microsecond=0)
    start = today - timedelta(days=days - 1)
    end = today + timedelta(days=1)
    prev_start = start - timedelta(days=days)

    cur = _summary(start, end)
    prev = _summary(prev_start, start)
    any_prev = Order.objects.filter(created_at__lt=start).exists() or SiteVisit.objects.filter(created_at__lt=start).exists()
    for k in ('sales', 'orders', 'units', 'aov', 'visitors'):
        cur[k + '_delta'] = _delta(cur[k], prev[k]) if any_prev else None

    # Day-by-day series (sales, orders, visitors) for the chart
    rows = {}
    for r in _sales_qs(start, end).annotate(d=TruncDate('created_at', tzinfo=tz)).values('d').annotate(n=Count('id'), s=Sum('total')):
        rows.setdefault(r['d'], {}).update(orders=r['n'], sales=float(r['s'] or 0))
    for r in (SiteVisit.objects.filter(kind='page', created_at__gte=start, created_at__lt=end)
              .annotate(d=TruncDate('created_at', tzinfo=tz)).values('d').annotate(n=Count('visitor_id', distinct=True))):
        rows.setdefault(r['d'], {})['visitors'] = r['n']
    span = max(days, 7)   # Today still shows the week for context
    chart_start = today - timedelta(days=span - 1)
    if span > days:
        for r in _sales_qs(chart_start, start).annotate(d=TruncDate('created_at', tzinfo=tz)).values('d').annotate(n=Count('id'), s=Sum('total')):
            rows.setdefault(r['d'], {}).update(orders=r['n'], sales=float(r['s'] or 0))
        for r in (SiteVisit.objects.filter(kind='page', created_at__gte=chart_start, created_at__lt=start)
                  .annotate(d=TruncDate('created_at', tzinfo=tz)).values('d').annotate(n=Count('visitor_id', distinct=True))):
            rows.setdefault(r['d'], {})['visitors'] = r['n']
    series = []
    for i in range(span):
        day = (chart_start + timedelta(days=i)).date()
        d = rows.get(day, {})
        series.append({'label': day.strftime('%a' if span <= 7 else '%d %b'), 'full': day.strftime('%A, %d %b %Y'),
                       'sales': d.get('sales', 0), 'orders': d.get('orders', 0), 'visitors': d.get('visitors', 0)})

    paid = Order.objects.filter(payment_status='paid')
    pipe = dict(paid.filter(status__in=['pending', 'printing', 'shipped']).values_list('status').annotate(n=Count('id')))
    tracked = Product.objects.filter(is_active=True, track_inventory=True)
    out_of_stock = tracked.filter(stock__lte=0)
    low_stock = tracked.filter(stock__gt=0, stock__lte=F('low_stock_threshold'))
    actions = {
        'pending': pipe.get('pending', 0), 'printing': pipe.get('printing', 0), 'shipped': pipe.get('shipped', 0),
        'waiting_long': paid.filter(status='pending', created_at__lt=now - timedelta(hours=48)).count(),
        'out_of_stock': out_of_stock.count(), 'low_stock': low_stock.count(),
        'reviews': Review.objects.filter(status=Review.STATUS_PENDING).count(),
        'enquiries': Enquiry.objects.filter(status=Enquiry.STATUS_NEW, enquiry_type=Enquiry.TYPE_GENERAL).count(),
        'custom': Enquiry.objects.filter(status=Enquiry.STATUS_NEW, enquiry_type=Enquiry.TYPE_CUSTOMIZATION).count(),
        'delivered_today': paid.filter(status='delivered', delivered_at__gte=today).count(),
    }
    # Only count what this person is allowed to open.
    from . import access
    from .middleware import current_staff
    me = current_staff(request)
    keys = {'orders': ('pending', 'printing'), 'inventory': ('out_of_stock',),
            'reviews': ('reviews',), 'enquiries': ('enquiries', 'custom')}
    actions['total'] = sum(actions[k] for sec, ks in keys.items()
                           if me is None or access.level_for(me, sec) for k in ks)

    recent = list(_base_qs(paid.order_by('-created_at'))[:6])
    _decorate(recent)

    top = (OrderItem.objects.filter(order__in=_sales_qs(start, end), product__isnull=False)
           .values('product').annotate(units=Sum('quantity'),
                                       sales=Sum(ExpressionWrapper(F('unit_price') * F('quantity'), output_field=DecimalField())))
           .order_by('-units', '-sales')[:5])
    pmap = Product.objects.in_bulk([t['product'] for t in top])
    top_products = [{'p': pmap[t['product']], 'units': t['units'], 'sales': float(t['sales'] or 0)} for t in top if t['product'] in pmap]
    max_units = max([t['units'] for t in top_products] or [0])

    stock_alerts = list(tracked.filter(stock__lte=F('low_stock_threshold')).prefetch_related('images').order_by('stock', 'name')[:6])

    visits_today = SiteVisit.objects.filter(kind='page', created_at__gte=today)
    viewed_today = (visits_today.filter(product__isnull=False).values('product').annotate(n=Count('id')).order_by('-n').first())
    traffic = {
        'live': SiteVisit.objects.filter(created_at__gte=now - timedelta(minutes=5)).values('visitor_id').distinct().count(),
        'visitors_today': visits_today.values('visitor_id').distinct().count(),
        'views_today': visits_today.count(),
        'top_product': Product.objects.filter(pk=viewed_today['product']).first() if viewed_today else None,
        'top_product_views': viewed_today['n'] if viewed_today else 0,
    }

    me = current_staff(request)
    on_duty, activity = [], []
    if me and me.is_owner:
        on_duty = [s for s in StaffSession.objects.filter(check_out__isnull=True).select_related('staff').order_by('check_in') if s.is_live]
        activity = list(StaffActivity.objects.exclude(action__in=['login', 'logout'])[:6])

    from .interest_views import dashboard_interest
    wanted = dashboard_interest(start) if me is None or access.level_for(me, 'customers') else None

    from .unpaid_views import dashboard_unpaid
    not_paid = dashboard_unpaid(start) if me is None or access.level_for(me, 'orders') else None

    hour = timezone.localtime().hour
    greeting = 'Good morning' if hour < 12 else 'Good afternoon' if hour < 17 else 'Good evening'
    return render(request, 'manage/dashboard.html', {
        'period': period, 'periods': PERIODS, 'cur': cur, 'series': series, 'actions': actions,
        'recent_orders': recent, 'top_products': top_products, 'max_units': max_units,
        'stock_alerts': stock_alerts, 'traffic': traffic, 'on_duty': on_duty, 'activity': activity, 'wanted': wanted, 'not_paid': not_paid,
        'greeting': greeting, 'today': timezone.localtime(),
        'stats': {'total_products': Product.objects.filter(is_active=True).count()},
    })
