"""Seller Hub orders: the active pipeline (New → Printing → Shipped), the order
page with its timeline, and the Delivered and Cancelled pages.

An order lives on the Orders page while it is being worked on. Marking it
Delivered moves it to the Delivered page; cancelling moves it to Cancelled.
Every move is written to OrderStatusLog with the time and who did it."""
from datetime import datetime, timedelta

from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import Count, Q, Sum
from django.db import transaction
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from store.customer_mail import send_review_email
from store.models import Order, OrderStatusLog

from . import unpaid_views
from .decorators import staff_required
from .middleware import current_staff

ACTIVE = ['pending', 'printing', 'shipped']
STAGES = [
    ('pending', 'New', 'Paid, not started yet'),
    ('printing', 'Printing', 'Being made'),
    ('shipped', 'Shipped', 'On the way to the customer'),
]
STAGE_LABEL = {'pending': 'New', 'printing': 'Printing', 'shipped': 'Shipped',
               'delivered': 'Delivered', 'cancelled': 'Cancelled', 'awaiting_payment': 'Awaiting payment'}
NEXT_STEP = {
    'pending': ('printing', 'Start printing'),
    'printing': ('shipped', 'Mark as shipped'),
    'shipped': ('delivered', 'Mark as delivered'),
}
CANCEL_REASONS = [
    'Customer asked to cancel',
    'Item out of stock',
    "Can't deliver to this address",
    'Customer not reachable',
    'Duplicate order',
]
# What staff can move an order to (Awaiting payment is set by the checkout only)
SETTABLE = ['pending', 'printing', 'shipped', 'delivered', 'cancelled']


def _paid():
    return Order.objects.filter(payment_status='paid')


def order_counts():
    c = dict(_paid().values_list('status').annotate(n=Count('id')))
    out = {k: c.get(k, 0) for k in SETTABLE}
    out['active'] = sum(out[k] for k in ACTIVE)
    out['unpaid'] = Order.objects.filter(payment_status='failed', status='cancelled').count()
    return out


def _search(qs, q):
    if not q:
        return qs
    return qs.filter(Q(order_id__icontains=q) | Q(full_name__icontains=q) | Q(phone__icontains=q)
                     | Q(email__icontains=q) | Q(city__icontains=q) | Q(pincode__icontains=q)
                     | Q(items__product_name__icontains=q) | Q(tracking_number__icontains=q)).distinct()


def _parse_date(v):
    try:
        d = datetime.strptime(v, '%Y-%m-%d').date()
    except (TypeError, ValueError):
        return None
    return d if 2000 <= d.year <= 2100 else None


def _day_range(qs, field, d_from, d_to):
    tz = timezone.get_current_timezone()
    if d_from:
        qs = qs.filter(**{f'{field}__gte': timezone.make_aware(datetime.combine(d_from, datetime.min.time()), tz)})
    if d_to:
        qs = qs.filter(**{f'{field}__lt': timezone.make_aware(datetime.combine(d_to + timedelta(days=1), datetime.min.time()), tz)})
    return qs


def _last_log(order, status):
    """Latest history row for this status (uses the prefetched logs)."""
    rows = [l for l in order.status_logs.all() if l.status == status]
    return rows[-1] if rows else None


def _decorate(orders):
    """Things the order cards show, computed once per order."""
    for o in orders:
        items = list(o.items.all())
        o.first_item = items[0] if items else None
        o.thumbs = [i for i in items if i.product_id][:3]
        o.more_items = max(len(items) - 1, 0)
        o.units = sum(i.quantity for i in items)
        o.has_custom = any(i.customization_data for i in items)
        o.next_step = NEXT_STEP.get(o.status)
        o.stage_label = STAGE_LABEL.get(o.status, o.get_status_display())
        log = _last_log(o, o.status)
        o.stage_since = log.changed_at if log else (o.delivered_at if o.status == 'delivered' and o.delivered_at else o.created_at)
        o.stage_by = log.changed_by if log else ''
        o.stage_ago = _ago(o.stage_since)
        o.stage_note = log.note if log else ''
    return orders


def _ago(dt):
    from django.utils.timesince import timesince
    if not dt:
        return ''
    if (timezone.now() - dt).total_seconds() < 60:
        return 'just now'
    return timesince(dt).split(',')[0] + ' ago'


def _base_qs(qs):
    return qs.select_related('user').prefetch_related('items__product__images', 'status_logs')


