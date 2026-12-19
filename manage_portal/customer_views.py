"""Seller Hub: Customers list, one customer's profile, and Visitors & insights."""
from datetime import timedelta

from django.contrib.auth.models import User
from django.core.paginator import Paginator
from django.db.models import (Count, DateTimeField, DecimalField, ExpressionWrapper, F, IntegerField, Max, Min, OuterRef, Q,
                              Subquery, Sum, Value)
from django.db.models.functions import Coalesce
from django.db.models.functions import ExtractHour, ExtractWeekDay, TruncDate, TruncHour
from django.shortcuts import get_object_or_404, render
from django.utils import timezone

from store.models import Favorite, Order, OrderItem, Product, Review, SiteVisit, UserProfile

from .decorators import staff_required

def _sub(qs, field, default=None):
    sq = Subquery(qs[:1] if not qs.query.is_sliced else qs, output_field=field)
    return Coalesce(sq, Value(default), output_field=field) if default is not None else sq


def _money(v):
    return float(v or 0)


# ─── CUSTOMERS ───────────────────────────────────────────────────────────────
@staff_required
def customers_list(request):
    q = request.GET.get('q', '').strip()
    seg = request.GET.get('seg', '')
    sort = request.GET.get('sort', 'new')
    users = (User.objects.filter(is_staff=False, is_superuser=False).select_related('profile')
             .annotate(n_orders=_sub(Order.objects.filter(user=OuterRef('pk'), payment_status='paid').values('user')
                                      .annotate(v=Count('id')).values('v'), IntegerField(), 0),
                       spent=_sub(Order.objects.filter(user=OuterRef('pk'), payment_status='paid').exclude(status='cancelled')
                                  .values('user').annotate(v=Sum('total')).values('v'), DecimalField()),
                       last_order=_sub(Order.objects.filter(user=OuterRef('pk'), payment_status='paid')
                                       .order_by('-created_at').values('created_at')[:1], DateTimeField()),
                       last_seen=_sub(SiteVisit.objects.filter(user=OuterRef('pk')).order_by('-created_at')
                                      .values('created_at')[:1], DateTimeField())))
    now = timezone.now()
    month_start = timezone.localtime().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    base = users
    if q:
        users = users.filter(Q(first_name__icontains=q) | Q(last_name__icontains=q) | Q(email__icontains=q)
                             | Q(username__icontains=q) | Q(profile__phone__icontains=q) | Q(profile__city__icontains=q))
    if seg == 'buyers':
        users = users.filter(n_orders__gte=1)
    elif seg == 'repeat':
        users = users.filter(n_orders__gte=2)
    elif seg == 'none':
        users = users.filter(n_orders=0)
    elif seg == 'new':
        users = users.filter(date_joined__gte=now - timedelta(days=30))
    elif seg == 'blocked':
        users = users.filter(profile__is_blocked=True)
    order = {'new': '-date_joined', 'old': 'date_joined', 'spent': '-spent', 'orders': '-n_orders', 'seen': '-last_seen'}
    key = order.get(sort, '-date_joined')
    field = key.lstrip('-')
    users = users.order_by(F(field).desc(nulls_last=True) if key.startswith('-') else F(field).asc(nulls_last=True), '-date_joined')
    page = Paginator(users, 25).get_page(request.GET.get('page'))
    all_users = User.objects.filter(is_staff=False, is_superuser=False)
    buyers = base.filter(n_orders__gte=1).count()
    repeat = base.filter(n_orders__gte=2).count()
    paid = Order.objects.filter(payment_status='paid', user__isnull=False)
    revenue = paid.aggregate(s=Sum('total'))['s'] or 0
    params = request.GET.copy()
    params.pop('page', None)
    return render(request, 'manage/customers.html', {
        'page': page, 'customers': page.object_list, 'search': q, 'seg': seg, 'sort': sort, 'qs': params.urlencode(),
        'kpi': {
            'total': all_users.count(),
            'new_month': all_users.filter(date_joined__gte=month_start).count(),
            'buyers': buyers, 'repeat': repeat,
            'repeat_rate': round(repeat * 100 / buyers) if buyers else None,
            'aov': (revenue / paid.count()) if paid.count() else None,
            'blocked': UserProfile.objects.filter(is_blocked=True, user__is_staff=False).count(),
            'active_7': SiteVisit.objects.filter(user__isnull=False, created_at__gte=now - timedelta(days=7))
                                         .values('user').distinct().count(),
        },
        'segs': [('', 'All'), ('buyers', 'Buyers'), ('repeat', 'Repeat buyers'), ('none', 'No orders yet'),
                 ('new', 'Joined in 30 days'), ('blocked', 'Blocked')],
    })


