"""Emails the shop sends to its customers after they buy, each kept as a CustomerEmail row:

  review  "Thank you, how was it?" when an order is marked delivered
  boost   a product the owner promotes to customers they choose

Nothing here raises: a failed email is kept as 'failed' with the reason."""
import logging
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.db.models import Avg, Count
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone

from .context_processors import contact_details
from .emails import _send_via_brevo
from .models import CustomerEmail, Review, ReviewEmailSettings, UserProfile

logger = logging.getLogger(__name__)
RESEND_AFTER = timedelta(hours=24)


def _url(request, name, *args):
    return request.build_absolute_uri(reverse(name, args=args))


def _picture(request, product):
    img = product.main_image if product else None
    return request.build_absolute_uri(img.image.url) if img else ''


def _ends_in(when, now):
    left = when - now
    if left > timedelta(days=1, hours=12):
        return f'Ends in {-(-left.total_seconds() // 86400):.0f} days'
    if left >= timedelta(hours=2):
        return f'Ends in {int(left.total_seconds() // 3600)} hours'
    return 'Ends soon'


def boost_context(boost, request):
    """What the boost email shows. The offer is left out once it no longer works."""
    p = boost.product
    price = p.deal_price or p.base_price
    mrp = p.compare_price if p.compare_price and p.compare_price > price else None
    ctx = {'boost': boost, 'product': p, 'img': _picture(request, p), 'price': price, 'mrp': mrp,
           'mrp_pct': int((mrp - price) * 100 / mrp) if mrp else 0, 'offer': None}
    agg = p.reviews.filter(status=Review.STATUS_APPROVED).aggregate(a=Avg('rating'), c=Count('id'))
    if agg['c']:
        full = int(round(agg['a']))
        ctx.update(rating=agg['a'], rating_n=agg['c'], stars='★' * full + '☆' * (5 - full))
    offer = boost.live_offer
    if offer and offer.valid_until:
        now = timezone.now()
        after = offer.price_after(price)
        if after < price:
            ctx.update(offer=offer, offer_price=after, saving=price - after, label=boost.offer_label or 'Limited time deal',
                       pct=('{:f}'.format(Decimal(str(offer.discount_value)).normalize()) if offer.discount_type == 'percent' else max(1, round((price - after) * 100 / price))),
                       ends_at=timezone.localtime(offer.valid_until), ends_in=_ends_in(offer.valid_until, now))
    return ctx


def wants_no_offers(user):
    return bool(user and UserProfile.objects.filter(user=user, no_offers=True).exists())


def _send(row, request, subject, template, context, headers=None):
    """Send one row and keep the result on it."""
    try:
        html = render_to_string(template, {
            **context, 'mail': row, 'contact': contact_details(), 'shop_url': _url(request, 'store:home'),
            'go': _url(request, 'store:email_go', row.token), 'stop': _url(request, 'store:email_stop', row.token)})
        ok, error = _send_via_brevo(row.to_email, row.to_name, subject, html, f'{row.kind} email {row.pk}', headers=headers)
    except Exception as e:
        logger.exception('Customer email %s failed', row.pk)
        ok, error = False, f'{type(e).__name__}: {e}'
    now = timezone.now()
    row.tried_at = now
    if ok:
        row.status, row.error, row.sent_at, row.times_sent = CustomerEmail.SENT, '', now, row.times_sent + 1
    else:
        row.status, row.error = CustomerEmail.FAILED, (error or 'Unknown error')[:300]
    row.save(update_fields=['status', 'error', 'sent_at', 'tried_at', 'times_sent'])
    return ok


# ── Review emails ────────────────────────────────────────────────────────────
def items_to_review(order):
    """The order's products this customer has not reviewed yet (each once)."""
    done = set(Review.objects.filter(user=order.user_id, product__isnull=False).values_list('product_id', flat=True)) if order.user_id else set()
    out = {}
    for it in order.items.select_related('product'):
        if it.product_id and it.product_id not in done:
            out.setdefault(it.product_id, it)
    return list(out.values())