# ─── ORDERS (active pipeline) ────────────────────────────────────────────────
@staff_required
def orders_list(request):
    status = request.GET.get('status', '')
    q = request.GET.get('q', '').strip()
    if status in ('delivered', 'cancelled'):
        url = reverse('manage:delivered_orders' if status == 'delivered' else 'manage:cancelled_orders')
        return redirect(url + (f'?q={q}' if q else ''))
    sort = request.GET.get('sort', 'new')
    qs = _paid().filter(status__in=ACTIVE)
    if status in ACTIVE:
        qs = qs.filter(status=status)
    qs = _search(qs, q)
    qs = qs.order_by('created_at' if sort == 'old' else '-created_at')
    page = Paginator(_base_qs(qs), 25).get_page(request.GET.get('page'))
    _decorate(page.object_list)
    now = timezone.now()
    params = request.GET.copy()
    params.pop('page', None)
    return render(request, 'manage/orders.html', {
        'page': page, 'orders': page.object_list, 'status_filter': status, 'search': q, 'sort': sort,
        'counts': order_counts(), 'stages': STAGES,
        'today_new': _paid().filter(created_at__gte=now.replace(hour=0, minute=0, second=0, microsecond=0)).count(),
        'cancel_reasons': CANCEL_REASONS, 'qs': params.urlencode(),
    })


# ─── ORDER PAGE ──────────────────────────────────────────────────────────────
@staff_required
def order_detail_manage(request, order_id):
    order = get_object_or_404(_base_qs(Order.objects.all()), order_id=order_id)
    _decorate([order])
    times = order.stage_times()
    not_paid = order.payment_status == 'failed'
    if not_paid:
        times.setdefault('cancelled', order.pay_stop_at or order.updated_at)
        unpaid_views.dress([order])
    else:
        times.setdefault('pending', order.created_at)   # a paid order starts as New when it is placed
    flow = [('placed', 'Order placed' if order.is_confirmed else 'Checkout started')] + [(k, l) for k, l, _d in STAGES] + [('delivered', 'Delivered')]
    keys = [k for k, _l in flow]
    cur = 'placed' if order.status in ('awaiting_payment',) else order.status
    cur_idx = keys.index(cur) if cur in keys else -1
    steps = []
    for i, (k, label) in enumerate(flow):
        steps.append({'key': k, 'label': label, 'at': times.get(k) if i <= cur_idx else None,
                      'state': 'done' if i < cur_idx else 'current' if i == cur_idx else 'todo'})
    if order.status == 'cancelled':
        # Show how far it got before it was cancelled
        reached = [s for s in steps if times.get(s['key'])]
        steps = [dict(s, state='done', at=times.get(s['key'])) for s in reached]
        steps.append({'key': 'cancelled', 'label': 'Not paid' if not_paid else 'Cancelled', 'at': times.get('cancelled'), 'state': 'cancelled'})
    return render(request, 'manage/order_detail.html', {
        'paid_orders': Order.confirmed_for(order.user).count() if order.user else 0,
        'order': order, 'steps': steps, 'timeline': list(reversed(order.timeline())),
        'cancel_reasons': CANCEL_REASONS, 'move_to': [(k, STAGE_LABEL[k]) for k in SETTABLE if k != order.status],
        'counts': order_counts(),
    })


# ─── CHANGE STATUS ───────────────────────────────────────────────────────────
def _change(request, order, new):
    """Save the new status (and the courier, tracking and note), move the stock and keep the history."""
    old = order.status
    courier = request.POST.get('courier', '').strip()[:100]
    tracking = request.POST.get('tracking_number', '').strip()[:100]
    reason = request.POST.get('reason', '').strip()[:300]
    note = request.POST.get('staff_note')
    if courier:
        order.courier = courier
    if tracking:
        order.tracking_number = tracking
    if note is not None:
        order.staff_note = note.strip()

    moved = new != old
    if moved:
        if new == 'cancelled' and not reason:
            reason = 'Cancelled by the store'
        order.status = new
        if new == 'delivered':
            order.delivered_at = timezone.now()
        elif old == 'delivered':
            order.delivered_at = None
    order.save()

    if moved:
        if new == 'cancelled' and old != 'cancelled':
            order.restore_stock()
        elif old == 'cancelled' and new != 'cancelled':
            order.take_stock()
        staff = current_staff(request)
        log_note = reason
        if new == 'shipped' and not log_note and (order.courier or order.tracking_number):
            log_note = ' · '.join(x for x in (order.courier, order.tracking_number and f'Tracking {order.tracking_number}') if x)
        if old == 'cancelled' and new != 'cancelled' and not log_note:
            log_note = 'Order re-opened'
        OrderStatusLog.objects.create(order=order, status=new, changed_by=staff.display_name if staff else '',
                                      note=log_note[:300])