@staff_required
def customer_detail(request, pk):
    u = get_object_or_404(User.objects.select_related('profile'), pk=pk, is_staff=False)
    orders = list(u.orders.filter(payment_status='paid').prefetch_related('items').order_by('-created_at'))
    spent = sum(o.total for o in orders if o.status != 'cancelled')
    items = (OrderItem.objects.filter(order__user=u, order__payment_status='paid').exclude(order__status='cancelled')
             .values('product_id', 'product_name').annotate(units=Sum('quantity')).order_by('-units')[:6])
    visits = SiteVisit.objects.filter(user=u)
    viewed = (visits.filter(kind='page', product__isnull=False).values('product').annotate(n=Count('id'), last=Max('created_at'))
              .order_by('-last')[:12])
    vprods = {p.pk: p for p in Product.objects.filter(pk__in=[v['product'] for v in viewed]).prefetch_related('images')}
    viewed = [dict(v, p=vprods.get(v['product'])) for v in viewed if vprods.get(v['product'])]
    cart = getattr(u, 'cart', None)
    cart_items = list(cart.items.select_related('product')) if cart else []
    favs = list(Favorite.objects.filter(user=u).select_related('product').order_by('-created_at')[:12])
    reviews = list(Review.objects.filter(user=u).select_related('product').order_by('-created_at')[:10])
    last = visits.order_by('-created_at').first()
    sessions_days = visits.annotate(d=TruncDate('created_at')).values('d').distinct().count()
    return render(request, 'manage/customer_detail.html', {
        'c': u, 'profile': getattr(u, 'profile', None), 'orders': orders, 'spent': spent,
        'aov': (spent / len([o for o in orders if o.status != 'cancelled'])) if any(o.status != 'cancelled' for o in orders) else None,
        'top_items': items, 'viewed': viewed, 'cart_items': cart_items, 'favs': favs, 'reviews': reviews,
        'addresses': list(u.saved_addresses.all()[:4]), 'last_visit': last, 'visit_days': sessions_days,
        'page_views': visits.filter(kind='page').count(),
        'device': visits.values('device').annotate(n=Count('id')).order_by('-n').first(),
    })


# ─── VISITORS & INSIGHTS ─────────────────────────────────────────────────────
PERIODS = [('1', 'Today'), ('7', '7 days'), ('30', '30 days'), ('90', '90 days')]
DAY_NAMES = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']
DEVICE_LABELS = {'mobile': 'Mobile', 'desktop': 'Computer', 'tablet': 'Tablet'}
PAGE_LABELS = {'home': 'Home', 'product': 'Products', 'listing': 'Shop', 'search': 'Search', 'cart': 'Cart',
               'checkout': 'Checkout', 'account': 'Account', 'other': 'Other'}


def _hour_label(h):
    return f'{(h % 12) or 12} {"AM" if h < 12 else "PM"}'


