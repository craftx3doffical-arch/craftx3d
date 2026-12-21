"""Review emails (sent when an order is delivered) and product boosts."""
import secrets
from datetime import timedelta

from django.conf import settings
from django.contrib import messages
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Exists, OuterRef, Q, Subquery
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from store.customer_mail import boost_customers, send_boost_batch, send_review_email
from store.models import Coupon, CustomerEmail, Order, OrderItem, Product, ProductBoost, Review, ReviewEmailSettings

from . import checks
from .coupon_views import CODE_RE
from .decorators import staff_required
from .middleware import current_staff
from .views import _parse_local_datetime

BOOST_MAX = 300      # customers in one boost
OFFER_DAYS = 4       # how long a new boost offer lasts unless the owner changes it
OFFER_LABEL = 'Limited time deal'


def _new_code():
    """A code nobody can guess, e.g. DEAL-7KQ2M."""
    abc = 'ABCDEFGHJKMNPQRSTUVWXYZ23456789'
    while True:
        code = 'DEAL-' + ''.join(secrets.choice(abc) for _ in range(6))
        if not Coupon.objects.filter(code__iexact=code).exists():
            return code


def _offer_form(post, coupon=None):
    """What the offer boxes hold, for showing them again."""
    if post is None:
        if coupon:
            return {'on': True, 'type': coupon.discount_type, 'value': coupon.discount_value,
                    'days': OFFER_DAYS, 'label': '', 'code': coupon.code, 'once': coupon.once_per_customer,
                    'max_uses': coupon.max_uses, 'ends': timezone.localtime(coupon.valid_until).strftime('%Y-%m-%dT%H:%M') if coupon.valid_until else ''}
        return {'on': False, 'type': 'percent', 'value': '10', 'days': OFFER_DAYS, 'label': OFFER_LABEL, 'code': '', 'once': True, 'max_uses': '', 'ends': ''}
    return {'on': post.get('offer_on') == '1', 'type': post.get('offer_type', 'percent'), 'value': post.get('offer_value', '').strip()[:12],
            'days': post.get('offer_days', '').strip()[:4], 'label': post.get('offer_label', '').strip()[:40],
            'code': post.get('offer_code', '').strip()[:30], 'once': post.get('offer_once') == '1',
            'max_uses': post.get('offer_max_uses', '').strip()[:9], 'ends': post.get('offer_ends', '').strip()[:20]}


def _read_offer(post, product, coupon=None, n_people=0):
    """Fill a coupon (new, or the boost's own) from the offer boxes. Returns (coupon, error)."""
    price = product.deal_price or product.base_price
    kind = post.get('offer_type')
    kind = kind if kind in (Coupon.DISCOUNT_PERCENT, Coupon.DISCOUNT_FLAT) else Coupon.DISCOUNT_PERCENT
    value = checks.money(post.get('offer_value'))
    if not value or value <= 0:
        return None, 'Enter how much the offer takes off.'
    if kind == Coupon.DISCOUNT_PERCENT and value > 90:
        return None, 'An offer can take off at most 90%.'
    one = price - (price * value / 100 if kind == Coupon.DISCOUNT_PERCENT else value)
    if one < 1:
        return None, f'The offer must leave a price of at least ₹1 (the price is ₹{price:,.2f}).'
    now = timezone.now()
    if coupon is None:
        code = (post.get('offer_code') or '').replace(' ', '').upper()[:30] or _new_code()
        if not CODE_RE.match(code):
            return None, 'Offer code: use 3–30 letters or numbers (dashes and underscores are fine).'
        if Coupon.objects.filter(code__iexact=code).exists():
            return None, f'There is already a coupon called {code}.'
        days = checks.whole(post.get('offer_days'), OFFER_DAYS, 1, 30)
        coupon = Coupon(code=code, product=product, is_secret=True, valid_from=now, valid_until=now + timedelta(days=days),
                        min_order_value=0, max_uses=n_people)
    else:
        try:
            ends = _parse_local_datetime(post.get('offer_ends'))
        except ValueError:
            ends = None
        if not ends:
            return None, 'Choose when the offer ends.'
        coupon.valid_until = ends
        coupon.max_uses = checks.whole(post.get('offer_max_uses'), coupon.max_uses, 0, 1000000)
    coupon.discount_type, coupon.discount_value = kind, value
    coupon.once_per_customer = post.get('offer_once') == '1'
    coupon.is_active = True
    coupon.description = f'Boost offer: {product.name}'[:200]
    return coupon, ''

