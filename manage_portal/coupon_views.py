"""Seller Hub coupons: list with real results, create, edit, switch on/off, delete.

Results come from paid orders that were not cancelled and carry the coupon's
code (orders keep the code they were placed with).
"""
import re
from datetime import datetime, time, timedelta
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.db.models import Count, Q, Sum
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from store.models import Coupon, Order

from .decorators import staff_required

CODE_RE = re.compile(r'^[A-Z0-9][A-Z0-9_-]{2,29}$')
TABS = [('', 'All'), ('live', 'Live'), ('scheduled', 'Scheduled'), ('expired', 'Expired'), ('used_up', 'Used up'), ('off', 'Switched off')]
SORTS = [('new', 'Newest first'), ('used', 'Most used'), ('ending', 'Ending soonest'), ('code', 'Code A–Z')]
STATE_LABEL = {'live': 'Live', 'scheduled': 'Scheduled', 'expired': 'Expired', 'used_up': 'Used up', 'off': 'Switched off'}


def coupon_state(c, now=None):
    now = now or timezone.now()
    if not c.is_active:
        return 'off'
    if c.valid_until and now > c.valid_until:
        return 'expired'
    if c.max_uses and c.used_count >= c.max_uses:
        return 'used_up'
    if c.valid_from and now < c.valid_from:
        return 'scheduled'
    return 'live'


def _results():
    """code → {orders, sales, discount} from paid, not-cancelled orders."""
    rows = (Order.objects.filter(payment_status='paid').exclude(status='cancelled').exclude(coupon_code='')
            .values('coupon_code').annotate(n=Count('id'), sales=Sum('total'), disc=Sum('discount_amount')))
    return {r['coupon_code'].upper(): {'orders': r['n'], 'sales': r['sales'] or 0, 'discount': r['disc'] or 0} for r in rows}


@staff_required
def coupons_list(request):
    now = timezone.now()
    tab = request.GET.get('tab', '')
    if tab not in dict(TABS):
        tab = ''
    q = request.GET.get('q', '').strip()
    sort = request.GET.get('sort', 'new')
    if sort not in dict(SORTS):
        sort = 'new'

    results = _results()
    all_coupons = list(Coupon.objects.all())
    for c in all_coupons:
        c.state = coupon_state(c, now)
        c.state_label = STATE_LABEL[c.state]
        r = results.get(c.code.upper(), {'orders': 0, 'sales': 0, 'discount': 0})
        c.orders, c.sales, c.given = r['orders'], r['sales'], r['discount']
        c.use_pct = min(100, round(c.used_count * 100 / c.max_uses)) if c.max_uses else None
        c.days_left = None
        if c.valid_until and c.state in ('live', 'scheduled'):
            c.days_left = (timezone.localtime(c.valid_until).date() - timezone.localdate()).days
        c.starts_in = (timezone.localtime(c.valid_from).date() - timezone.localdate()).days if c.state == 'scheduled' else None
    counts = {k: sum(1 for c in all_coupons if c.state == k) for k, _ in TABS if k}
    counts['all'] = len(all_coupons)

    shown = [c for c in all_coupons if (not tab or c.state == tab)
             and (not q or q.lower() in c.code.lower() or q.lower() in (c.description or '').lower())]
    far = now + timedelta(days=36500)
    key = {
        'new': lambda c: (-c.created_at.timestamp(),),
        'used': lambda c: (-c.used_count, c.code),
        'ending': lambda c: (c.state not in ('live', 'scheduled'), c.valid_until or far, c.code),
        'code': lambda c: (c.code,),
    }[sort]
    shown.sort(key=key)

    with_coupon = Order.objects.filter(payment_status='paid').exclude(status='cancelled').exclude(coupon_code='')
    agg = with_coupon.aggregate(n=Count('id'), sales=Sum('total'), disc=Sum('discount_amount'))
    paid_all = Order.objects.filter(payment_status='paid').exclude(status='cancelled').count()
    kpi = {
        'live': counts['live'], 'total': len(all_coupons),
        'orders': agg['n'] or 0, 'sales': agg['sales'] or 0, 'discount': agg['disc'] or 0,
        'share': round((agg['n'] or 0) * 100 / paid_all) if paid_all else None,
        'ending_soon': sum(1 for c in all_coupons if c.days_left is not None and c.state == 'live' and c.days_left <= 3),
    }
    return render(request, 'manage/coupons.html', {
        'coupons': shown, 'counts': counts, 'tab': tab, 'tabs': TABS, 'search': q, 'sort': sort, 'sorts': SORTS,
        'kpi': kpi, 'qs_tabless': _qs(request, ('tab',)), 'today': timezone.localdate(),
    })


def _qs(request, drop):
    p = request.GET.copy()
    for k in drop:
        p.pop(k, None)
    return p.urlencode()


def _day(raw, end=False):
    """'YYYY-MM-DD' → aware datetime at the start (or very end) of that day, shop time."""
    raw = (raw or '').strip()
    if not raw:
        return None
    d = datetime.strptime(raw[:10], '%Y-%m-%d').date()
    if not 2000 <= d.year <= 2100:
        raise ValueError('year')
    t = time(23, 59, 59) if end else time(0, 0)
    return timezone.make_aware(datetime.combine(d, t), timezone.get_current_timezone())