@staff_required
def insights(request):
    period = request.GET.get('d', '30')
    if period not in dict(PERIODS):
        period = '30'
    days = int(period)
    tz = timezone.get_current_timezone()
    now = timezone.localtime()
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    start = today - timedelta(days=days - 1)
    prev_start = start - timedelta(days=days)

    allv = SiteVisit.objects.filter(created_at__gte=start)
    pv = allv.filter(kind='page')
    carts = allv.filter(kind='cart')
    paid = Order.objects.filter(payment_status='paid', created_at__gte=start)

    def summary(qs_pages, qs_cart, qs_orders):
        visitors = qs_pages.values('visitor_id').distinct().count()
        n_orders = qs_orders.count()
        return {
            'visitors': visitors, 'views': qs_pages.count(),
            'product_views': qs_pages.filter(product__isnull=False).count(),
            'carts': qs_cart.count(), 'orders': n_orders,
            'revenue': _money(qs_orders.aggregate(s=Sum('total'))['s']),
            'conversion': round(n_orders * 100 / visitors, 1) if visitors else None,
        }
    cur = summary(pv, carts, paid)
    prev_v = SiteVisit.objects.filter(created_at__gte=prev_start, created_at__lt=start)
    prev = summary(prev_v.filter(kind='page'), prev_v.filter(kind='cart'),
                   Order.objects.filter(payment_status='paid', created_at__gte=prev_start, created_at__lt=start))
    has_prev = prev_v.exists()
    for k in ('visitors', 'views', 'product_views', 'carts', 'orders'):
        cur[k + '_delta'] = (round((cur[k] - prev[k]) * 100 / prev[k]) if prev[k] else None) if has_prev else None
    cur['new_visitors'] = pv.filter(is_new_visitor=True).values('visitor_id').distinct().count()
    cur['returning'] = max(cur['visitors'] - cur['new_visitors'], 0)
    cur['signed_in'] = pv.filter(user__isnull=False).values('visitor_id').distinct().count()
    cur['guests'] = pv.exclude(visitor_id__in=allv.filter(user__isnull=False).values('visitor_id')).values('visitor_id').distinct().count()
    cur['pages_per_visitor'] = round(cur['views'] / cur['visitors'], 1) if cur['visitors'] else None
    live = SiteVisit.objects.filter(created_at__gte=timezone.now() - timedelta(minutes=5)).values('visitor_id').distinct().count()

    # Trend: per day (or per hour for Today), every measure for the tooltip and table
    hourly = days == 1
    trunc = TruncHour('created_at', tzinfo=tz) if hourly else TruncDate('created_at', tzinfo=tz)
    rows = {}
    def key_of(v):
        return timezone.localtime(v).hour if hourly else v
    for r in pv.annotate(t=trunc).values('t').annotate(visitors=Count('visitor_id', distinct=True), views=Count('id'),
                                                      product_views=Count('product')):
        rows.setdefault(key_of(r['t']), {}).update(visitors=r['visitors'], views=r['views'], product_views=r['product_views'])
    for r in carts.annotate(t=trunc).values('t').annotate(n=Count('id')):
        rows.setdefault(key_of(r['t']), {})['carts'] = r['n']
    for r in paid.annotate(t=trunc).values('t').annotate(n=Count('id'), s=Sum('total')):
        rows.setdefault(key_of(r['t']), {}).update(orders=r['n'], revenue=_money(r['s']))
    series = []
    if hourly:
        for h in range(now.hour + 1):
            d = rows.get(h, {})
            series.append({'label': _hour_label(h), 'full': f'Today, {_hour_label(h)} – {_hour_label((h + 1) % 24)}', **_fill(d)})
    else:
        for i in range(days):
            day = (start + timedelta(days=i)).date()
            d = rows.get(day, {})
            series.append({'label': day.strftime('%d %b'), 'full': day.strftime('%A, %d %b %Y'), **_fill(d)})

    # Peak times: weekday × hour of page views (always over the chosen period)
    heat = [[0] * 24 for _ in range(7)]
    for r in pv.annotate(wd=ExtractWeekDay('created_at', tzinfo=tz), h=ExtractHour('created_at', tzinfo=tz)).values('wd', 'h').annotate(n=Count('id')):
        heat[(r['wd'] + 5) % 7][r['h']] += r['n']     # Django: Sunday=1 … Saturday=7 → Mon=0
    by_hour = [sum(heat[d][h] for d in range(7)) for h in range(24)]
    by_day = [sum(heat[d]) for d in range(7)]
    peak = None
    if any(by_hour):
        ph = max(range(24), key=lambda h: by_hour[h])
        pd = max(range(7), key=lambda d: by_day[d])
        cell = max(((d, h) for d in range(7) for h in range(24)), key=lambda x: heat[x[0]][x[1]])
        peak = {'hour': f'{_hour_label(ph)} – {_hour_label((ph + 1) % 24)}', 'hour_n': by_hour[ph],
                'day': ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'][pd], 'day_n': by_day[pd],
                'cell': f'{DAY_NAMES[cell[0]]} {_hour_label(cell[1])}'}

    # Products: views, unique viewers, add-to-cart, sold, revenue, wishlists
    prod = {}
    for r in pv.filter(product__isnull=False).values('product').annotate(views=Count('id'), viewers=Count('visitor_id', distinct=True)):
        prod.setdefault(r['product'], {}).update(views=r['views'], viewers=r['viewers'])
    for r in carts.filter(product__isnull=False).values('product').annotate(n=Count('id')):
        prod.setdefault(r['product'], {})['carts'] = r['n']
    for r in (OrderItem.objects.filter(order__payment_status='paid', order__created_at__gte=start, product__isnull=False)
              .exclude(order__status='cancelled').values('product')
              .annotate(units=Sum('quantity'), buyers=Count('order', distinct=True),
                        revenue=Sum(ExpressionWrapper(F('unit_price') * F('quantity'), output_field=DecimalField())))):
        prod.setdefault(r['product'], {}).update(units=r['units'], buyers=r['buyers'], revenue=_money(r['revenue']))
    for r in Favorite.objects.filter(product_id__in=list(prod.keys()) or [0]).values('product').annotate(n=Count('id')):
        prod[r['product']]['favs'] = r['n']
    pobjs = {p.pk: p for p in Product.objects.filter(pk__in=prod.keys()).select_related('category').prefetch_related('images')}
    top_products = []
    for pid, d in prod.items():
        p = pobjs.get(pid)
        if not p:
            continue
        d = {'views': 0, 'viewers': 0, 'carts': 0, 'units': 0, 'buyers': 0, 'favs': 0, 'revenue': 0, **d}
        d['p'] = p
        d['conv'] = round(d['buyers'] * 100 / d['viewers'], 1) if d['viewers'] else None
        top_products.append(d)
    sort = request.GET.get('sort', 'views')
    sort_key = {'views': 'views', 'viewers': 'viewers', 'carts': 'carts', 'units': 'units', 'revenue': 'revenue', 'favs': 'favs'}.get(sort, 'views')
    top_products.sort(key=lambda d: (-d[sort_key], -d['views']))
    top_products = top_products[:15]
    max_views = max([d['views'] for d in top_products] or [0])

    cats = (pv.filter(category__isnull=False).values('category__name')
            .annotate(views=Count('id'), viewers=Count('visitor_id', distinct=True)).order_by('-views')[:8])
    devices = [{'label': DEVICE_LABELS.get(r['device'], r['device'] or 'Unknown'), 'n': r['n']} for r in
               pv.values('device').annotate(n=Count('visitor_id', distinct=True)).order_by('-n')]
    sources = [{'label': r['source'] or 'Direct', 'n': r['n']} for r in
               pv.exclude(source='internal').values('source').annotate(n=Count('visitor_id', distinct=True)).order_by('-n')[:8]]
    pages = [{'label': PAGE_LABELS.get(r['page_type'], r['page_type']), 'n': r['n']} for r in
             pv.values('page_type').annotate(n=Count('id')).order_by('-n')]
    searches = list(pv.exclude(search_term='').values('search_term').annotate(n=Count('id')).order_by('-n')[:10])
    # Shopping funnel over the period
    funnel_steps = [
        ('Visited the store', cur['visitors']),
        ('Opened a product', pv.filter(product__isnull=False).values('visitor_id').distinct().count()),
        ('Added to cart', carts.values('visitor_id').distinct().count()),
        ('Reached checkout', pv.filter(page_type='checkout').values('visitor_id').distinct().count()),
        ('Placed a paid order', cur['orders']),
    ]
    top = funnel_steps[0][1] or 0
    funnel = [{'label': l, 'n': n, 'pct': round(n * 100 / top) if top else 0} for l, n in funnel_steps]

    def share(rows_):
        total = sum(r['n'] for r in rows_) or 1
        for r in rows_:
            r['pct'] = round(r['n'] * 100 / total)
        return rows_

    return render(request, 'manage/insights.html', {
        'period': period, 'periods': PERIODS, 'cur': cur, 'live': live, 'has_prev': has_prev,
        'series': series, 'hourly': hourly, 'heat': [{'day': DAY_NAMES[d], 'cells': heat[d], 'total': by_day[d]} for d in range(7)],
        'heat_max': max([max(r) for r in heat] or [0]), 'by_hour': by_hour, 'peak': peak,
        'hours': [_hour_label(h) for h in range(24)],
        'top_products': top_products, 'max_views': max_views, 'sort': sort,
        'cats': cats, 'devices': share(devices), 'sources': share(sources), 'pages': share(pages), 'searches': searches,
        'funnel': funnel, 'any_data': SiteVisit.objects.exists(),
        'tracking_since': SiteVisit.objects.order_by('created_at').values_list('created_at', flat=True).first(),
    })