TABS = [('', 'All delivered'), ('waiting', 'Waiting for review'), ('reviewed', 'Reviewed'), ('notsent', 'Not sent'), ('failed', 'Failed')]


def _mail_ready():
    return bool(settings.BREVO_API_KEY)


# ── Review emails ────────────────────────────────────────────────────────────
def _delivered():
    mail = CustomerEmail.objects.filter(order=OuterRef('pk'), kind=CustomerEmail.REVIEW)
    return (Order.objects.filter(payment_status='paid', status='delivered')
            .annotate(mail_status=Subquery(mail.values('status')[:1]), mail_sent=Subquery(mail.values('sent_at')[:1]),
                      has_review=Exists(OrderItem.objects.filter(order=OuterRef('pk'), product__reviews__user=OuterRef('user')))))


@staff_required
def review_emails(request):
    tests = {'': Q(), 'reviewed': Q(has_review=True), 'waiting': Q(has_review=False, mail_sent__isnull=False),
             'notsent': Q(mail_status__isnull=True, has_review=False), 'failed': Q(mail_status=CustomerEmail.FAILED)}
    show, q = request.GET.get('show', ''), request.GET.get('q', '').strip()[:80]
    show = show if show in tests else ''
    base = _delivered()
    counts = {k: base.filter(t).count() for k, t in tests.items()}
    rows = base.filter(tests[show])
    if q:
        rows = rows.filter(Q(full_name__icontains=q) | Q(email__icontains=q) | Q(order_id__icontains=q.lstrip('#')))
    page = Paginator(rows.order_by('-delivered_at', '-updated_at').select_related('user').prefetch_related('items__product__images'), 25).get_page(request.GET.get('page'))
    orders = list(page)
    mails = {m.order_id: m for m in CustomerEmail.objects.filter(kind=CustomerEmail.REVIEW, order__in=orders)}
    given = {}
    for r in Review.objects.filter(user__in=[o.user_id for o in orders if o.user_id], product__isnull=False).order_by('created_at'):
        given[(r.user_id, r.product_id)] = r
    for o in orders:
        o.mail = mails.get(o.pk)
        o.lines = list(o.items.all())
        o.given = list({r.pk: r for r in (given.get((o.user_id, i.product_id)) for i in o.lines) if r}.values())
        o.todo = len({i.product_id for i in o.lines if i.product_id}) - len(o.given)
    sent = CustomerEmail.objects.filter(kind=CustomerEmail.REVIEW, sent_at__isnull=False)
    n_sent, n_open = sent.count(), sent.filter(clicked_at__isnull=False).count()
    n_back = base.filter(has_review=True, mail_sent__isnull=False).count()
    params = request.GET.copy()
    params.pop('page', None)
    return render(request, 'manage/review_emails.html', {
        'page': page, 'orders': orders, 'show': show, 'tabs': [(k, label, counts[k]) for k, label in TABS], 'search': q, 'qs': params.urlencode(),
        'kpi': {'sent': n_sent, 'opened': n_open, 'reviewed': n_back, 'rate': round(n_back * 100 / n_sent) if n_sent else 0},
        'conf': ReviewEmailSettings.current(), 'mail_ready': _mail_ready(),
    })