def send_review_email(order, request, again=False):
    """Returns (sent, what to tell the owner). Sends once per order; `again` is the
    owner pressing Send."""
    conf = ReviewEmailSettings.current()
    if order.status != 'delivered' or order.payment_status != 'paid':
        return False, 'Only a paid, delivered order can get a review email.'
    if not again and not conf.is_on:
        return False, ''
    to = order.email or (order.user.email if order.user else '')
    if not to or not order.user_id:
        return False, 'This customer has no email address or account.'
    items = items_to_review(order)
    if not items:
        return False, 'The customer has already reviewed this order.'
    row, new = CustomerEmail.objects.get_or_create(
        kind=CustomerEmail.REVIEW, order=order, defaults={'user': order.user, 'to_email': to, 'to_name': order.full_name})
    if not new:
        if not again:
            return False, ''
        if row.status == CustomerEmail.SENT and row.sent_at > timezone.now() - RESEND_AFTER:
            return False, 'This email was sent less than a day ago. Please wait before sending it again.'
        row.to_email, row.to_name = to, order.full_name
        row.save(update_fields=['to_email', 'to_name'])
    ok = _send(row, request, conf.subject, 'emails/review_request.html', {
        'order': order, 'text': conf.message, 'items': [{'it': i, 'img': _picture(request, i.product)} for i in items]})
    return ok, f'Review email sent to {to}.' if ok else f'The review email was not sent. {row.error}'


# ── Product boosts ───────────────────────────────────────────────────────────
def send_boost_batch(boost, request, size=8):
    """Send the next few waiting emails. The page calls this until none are left, so no
    single request runs for long. Returns True when the whole batch failed."""
    rows = boost.emails
    rows.filter(status=CustomerEmail.SENDING, tried_at__lt=timezone.now() - timedelta(minutes=5)).update(
        status=CustomerEmail.FAILED, error='Sending stopped part-way. It may already have arrived.')
    tried = good = 0
    ctx = None
    for row in list(rows.filter(status=CustomerEmail.QUEUED).select_related('user')[:size]):
        # Two open pages must never send the same email twice.
        if not rows.filter(pk=row.pk, status=CustomerEmail.QUEUED).update(status=CustomerEmail.SENDING, tried_at=timezone.now()):
            continue
        if wants_no_offers(row.user):
            rows.filter(pk=row.pk).update(status=CustomerEmail.SKIPPED, error='Asked not to get offers')
            continue
        tried += 1
        stop = _url(request, 'store:email_stop', row.token)
        ctx = ctx or boost_context(boost, request)
        good += _send(row, request, boost.subject, 'emails/product_boost.html', ctx,
            headers={'List-Unsubscribe': f'<{stop}>', 'List-Unsubscribe-Post': 'List-Unsubscribe=One-Click'})
    return bool(tried) and not good


def boost_customers():
    """Every customer with an account, newest buyer first, with what a boost needs to choose them."""
    from django.db.models import Count, F, Max, Q, Sum
    from .models import CartItem, Favorite, Order, OrderItem
    real = Q(orders__payment_status='paid') & ~Q(orders__status='cancelled')
    users = list(User.objects.filter(is_staff=False, is_superuser=False, is_active=True).exclude(profile__is_blocked=True)
                 .annotate(n_orders=Count('orders', filter=real), spent=Sum('orders__total', filter=real), last_order=Max('orders__created_at', filter=real))
                 .order_by(F('last_order').desc(nulls_last=True), '-date_joined'))
    ids = [u.pk for u in users]
    contact = {}
    for uid, email, name in Order.objects.filter(user__in=ids, payment_status='paid').order_by('created_at').values_list('user', 'email', 'full_name'):
        old = contact.get(uid, ('', ''))
        contact[uid] = (email or old[0], name or old[1])
    bought, likes = {}, {}
    for uid, pid in OrderItem.objects.filter(order__user__in=ids, order__payment_status='paid', product__isnull=False).exclude(order__status='cancelled').values_list('order__user', 'product'):
        bought.setdefault(uid, set()).add(pid)
    for uid, pid in list(Favorite.objects.filter(user__in=ids).values_list('user', 'product')) + list(CartItem.objects.filter(cart__user__in=ids).values_list('cart__user', 'product')):
        likes.setdefault(uid, set()).add(pid)
    off = set(UserProfile.objects.filter(user__in=ids, no_offers=True).values_list('user', flat=True))
    last = dict(CustomerEmail.objects.filter(kind=CustomerEmail.BOOST, status=CustomerEmail.SENT, user__in=ids)
                .order_by().values_list('user').annotate(Max('sent_at')))
    week = timezone.now() - timedelta(days=7)
    for u in users:
        u.mail = u.email or contact.get(u.pk, ('', ''))[0]
        u.label = u.get_full_name() or contact.get(u.pk, ('', ''))[1] or u.username
        u.bought, u.likes = sorted(bought.get(u.pk, ())), sorted(likes.get(u.pk, ()))
        u.off, u.last_boost = u.pk in off, last.get(u.pk)
        u.recent = bool(u.last_boost and u.last_boost > week)
        u.can_mail = bool(u.mail) and not u.off
    return users
