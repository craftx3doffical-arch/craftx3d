"""Seller Hub: cancelled payments. A customer reached the payment step and did not pay, so
no order was placed. Why it stopped is saved by store.views._cancel_unpaid_order."""
from datetime import timedelta
from urllib.parse import quote

from django.core.paginator import Paginator
from django.db.models import Count, OuterRef, Q, Subquery
from django.db.models.functions import Coalesce
from django.http import HttpResponse
from django.shortcuts import render
from django.utils import timezone

from store.models import Order, StoreSettings

from .decorators import staff_required
from .utils import safe_csv

PERIODS = [('1', 'Today'), ('7', '7 days'), ('30', '30 days'), ('90', '90 days')]


def unpaid(start=None):
    """Orders whose payment never arrived, newest first, with the customer's next real order if any."""
    later = (Order.objects.filter(user=OuterRef('user'), created_at__gt=OuterRef('created_at'), payment_status='paid')
             .exclude(status='cancelled').order_by('created_at'))
    qs = (Order.objects.filter(payment_status='failed', status='cancelled')
          .annotate(stopped_at=Coalesce('pay_stop_at', 'updated_at'), later_id=Subquery(later.values('order_id')[:1])))
    if start:
        qs = qs.filter(created_at__gte=start)
    return qs.order_by('-created_at')


def summary(start):
    """Counts for the page and the dashboard. Someone who tried three times is one customer, and
    only their last try counts as money still waiting, so nothing is added up twice."""
    last_try, tries = {}, 0
    for r in unpaid(start).values('user', 'phone', 'total', 'later_id'):
        tries += 1
        last_try.setdefault(r['user'] or r['phone'], r)
    waiting = [r for r in last_try.values() if not r['later_id']]
    paid = Order.objects.filter(payment_status__in=Order.CONFIRMED_PAYMENTS, created_at__gte=start).count()
    return {'tries': tries, 'people': len(last_try), 'waiting': len(waiting), 'value': sum(r['total'] for r in waiting),
            'back': len(last_try) - len(waiting), 'paid': paid, 'rate': round(paid * 100 / (paid + tries)) if paid + tries else None,
            'now': Order.objects.filter(status='awaiting_payment', payment_status='pending').count()}


def dress(orders):
    """What the rows show, worked out once per order."""
    settings = StoreSettings.objects.first()
    store = settings.store_name if settings else 'CraftX3D'
    for o in orders:
        items = list(o.items.all())
        o.first_item, o.more_items = (items[0] if items else None), max(len(items) - 1, 0)
        digits = ''.join(c for c in o.phone if c.isdigit())
        if len(digits) == 10 or (len(digits) == 11 and digits[0] == '0'):
            digits = '91' + digits[-10:]
        what = (o.first_item.product_name if o.first_item else 'your order') + (' and more' if o.more_items else '')
        text = (f'Hi {o.full_name}, this is {store}. Your payment for {what} (₹{o.total:,.0f}) was not completed, '
                'so the order was not placed. Do you need any help?')
        o.wa = f'https://wa.me/{digits}?text={quote(text)}' if 11 <= len(digits) <= 15 else ''
        o.tel = ('+' + digits if len(digits) > 10 else digits) if digits else ''
        o.mail = f'mailto:{quote(o.email, safe="@")}?subject={quote("Your order at " + store)}&body={quote(text)}' if o.email else ''
    return orders


def _rows(qs):
    return qs.select_related('user').prefetch_related('items__product__images')


def dashboard_unpaid(start):
    return {**summary(start), 'rows': dress(list(_rows(unpaid(start))[:5]))}


def _start(period):
    return timezone.localtime().replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=int(period) - 1)


def _filtered(request):
    from .order_views import _search
    period = request.GET.get('d', '30')
    period = period if period in dict(PERIODS) else '30'
    q, why, who = request.GET.get('q', '').strip(), request.GET.get('why', ''), request.GET.get('who', '')
    base = _search(unpaid(_start(period)), q)
    if who == 'waiting':
        base = base.filter(later_id__isnull=True)
    elif who == 'back':
        base = base.filter(later_id__isnull=False)
    else:
        who = ''
    why = why if why in dict(Order.PAY_STOP_CHOICES) or why == 'old' else ''
    return period, q, why, who, base, (base.filter(pay_stop='' if why == 'old' else why) if why else base)


@staff_required
def cancelled_payments(request):
    from store.views import expire_stale_unpaid_orders
    from .order_views import order_counts
    try:
        expire_stale_unpaid_orders(request=None)
    except Exception:
        pass        # the list still opens when Razorpay can't be reached
    period, q, why, who, base, qs = _filtered(request)
    ids = Order.objects.filter(pk__in=base.order_by().values('pk'))
    n = ids.aggregate(all=Count('pk'), old=Count('pk', filter=Q(pay_stop='')),
                      **{k: Count('pk', filter=Q(pay_stop=k)) for k, _ in Order.PAY_STOP_CHOICES})
    tabs = [('', 'All', n['all'])] + [(k, label, n[k]) for k, label in Order.PAY_STOP_CHOICES if n[k] or k != 'setup' or why == k]
    if n['old'] or why == 'old':
        tabs.append(('old', 'Older', n['old']))
    page = Paginator(_rows(qs), 25).get_page(request.GET.get('page'))
    dress(page.object_list)
    params, keep = request.GET.copy(), request.GET.copy()
    params.pop('page', None)
    for k in ('page', 'why'):
        keep.pop(k, None)
    return render(request, 'manage/cancelled_payments.html', {
        'page': page, 'orders': page.object_list, 'kpi': summary(_start(period)), 'period': period, 'periods': PERIODS, 'search': q,
        'why': why, 'who': who, 'why_tabs': tabs, 'counts': order_counts(), 'qs': params.urlencode(), 'keep': keep.urlencode()})


@staff_required
def export_cancelled_payments(request):
    resp = HttpResponse(content_type='text/csv; charset=utf-8')
    resp['Content-Disposition'] = 'attachment; filename="cancelled_payments.csv"'
    resp.write('\ufeff')
    w = safe_csv(resp)
    w.writerow(['Reference', 'Tried', 'Stopped', 'Why', 'Bank message', 'Customer', 'Phone', 'Email', 'City', 'Products', 'Amount', 'Ordered later'])

    def day(t):
        return timezone.localtime(t).strftime('%d-%m-%Y %I:%M %p')
    for o in _filtered(request)[-1].prefetch_related('items')[:5000]:
        w.writerow([o.order_id, day(o.created_at), day(o.stopped_at), o.pay_stop_label, o.pay_stop_note, o.full_name, o.phone, o.email, o.city,
                    ', '.join(f'{i.product_name} x{i.quantity}' for i in o.items.all()), o.total, o.later_id or 'No'])
    return resp