@staff_required
@require_POST
def review_email_settings(request):
    conf = ReviewEmailSettings.current()
    subject, message = request.POST.get('subject', '').strip(), request.POST.get('message', '').strip()
    if not subject or not message:
        messages.error(request, 'Write a subject and a message first.')
    else:
        conf.is_on, conf.subject, conf.message = request.POST.get('is_on') == 'on', subject[:150], message[:1000]
        conf.save()
        messages.success(request, 'Saved. ' + ('Customers get this email when you mark an order delivered.' if conf.is_on else 'Automatic review emails are off.'))
    return redirect('manage:review_emails')


@staff_required
@require_POST
def review_email_send(request, order_id):
    order = get_object_or_404(Order, order_id=order_id)
    ok, note = send_review_email(order, request, again=True)
    (messages.success if ok else messages.error)(request, note)
    nxt = request.POST.get('next', '')
    return redirect(nxt if nxt.startswith('/manage/') else 'manage:review_emails')


# ── Product boosts ───────────────────────────────────────────────────────────
def _with_bought(emails):
    """Marks emails whose customer bought the product after getting it."""
    later = (OrderItem.objects.filter(product=OuterRef('boost__product'), order__user=OuterRef('user'), order__payment_status='paid',
                                      order__created_at__gt=OuterRef('sent_at')).exclude(order__status='cancelled'))
    return emails.annotate(bought=Exists(later))


def _numbers(boosts):
    rows = (_with_bought(CustomerEmail.objects.filter(boost__in=boosts)).order_by().values('boost').annotate(
        total=Count('pk'), sent=Count('pk', filter=Q(status=CustomerEmail.SENT)), opened=Count('pk', filter=Q(clicked_at__isnull=False)),
        failed=Count('pk', filter=Q(status=CustomerEmail.FAILED)), skipped=Count('pk', filter=Q(status=CustomerEmail.SKIPPED)),
        waiting=Count('pk', filter=Q(status__in=[CustomerEmail.QUEUED, CustomerEmail.SENDING])), n_bought=Count('pk', filter=Q(bought=True))))
    found = {r.pop('boost'): r for r in rows}
    zero = dict.fromkeys(('total', 'sent', 'opened', 'failed', 'skipped', 'waiting', 'n_bought'), 0)
    return {b.pk: found.get(b.pk, zero) for b in boosts}


@staff_required
def boost_list(request):
    page = Paginator(ProductBoost.objects.select_related('product').prefetch_related('product__images'), 25).get_page(request.GET.get('page'))
    rows = list(page)
    nums = _numbers(rows)
    for b in rows:
        b.n = nums[b.pk]
    mails = CustomerEmail.objects.filter(kind=CustomerEmail.BOOST)
    return render(request, 'manage/boosts.html', {
        'page': page, 'boosts': rows, 'mail_ready': _mail_ready(),
        'kpi': {'boosts': page.paginator.count, 'sent': mails.filter(status=CustomerEmail.SENT).count(),
                'opened': mails.filter(clicked_at__isnull=False).count(), 'bought': _with_bought(mails).filter(bought=True).count()},
    })


