"""Review emails (sent when an order is delivered) and product boosts."""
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
from store.models import CustomerEmail, Order, OrderItem, Product, ProductBoost, Review, ReviewEmailSettings

from .decorators import staff_required
from .middleware import current_staff

BOOST_MAX = 300      # customers in one boost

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
    if request.method == 'POST':
        form = {'product': request.POST.get('product', ''), 'subject': request.POST.get('subject', '').strip()[:150],
                'message': request.POST.get('message', '').strip()[:1000], 'picked': {int(i) for i in request.POST.getlist('customer') if i.isdecimal()}}
        product = next((p for p in products if str(p.pk) == form['product']), None)
        chosen = [u for u in people if u.pk in form['picked'] and u.can_mail]
        error = ('Choose a product to boost.' if not product else 'Choose at least one customer.' if not chosen
                 else f'Choose {BOOST_MAX} customers or fewer.' if len(chosen) > BOOST_MAX
                 else 'Write a subject and a message.' if not form['subject'] or not form['message'] else '')
        if error:
            messages.error(request, error)
        else:
            staff = current_staff(request)
            with transaction.atomic():
                boost = ProductBoost.objects.create(product=product, product_name=product.name, subject=form['subject'], message=form['message'],
                                                    created_by=staff.display_name if staff else '')
                CustomerEmail.objects.bulk_create([CustomerEmail(kind=CustomerEmail.BOOST, boost=boost, user=u, to_email=u.mail, to_name=u.label) for u in chosen])
            return redirect('manage:boost_detail', pk=boost.pk)
    return render(request, 'manage/boost_form.html', {
        'products': products, 'people': people, 'form': form, 'boost_max': BOOST_MAX, 'mail_ready': _mail_ready(), 'n_ok': sum(u.can_mail for u in people),
        'n_buyers': sum(u.n_orders > 0 for u in people)})


@staff_required
def boost_detail(request, pk):
    boost = get_object_or_404(ProductBoost.objects.select_related('product'), pk=pk)
    return render(request, 'manage/boost_detail.html', {
        'boost': boost, 'n': _numbers([boost])[boost.pk], 'mail_ready': _mail_ready(),
        'rows': _with_bought(boost.emails.select_related('user')).order_by('to_name', 'pk')})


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
