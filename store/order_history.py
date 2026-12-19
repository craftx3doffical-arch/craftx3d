"""What a customer sees of their orders. An order exists for the customer only once
its payment is confirmed; anything else is a payment that did not go through."""
from datetime import timedelta

from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.utils import timezone

OPEN = ('pending', 'printing', 'shipped')
TABS = [('all', 'All orders'), ('open', 'On the way'), ('delivered', 'Delivered'), ('cancelled', 'Cancelled')]
STEPS = [('pending', 'Order confirmed'), ('printing', 'Being made'), ('shipped', 'Shipped'), ('delivered', 'Delivered')]
PERIODS = [('', 'Any time'), ('30', 'Last 30 days'), ('180', 'Last 6 months')]


def _day(dt):
    d = timezone.localtime(dt)
    return f'{d.day} {d:%b %Y}'


def describe(order):
    """Adds the customer's wording to an order: headline, line under it, tone and steps."""
    times = order.stage_times()
    when = _day(times[order.status]) if times.get(order.status) else ''
    on = f' on {when}' if when else ''
    amount = f'₹{order.total:,.2f}'.replace('.00', '')
    if order.status == 'delivered':
        head, sub, tone = f'Delivered{on}', 'Your order has been delivered.', 'ok'
    elif order.status == 'cancelled':
        tone, head = 'bad', f'Cancelled{on}'
        sub = (f'{amount} has been refunded to your original payment method.' if order.payment_status == 'refunded'
               else f'Your refund of {amount} will go to your original payment method.')
    elif order.status == 'shipped':
        head, sub, tone = f'Shipped{on}', 'Your parcel is on the way.', 'go'
    elif order.status == 'printing':
        head, sub, tone = 'Being made', 'We are making your order now.', 'go'
    else:
        head, sub, tone = 'Order confirmed', 'Payment received. We will start making it soon.', 'go'
    order.head, order.sub, order.tone = head, sub, tone
    keys = [k for k, _ in STEPS]
    at = keys.index(order.status) if order.status in keys else -1
    order.step_rows = [{
        'label': label, 'state': 'done' if i < at or order.status == 'delivered' else 'now' if i == at else '',
        'at': order.created_at if k == 'pending' else times.get(k) if i <= at else None,
    } for i, (k, label) in enumerate(STEPS)]
    return order


def listing(user, params):
    """Everything the My Orders page needs, from the address's tab, q, when and page."""
    from .models import Order, Review
    base = Order.confirmed_for(user)
    groups = {'all': Q(), 'open': Q(status__in=OPEN), 'delivered': Q(status='delivered'), 'cancelled': Q(status='cancelled')}
    counts = base.aggregate(**{f'n_{k}': Count('pk', filter=q) if q else Count('pk') for k, q in groups.items()})
    tab = params.get('tab') if params.get('tab') in groups else 'all'
    q = params.get('q', '').strip()[:80]
    years = [d.year for d in base.order_by().dates('created_at', 'year', order='DESC')]
    periods = PERIODS + [(str(y), str(y)) for y in years]
    when = params.get('when', '')
    if when not in dict(periods):
        when = ''
    rows = base.filter(groups[tab])
    if when in ('30', '180'):
        rows = rows.filter(created_at__gte=timezone.now() - timedelta(days=int(when)))
    elif when:
        rows = rows.filter(created_at__year=int(when))
    if q:
        hit = Order.objects.filter(user=user).filter(
            Q(order_id__icontains=q.lstrip('#')) | Q(items__product_name__icontains=q)).values('pk')
        rows = rows.filter(pk__in=hit)
    page = Paginator(rows.order_by('-created_at').prefetch_related('items__product', 'status_logs'), 10).get_page(params.get('page'))
    reviewed = set(Review.objects.filter(user=user, product__isnull=False).values_list('product_id', flat=True))
    for order in page:
        describe(order)
        order.rows = list(order.items.all())
        for it in order.rows:
            it.can_rate = order.status == 'delivered' and it.product_id and it.product_id not in reviewed
    return {
        'orders': page, 'tab': tab, 'q': q, 'when': when, 'periods': periods, 'total': counts['n_all'],
        'tabs': [(k, label, counts[f'n_{k}']) for k, label in TABS], 'filtered': bool(q or when or tab != 'all'),
    }