@staff_required
def boost_new(request):
    products = list(Product.objects.filter(is_active=True).prefetch_related('images').order_by('name'))
    people = boost_customers()
    form = {'product': request.GET.get('product', ''), 'subject': '', 'message': 'We thought you might like this.', 'picked': set()}
    offer = _offer_form(None)
    if request.method == 'POST':
        offer = _offer_form(request.POST)
        form = {'product': request.POST.get('product', ''), 'subject': request.POST.get('subject', '').strip()[:150],
                'message': request.POST.get('message', '').strip()[:1000], 'picked': {int(i) for i in request.POST.getlist('customer') if i.isdecimal()}}
        product = next((p for p in products if str(p.pk) == form['product']), None)
        chosen = [u for u in people if u.pk in form['picked'] and u.can_mail]
        error = ('Choose a product to boost.' if not product else 'Choose at least one customer.' if not chosen
                 else f'Choose {BOOST_MAX} customers or fewer.' if len(chosen) > BOOST_MAX
                 else 'Write a subject and a message.' if not form['subject'] or not form['message'] else '')
        coupon = None
        if not error and offer['on']:
            coupon, error = _read_offer(request.POST, product, n_people=len(chosen))
        if error:
            messages.error(request, error)
        else:
            staff = current_staff(request)
            with transaction.atomic():
                if coupon:
                    coupon.save()
                boost = ProductBoost.objects.create(product=product, product_name=product.name, subject=form['subject'], message=form['message'],
                                                    created_by=staff.display_name if staff else '', coupon=coupon,
                                                    offer_label=offer['label'] or OFFER_LABEL)
                CustomerEmail.objects.bulk_create([CustomerEmail(kind=CustomerEmail.BOOST, boost=boost, user=u, to_email=u.mail, to_name=u.label) for u in chosen])
            return redirect('manage:boost_detail', pk=boost.pk)
    return render(request, 'manage/boost_form.html', {
        'products': products, 'people': people, 'form': form, 'offer': offer, 'boost_max': BOOST_MAX, 'mail_ready': _mail_ready(), 'n_ok': sum(u.can_mail for u in people),
        'n_buyers': sum(u.n_orders > 0 for u in people)})


@staff_required
def boost_detail(request, pk):
    boost = get_object_or_404(ProductBoost.objects.select_related('product', 'coupon'), pk=pk)
    c = boost.coupon
    paid = (Order.objects.filter(coupon_code=c.code, payment_status='paid').exclude(status='cancelled').count() if c else 0)
    return render(request, 'manage/boost_detail.html', {
        'boost': boost, 'n': _numbers([boost])[boost.pk], 'mail_ready': _mail_ready(), 'offer': _offer_form(None, c),
        'offer_paid': paid, 'now': timezone.now(),
        'rows': _with_bought(boost.emails.select_related('user')).order_by('to_name', 'pk')})


@staff_required
@require_POST
def boost_offer(request, pk):
    """Add, change or stop the boost's limited-time offer."""
    boost = get_object_or_404(ProductBoost.objects.select_related('product', 'coupon'), pk=pk)
    back = redirect('manage:boost_detail', pk=pk)
    if not boost.product:
        messages.error(request, 'This product was deleted, so it cannot have an offer.')
        return back
    c = boost.coupon if boost.coupon and boost.coupon.product_id == boost.product_id else None
    if request.POST.get('do') == 'stop':
        if c:
            Coupon.objects.filter(pk=c.pk).update(is_active=False)
            messages.success(request, f'Offer {c.code} is stopped. The code no longer works.')
        return back
    n = boost.emails.count()
    coupon, error = _read_offer(request.POST, boost.product, c, n_people=n)
    if error:
        messages.error(request, error)
        return back
    label = request.POST.get('offer_label', '').strip()[:40] or OFFER_LABEL
    with transaction.atomic():
        coupon.save()
        boost.coupon, boost.offer_label = coupon, label
        boost.save(update_fields=['coupon', 'offer_label'])
    messages.success(request, f'Offer {coupon.code} is saved.' + (' Emails already sent still show the old offer.' if c and boost.emails.filter(status=CustomerEmail.SENT).exists() else ''))
    return back


@staff_required
@require_POST
def boost_send(request, pk):
    """Sends the next few; the boost page calls it until nothing is waiting."""
    boost = get_object_or_404(ProductBoost.objects.select_related('product'), pk=pk)
    if not boost.product:
        return JsonResponse({'success': False, 'error': 'This product was deleted.'}, status=400)
    stopped = send_boost_batch(boost, request)
    n = _numbers([boost])[boost.pk]
    return JsonResponse({'success': True, 'stopped': stopped, **n})


@staff_required
@require_POST
def boost_retry(request, pk):
    boost = get_object_or_404(ProductBoost, pk=pk)
    boost.emails.filter(status=CustomerEmail.FAILED).update(status=CustomerEmail.QUEUED, error='', tried_at=timezone.now())
    return redirect('manage:boost_detail', pk=pk)