def _fill(d):
    return {'visitors': d.get('visitors', 0), 'views': d.get('views', 0), 'product_views': d.get('product_views', 0),
            'carts': d.get('carts', 0), 'orders': d.get('orders', 0), 'revenue': d.get('revenue', 0)}


# ─── VISITORS (everyone, guests included) ────────────────────────────────────
SESSION_GAP = timedelta(minutes=30)
VISITOR_SEGS = [('', 'Everyone'), ('guests', 'Guests (not signed in)'), ('signed', 'Signed in'),
                ('cart', 'Added to cart'), ('ordered', 'Placed an order'), ('new', 'First visit in period')]


def visitor_label(vid, user=None):
    if user is not None:
        return user.get_full_name() or user.username
    return f'Guest {vid[:6].upper()}'


def _sessions(times):
    """Number of separate visits: a new one starts after 30 minutes of nothing."""
    times = sorted(times)
    n, last = 0, None
    for t in times:
        if last is None or t - last > SESSION_GAP:
            n += 1
        last = t
    return n


def _order_ids(paths):
    return [p.rstrip('/').rsplit('/', 1)[-1] for p in paths if p.startswith('/order-placed/')]


@staff_required
def visitors_list(request):
    period = request.GET.get('d', '30')
    if period not in dict(PERIODS):
        period = '30'
    seg = request.GET.get('seg', '')
    sort = request.GET.get('sort', 'recent')
    start = timezone.localtime().replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=int(period) - 1)
    rows = SiteVisit.objects.filter(created_at__gte=start)
    agg = rows.values('visitor_id').annotate(
        first=Min('created_at'), last=Max('created_at'),
        pages=Count('id', filter=Q(kind='page')),
        products=Count('product', filter=Q(kind='page'), distinct=True),
        carts=Count('id', filter=Q(kind='cart')),
        uid=Max('user'),
        placed=Count('id', filter=Q(path__startswith='/order-placed/')),
        is_new=Count('id', filter=Q(is_new_visitor=True)),       # Postgres has no Max for yes/no columns
    )
    if seg == 'guests':
        agg = agg.filter(uid__isnull=True)
    elif seg == 'signed':
        agg = agg.filter(uid__isnull=False)
    elif seg == 'cart':
        agg = agg.filter(carts__gte=1)
    elif seg == 'ordered':
        agg = agg.filter(placed__gte=1)
    elif seg == 'new':
        agg = agg.filter(is_new__gte=1)
    agg = agg.order_by({'recent': '-last', 'pages': '-pages', 'products': '-products', 'carts': '-carts',
                        'first': '-first'}.get(sort, '-last'), '-last')
    page = Paginator(agg, 30).get_page(request.GET.get('page'))
    vids = [r['visitor_id'] for r in page.object_list]
    detail = {}
    for v in (SiteVisit.objects.filter(visitor_id__in=vids, created_at__gte=start)
              .select_related('product').order_by('created_at')):
        d = detail.setdefault(v.visitor_id, {'times': [], 'source': '', 'device': '', 'last_product': None, 'paths': []})
        d['times'].append(v.created_at)
        if v.kind == 'page' and not d['source'] and v.source and v.source != 'internal':
            d['source'] = v.source
        d['device'] = v.device or d['device']
        if v.product_id and v.kind == 'page':
            d['last_product'] = v.product
        d['paths'].append(v.path)
    # Was this visitor ever known? (signed in at any time, even before the period)
    known = dict(SiteVisit.objects.filter(visitor_id__in=vids, user__isnull=False)
                 .values_list('visitor_id', 'user'))
    users = User.objects.in_bulk(set(known.values()))
    out = []
    for r in page.object_list:
        d = detail.get(r['visitor_id'], {})
        u = users.get(known.get(r['visitor_id']))
        out.append({**r, 'label': visitor_label(r['visitor_id'], u), 'user': u,
                    'visits': _sessions(d.get('times', [])), 'source': d.get('source') or 'Direct',
                    'device': DEVICE_LABELS.get(d.get('device'), '—'), 'last_product': d.get('last_product'),
                    'orders': _order_ids(d.get('paths', []))})
    totals = rows.filter(kind='page').aggregate(
        everyone=Count('visitor_id', distinct=True),
        signed=Count('visitor_id', distinct=True, filter=Q(user__isnull=False)))
    signed_ids = rows.filter(user__isnull=False).values('visitor_id')
    guests = rows.filter(kind='page').exclude(visitor_id__in=signed_ids).values('visitor_id').distinct().count()
    guest_products = rows.filter(kind='page', product__isnull=False).exclude(visitor_id__in=signed_ids).values('visitor_id').distinct().count()
    params = request.GET.copy()
    params.pop('page', None)
    return render(request, 'manage/visitors.html', {
        'page': page, 'visitors': out, 'period': period, 'periods': PERIODS, 'seg': seg, 'segs': VISITOR_SEGS,
        'sort': sort, 'qs': params.urlencode(),
        'kpi': {'everyone': totals['everyone'], 'guests': guests, 'signed': totals['everyone'] - guests,
                'guest_pct': round(guests * 100 / totals['everyone']) if totals['everyone'] else None,
                'guest_products': guest_products,
                'converted': SiteVisit.objects.filter(visitor_id__in=rows.values('visitor_id'), user__isnull=False,
                                                      created_at__gte=start).values('visitor_id').distinct()
                             .filter(visitor_id__in=rows.filter(user__isnull=True).values('visitor_id')).count()},
    })


