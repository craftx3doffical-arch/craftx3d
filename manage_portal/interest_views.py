"""Favourites & carts: which products shoppers saved or put in their cart.

Favourites and carts are what is saved *right now*. "Added" counts add-to-cart
clicks in the chosen period, from the visit log (Buy Now clicks are left out)."""
from datetime import timedelta

from django.contrib.auth.models import User
from django.core.paginator import Paginator
from django.db.models import Count, DecimalField, ExpressionWrapper, F, Q, Sum
from django.shortcuts import get_object_or_404, render
from django.utils import timezone

from store.models import CartItem, Favorite, OrderItem, Product, SiteVisit

from .customer_views import PERIODS, visitor_label
from .decorators import staff_required

SORTS = [('wanted', 'Most wanted'), ('favs', 'Most favourited'), ('carts', 'In most carts'),
         ('adds', 'Most added to cart'), ('bought', 'Most bought'), ('value', 'Highest cart value')]
SHOW = [('', 'All products'), ('favs', 'Favourited'), ('carts', 'In carts'), ('unsold', 'Wanted, not bought'),
        ('nostock', 'Wanted, out of stock')]
FIELDS = ('favs', 'favs_new', 'carts', 'units', 'value', 'adds', 'bought')
_VALUE = Sum(ExpressionWrapper(F('unit_price') * F('quantity'), output_field=DecimalField()))


def period_start(days):
    return timezone.localtime().replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=days - 1)


def _favs():
    return Favorite.objects.filter(user__is_staff=False, user__is_superuser=False)


def _cart_items():
    return CartItem.objects.exclude(Q(cart__user__is_staff=True) | Q(cart__user__is_superuser=True))


def _adds(start):
    return (SiteVisit.objects.filter(kind=SiteVisit.KIND_CART, created_at__gte=start, product__isnull=False)
            .exclude(page_type='checkout'))          # Buy Now


def interest(start, product=None):
    """{product id: {favs, favs_new, carts, units, value, adds, bought, wanted}}"""
    only = {'product': product} if product else {}
    out = {}

    def put(rows):
        for r in rows:
            out.setdefault(r.pop('product'), {}).update(r)
    put(_favs().filter(**only).order_by().values('product').annotate(
        favs=Count('id'), favs_new=Count('id', filter=Q(created_at__gte=start))))
    put(_cart_items().filter(**only).values('product').annotate(
        carts=Count('cart', distinct=True), units=Sum('quantity'), value=_VALUE))
    put(_adds(start).filter(**only).order_by().values('product').annotate(adds=Count('id')))
    put(OrderItem.objects.filter(order__payment_status='paid', order__created_at__gte=start, product__isnull=False, **only)
        .exclude(order__status='cancelled').values('product').annotate(bought=Sum('quantity')))
    for d in out.values():
        for k in FIELDS:
            d[k] = d.get(k) or 0
        d['wanted'] = d['favs'] + d['carts']
    return out


def _totals():
    f = _favs().aggregate(n=Count('id'), people=Count('user', distinct=True))
    c = _cart_items().aggregate(carts=Count('cart', distinct=True), units=Sum('quantity'), value=_VALUE)
    return {'favs': f['n'], 'fav_people': f['people'], 'carts': c['carts'], 'units': c['units'] or 0, 'value': c['value'] or 0}


def dashboard_interest(start):
    """Totals and the two top-5 lists on the dashboard."""
    data = interest(start)

    def top(key, also):
        ids = sorted((i for i in data if data[i][key]), key=lambda i: (-data[i][key], -data[i][also], i))[:5]
        ps = Product.objects.prefetch_related('images').in_bulk(ids)
        return [{**data[i], 'p': ps[i], 'pct': round(data[i][key] * 100 / data[ids[0]][key])} for i in ids]
    return {**_totals(), 'top_favs': top('favs', 'favs_new'), 'top_carts': top('carts', 'units')}


def _period(request):
    d = request.GET.get('d', '30')
    return d if d in dict(PERIODS) else '30'


@staff_required
def interest_list(request):
    period = _period(request)
    start = period_start(int(period))
    show, sort, q = request.GET.get('show', ''), request.GET.get('sort', ''), request.GET.get('q', '').strip()
    show = show if show in dict(SHOW) else ''
    sort = sort if sort in dict(SORTS) else (show if show in ('favs', 'carts') else 'wanted')
    data = interest(start)
    out_ids = set(Product.objects.filter(pk__in=data, track_inventory=True, stock__lte=0).values_list('pk', flat=True))
    tests = {
        '': lambda i, d: d['wanted'] or d['adds'],
        'favs': lambda i, d: d['favs'],
        'carts': lambda i, d: d['carts'],
        'unsold': lambda i, d: (d['wanted'] or d['adds']) and not d['bought'],
        'nostock': lambda i, d: d['wanted'] and i in out_ids,
    }
    counts = {k: sum(1 for i, d in data.items() if t(i, d)) for k, t in tests.items()}
    ids = [i for i, d in data.items() if tests[show](i, d)]
    if q:
        ids = list(Product.objects.filter(pk__in=ids).filter(Q(name__icontains=q) | Q(category__name__icontains=q))
                   .values_list('pk', flat=True))
    ids.sort(key=lambda i: (-data[i][sort], -data[i]['wanted'], -data[i]['adds'], i))
    page = Paginator(ids, 25).get_page(request.GET.get('page'))
    ps = Product.objects.select_related('category').prefetch_related('images').in_bulk(list(page.object_list))
    params = request.GET.copy()
    params.pop('page', None)
    return render(request, 'manage/interest.html', {
        'page': page, 'rows': [{**data[i], 'p': ps[i], 'out': i in out_ids} for i in page.object_list],
        'kpi': {**_totals(), 'adds': _adds(start).count(), 'nostock': counts['nostock']},
        'period': period, 'periods': PERIODS, 'show': show, 'shows': [(k, label, counts[k]) for k, label in SHOW],
        'sort': sort, 'sorts': SORTS, 'search': q, 'qs': params.urlencode(),
    })


@staff_required
def interest_product(request, pk):
    p = get_object_or_404(Product.objects.select_related('category').prefetch_related('images'), pk=pk)
    period = _period(request)
    start = period_start(int(period))
    adds = list(_adds(start).filter(product=p).select_related('user').order_by('-created_at')[:50])
    known = dict(SiteVisit.objects.filter(visitor_id__in={a.visitor_id for a in adds}, user__isnull=False)
                 .order_by().values_list('visitor_id', 'user'))
    users = User.objects.in_bulk(set(known.values()))
    for a in adds:
        a.who = a.user or users.get(known.get(a.visitor_id))
        a.label = visitor_label(a.visitor_id, a.who)
    return render(request, 'manage/interest_product.html', {
        'p': p, 'd': {**dict.fromkeys(FIELDS, 0), **interest(start, p).get(p.pk, {})},
        'period': period, 'periods': PERIODS,
        'favs': _favs().filter(product=p).select_related('user').order_by('-created_at')[:100],
        'items': _cart_items().filter(product=p).select_related('cart__user').order_by('-pk')[:100], 'adds': adds,
    })