@staff_required
@require_POST
def order_update_status(request, order_id):
    ajax = request.headers.get('X-Requested-With') == 'XMLHttpRequest'
    with transaction.atomic():
        # Held until saved: two people pressing Cancel together must not put the stock back twice
        order = get_object_or_404(Order.objects.select_for_update(), order_id=order_id)
        old = order.status
        new = request.POST.get('status') or old
        problem = ''
        if new not in SETTABLE and new != old:
            problem = 'Choose a valid status.'
        elif new != old and order.payment_status in ('pending', 'failed'):
            problem = 'This order has not been paid, so it cannot be moved.'
        else:
            _change(request, order, new)
    if problem:
        if ajax:
            return JsonResponse({'success': False, 'error': problem}, status=400)
        messages.error(request, problem)
        return redirect('manage:order_detail', order_id=order_id)

    moved = new != old
    mail_note = ''
    if moved and new == 'delivered':
        mail_note = send_review_email(order, request)[1]

    label = STAGE_LABEL.get(order.status, order.status)
    if ajax:
        data = {'success': True, 'status': order.status, 'label': label, 'counts': order_counts(), 'moved': moved, 'mail': mail_note}
        if moved and new in ('delivered', 'cancelled'):
            data['page_url'] = reverse('manage:delivered_orders' if new == 'delivered' else 'manage:cancelled_orders')
            data['page_label'] = 'Delivered' if new == 'delivered' else 'Cancelled'
        nxt = NEXT_STEP.get(order.status)
        data['next'] = {'status': nxt[0], 'label': nxt[1]} if nxt else None
        return JsonResponse(data)
    if moved:
        where = {'delivered': ' It is now on the Delivered page.', 'cancelled': ' It is now on the Cancelled page.'}.get(new, '')
        messages.success(request, f'Order #{order_id} moved to {label}.{where} {mail_note}'.strip())
    else:
        messages.success(request, f'Order #{order_id} saved.')
    nxt = request.POST.get('next', '')
    if nxt.startswith('/manage/'):
        return redirect(nxt)
    return redirect('manage:order_detail', order_id=order_id)


# ─── DELIVERED / CANCELLED ───────────────────────────────────────────────────
def _month_start():
    return timezone.localtime().replace(day=1, hour=0, minute=0, second=0, microsecond=0)


@staff_required
def delivered_orders(request):
    q = request.GET.get('q', '').strip()
    d_from, d_to = _parse_date(request.GET.get('from')), _parse_date(request.GET.get('to'))
    base = _paid().filter(status='delivered')
    qs = _day_range(_search(base, q), 'delivered_at', d_from, d_to).order_by('-delivered_at', '-updated_at')
    page = Paginator(_base_qs(qs), 25).get_page(request.GET.get('page'))
    _decorate(page.object_list)
    for o in page.object_list:
        o.days_taken = (o.delivered_at - o.created_at).days if o.delivered_at else None
    done = [o for o in base.only('created_at', 'delivered_at') if o.delivered_at]
    avg_days = round(sum((o.delivered_at - o.created_at).total_seconds() for o in done) / len(done) / 86400, 1) if done else None
    month = base.filter(delivered_at__gte=_month_start())
    params = request.GET.copy()
    params.pop('page', None)
    return render(request, 'manage/delivered_orders.html', {
        'page': page, 'orders': page.object_list, 'search': q, 'd_from': d_from, 'd_to': d_to,
        'counts': order_counts(), 'qs': params.urlencode(),
        'kpi': {
            'count': base.count(), 'value': base.aggregate(s=Sum('total'))['s'] or 0,
            'month': month.count(), 'month_value': month.aggregate(s=Sum('total'))['s'] or 0,
            'avg_days': avg_days,
        },
    })


@staff_required
def cancelled_orders(request):
    q = request.GET.get('q', '').strip()
    d_from, d_to = _parse_date(request.GET.get('from')), _parse_date(request.GET.get('to'))
    base = _paid().filter(status='cancelled')
    qs = _day_range(_search(base, q), 'updated_at', d_from, d_to).order_by('-updated_at')
    page = Paginator(_base_qs(qs), 25).get_page(request.GET.get('page'))
    _decorate(page.object_list)
    reasons = {}
    for l in OrderStatusLog.objects.filter(status='cancelled', order__in=base).order_by('changed_at'):
        reasons[l.order_id] = l
    for o in page.object_list:
        o.cancel_reason = o.stage_note or ''
        log = reasons.get(o.pk)
        # Which stage it was at before it was cancelled
        before = [l for l in o.status_logs.all() if l.status != 'cancelled' and (not log or l.changed_at <= log.changed_at)]
        o.cancelled_from = STAGE_LABEL.get(before[-1].status) if before else ''
    top = {}
    for l in reasons.values():
        if l.note:
            top[l.note] = top.get(l.note, 0) + 1
    month = base.filter(updated_at__gte=_month_start())
    params = request.GET.copy()
    params.pop('page', None)
    return render(request, 'manage/cancelled_orders.html', {
        'page': page, 'orders': page.object_list, 'search': q, 'd_from': d_from, 'd_to': d_to,
        'counts': order_counts(), 'qs': params.urlencode(),
        'top_reasons': sorted(top.items(), key=lambda x: -x[1])[:4],
        'kpi': {'count': base.count(), 'value': base.aggregate(s=Sum('total'))['s'] or 0, 'month': month.count()},
    })