def _read(request, coupon):
    """Fill the coupon from the form; return {field: message} for anything wrong."""
    P, err = request.POST, {}
    code = re.sub(r'\s+', '', P.get('code', '')).upper()
    if coupon.pk and coupon.used_count and code != coupon.code:
        err['code'] = "This coupon has already been used, so its code can't change — orders keep the code they were placed with."
    elif not code:
        err['code'] = 'Enter a coupon code.'
    elif not CODE_RE.match(code):
        err['code'] = 'Use 3–30 letters or numbers (dashes and underscores are fine, no spaces).'
    elif Coupon.objects.filter(code__iexact=code).exclude(pk=coupon.pk).exists():
        err['code'] = f'There is already a coupon called {code}.'
    coupon.code = code if 'code' not in err or not coupon.pk else coupon.code

    kind = P.get('discount_type', 'percent')
    coupon.discount_type = kind if kind in (Coupon.DISCOUNT_PERCENT, Coupon.DISCOUNT_FLAT) else Coupon.DISCOUNT_PERCENT
    try:
        val = Decimal(P.get('discount_value', '').strip()).quantize(Decimal('0.01'))
        val = val if val.is_finite() else None
    except (InvalidOperation, ValueError):
        val = None
    if val is None or val <= 0:
        err['discount_value'] = 'Enter how much off, more than 0.'
    elif coupon.discount_type == Coupon.DISCOUNT_PERCENT and val > 100:
        err['discount_value'] = 'A percentage can be at most 100.'
    elif val >= Decimal('10000000'):
        err['discount_value'] = 'That amount is too large.'
    else:
        coupon.discount_value = val

    try:
        mn = Decimal((P.get('min_order_value') or '0').strip()).quantize(Decimal('0.01'))
        if mn < 0 or mn >= Decimal('10000000'):
            raise InvalidOperation
        coupon.min_order_value = mn
    except (InvalidOperation, ValueError):
        err['min_order_value'] = 'Enter a minimum order of ₹0 or more.'

    raw = (P.get('max_uses') or '').strip()
    try:
        mu = int(raw) if raw else 0
        if not 0 <= mu <= 1000000000:
            raise ValueError
        coupon.max_uses = mu
    except ValueError:
        err['max_uses'] = 'Enter a whole number, or leave it empty for no limit.'

    try:
        coupon.valid_from = _day(P.get('valid_from'))
    except ValueError:
        err['valid_from'] = 'Pick a valid start date.'
    try:
        coupon.valid_until = _day(P.get('valid_until'), end=True)
    except ValueError:
        err['valid_until'] = 'Pick a valid end date.'
    if coupon.valid_from and coupon.valid_until and coupon.valid_until < coupon.valid_from:
        err['valid_until'] = 'The end date is before the start date.'
    if not coupon.pk and coupon.valid_until and coupon.valid_until < timezone.now():
        err['valid_until'] = 'The end date is already over.'

    coupon.description = P.get('description', '').strip()[:200]
    coupon.is_active = 'is_active' in P
    coupon.is_secret = P.get('visibility') == 'secret' if 'visibility' in P else 'is_secret' in P
    return err


def _reply(request, coupon, err, created):
    ajax = request.headers.get('X-Requested-With') == 'XMLHttpRequest'
    if err:
        if ajax:
            return JsonResponse({'success': False, 'errors': err}, status=400)
        for m in err.values():
            messages.error(request, m)
        return redirect('manage:coupons')
    coupon.save()
    if ajax:
        return JsonResponse({'success': True, 'id': coupon.pk, 'code': coupon.code, 'created': created})
    messages.success(request, f'Coupon {coupon.code} {"created" if created else "saved"}.')
    return redirect('manage:coupons')


@staff_required
def coupon_add(request):
    if request.method != 'POST':
        return redirect('manage:coupons')
    c = Coupon()
    return _reply(request, c, _read(request, c), True)


@staff_required
def coupon_edit(request, pk):
    c = get_object_or_404(Coupon, pk=pk)
    if request.method != 'POST':
        return redirect('manage:coupons')
    err = _read(request, c)
    if err:
        c.refresh_from_db()
    return _reply(request, c, err, False)


@staff_required
@require_POST
def coupon_toggle(request, pk):
    c = get_object_or_404(Coupon, pk=pk)
    c.is_active = not c.is_active
    c.save(update_fields=['is_active'])
    st = coupon_state(c)
    return JsonResponse({'success': True, 'is_active': c.is_active, 'state': st, 'label': STATE_LABEL[st]})


@staff_required
@require_POST
def coupon_delete(request, pk):
    c = get_object_or_404(Coupon, pk=pk)
    code = c.code
    c.delete()
    if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
        return JsonResponse({'success': True})
    messages.success(request, f'Coupon {code} deleted.')
    return redirect('manage:coupons')