@staff_required
def visitor_detail(request, vid):
    rows = list(SiteVisit.objects.filter(visitor_id=vid).select_related('product', 'category', 'user')
                .prefetch_related('product__images').order_by('created_at')[:2000])
    if not rows:
        from django.http import Http404
        raise Http404
    user = next((r.user for r in reversed(rows) if r.user_id), None)
    signed_at = next((r.created_at for r in rows if r.user_id), None)
    # Split into visits (sessions)
    sessions, cur, last = [], None, None
    for r in rows:
        if last is None or r.created_at - last > SESSION_GAP:
            cur = {'start': r.created_at, 'steps': [], 'source': '', 'device': DEVICE_LABELS.get(r.device, r.device)}
            sessions.append(cur)
        if not cur['source'] and r.kind == 'page' and r.source and r.source != 'internal':
            cur['source'] = r.source
        cur['steps'].append(r)
        cur['end'] = r.created_at
        last = r.created_at
    for s in sessions:
        s['minutes'] = max(1, round((s['end'] - s['start']).total_seconds() / 60))
        s['source'] = s['source'] or 'Direct'
        s['signed_in'] = any(x.user_id for x in s['steps'])
    viewed = {}
    for r in rows:
        if r.product_id:
            v = viewed.setdefault(r.product_id, {'p': r.product, 'views': 0, 'carts': 0, 'last': r.created_at})
            v['views' if r.kind == 'page' else 'carts'] += 1
            v['last'] = r.created_at
    order_ids = _order_ids([r.path for r in rows])
    orders = list(Order.objects.filter(order_id__in=order_ids)) if order_ids else []
    return render(request, 'manage/visitor_detail.html', {
        'vid': vid, 'label': visitor_label(vid, user), 'user': user, 'signed_at': signed_at,
        'sessions': list(reversed(sessions))[:40], 'n_sessions': len(sessions),
        'first': rows[0].created_at, 'last': rows[-1].created_at,
        'pages': sum(1 for r in rows if r.kind == 'page'), 'carts': sum(1 for r in rows if r.kind == 'cart'),
        'viewed': sorted(viewed.values(), key=lambda v: (-v['views'], v['p'].name if v['p'] else '')),
        'searches': [r.search_term for r in rows if r.search_term],
        'orders': orders, 'page_labels': PAGE_LABELS, 'truncated': len(rows) >= 2000,
    })
