"""Seller Hub inbox for customer messages: general enquiries (Contact / Help
form) and customization requests (Custom Orders form). Both pages share one
two-pane layout: the list on the left, the open message on the right."""
import csv
import re
from datetime import timedelta
from urllib.parse import quote

from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import Q
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from store.models import Enquiry, Order, StoreSettings

from .decorators import staff_required

STATUS = [('new', 'New'), ('in_progress', 'In progress'), ('resolved', 'Resolved')]
STATUS_LABEL = dict(STATUS)
KINDS = {
    Enquiry.TYPE_GENERAL: {'url': 'manage:enquiries', 'title': 'Enquiries', 'noun': 'message', 'done': 'Resolved',
                           'sub': 'Messages from the Contact and Help forms'},
    Enquiry.TYPE_CUSTOMIZATION: {'url': 'manage:custom_enquiries', 'title': 'Customization Enquiries', 'noun': 'request', 'done': 'Done',
                                 'sub': 'Requests from the Custom Orders form'},
}


def _counts(kind):
    base = Enquiry.objects.filter(enquiry_type=kind)
    c = {k: base.filter(status=k).count() for k, _ in STATUS}
    c['all'] = sum(c.values())
    return c


def _wa_number(phone):
    d = re.sub(r'\D', '', phone or '')
    if len(d) == 10:
        d = '91' + d
    elif len(d) == 11 and d.startswith('0'):
        d = '91' + d[1:]
    return d if 10 <= len(d) <= 15 else ''


def _store_name():
    s = StoreSettings.objects.first()
    return (s.store_name if s else '') or 'CraftX3D'


def _reply_links(e, kind):
    store = _store_name()
    first = (e.full_name or '').split(' ')[0] or 'there'
    if kind == Enquiry.TYPE_CUSTOMIZATION:
        what = f'your customization request{" for " + e.product_names if e.product_names else ""}'
        subject = f'Your customization request — {store}'
    else:
        what = f'your message "{e.subject}"' if e.subject else 'your message'
        subject = f'Re: {e.subject}' if e.subject else f'Your message to {store}'
    body = f'Hi {first},\n\nThank you for {what}.\n\n\n\nRegards,\n{store}'
    wa_text = f'Hi {first}, this is {store} about {what}.'
    wa = _wa_number(e.phone)
    return {
        'mailto': f'mailto:{e.email}?subject={quote(subject)}&body={quote(body)}' if e.email else '',
        'whatsapp': f'https://wa.me/{wa}?text={quote(wa_text)}' if wa else '',
        'tel': 'tel:+' + wa if wa else (f'tel:{e.phone}' if e.phone else ''),
    }


def _history(e):
    """Earlier messages and orders from the same person (matched on email or phone)."""
    who = Q()
    if e.email:
        who |= Q(email__iexact=e.email)
    digits = re.sub(r'\D', '', e.phone or '')[-10:]
    if len(digits) == 10:
        who |= Q(phone__endswith=digits)
    if not who:
        return {'messages': 0, 'orders': 0, 'spent': 0, 'search': ''}
    others = Enquiry.objects.filter(who).exclude(pk=e.pk).count()
    orders = Order.objects.filter(who, payment_status='paid').exclude(status='cancelled')
    return {'messages': others, 'orders': orders.count(), 'spent': sum(o.total for o in orders.only('total')),
            'search': e.email or digits}


def _inbox(request, kind):
    meta = KINDS[kind]
    tab = request.GET.get('status', '')
    if tab not in STATUS_LABEL:
        tab = ''
    q = request.GET.get('q', '').strip()
    sort = 'old' if request.GET.get('sort') == 'old' else 'new'

    base = Enquiry.objects.filter(enquiry_type=kind)
    if kind == Enquiry.TYPE_CUSTOMIZATION:
        base = base.select_related('product').prefetch_related('products', 'products__images', 'product__images')
    qs = base.filter(status=tab) if tab else base
    if q:
        f = (Q(full_name__icontains=q) | Q(email__icontains=q) | Q(phone__icontains=q) | Q(subject__icontains=q)
             | Q(message__icontains=q) | Q(staff_note__icontains=q) | Q(budget__icontains=q))
        if kind == Enquiry.TYPE_CUSTOMIZATION:
            f |= Q(product__name__icontains=q) | Q(products__name__icontains=q)
        qs = qs.filter(f).distinct()
    qs = qs.order_by('created_at' if sort == 'old' else '-created_at')
    page = Paginator(qs, 30).get_page(request.GET.get('page'))

    sel, auto = None, False
    sid = request.GET.get('id', '')
    if sid.isdecimal():
        sel = base.filter(pk=int(sid)).first()
    if not sel and page.object_list:
        sel, auto = page.object_list[0], True

    now = timezone.now()
    counts = _counts(kind)
    oldest = base.filter(status='new').order_by('created_at').values_list('created_at', flat=True).first()
    kpi = {
        'new': counts['new'], 'in_progress': counts['in_progress'],
        'oldest_days': (now - oldest).days if oldest else None, 'oldest': oldest,
        'week': base.filter(created_at__gte=now - timedelta(days=7)).count(),
        'resolved_30': base.filter(status='resolved', updated_at__gte=now - timedelta(days=30)).count(),
    }
    ctx = {
        'kind': kind, 'meta': meta, 'is_custom': kind == Enquiry.TYPE_CUSTOMIZATION,
        'page': page, 'enquiries': page.object_list, 'counts': counts, 'kpi': kpi,
        'tab': tab, 'status_filter': tab or 'all', 'search': q, 'sort': sort, 'statuses': STATUS,
        'sel': sel, 'auto_selected': auto,
        'qs_noid': _qs(request, ('id',)), 'qs_tabless': _qs(request, ('status', 'page', 'id')),
        'qs_nopage': _qs(request, ('page', 'id')),
        'list_url': reverse(meta['url']),
    }
    if sel:
        ctx['links'] = _reply_links(sel, kind)
        ctx['history'] = _history(sel)
        nxt = base.filter(status='new').exclude(pk=sel.pk).order_by('created_at').first()
        ctx['next_new'] = nxt
    return render(request, 'manage/enquiries.html', ctx)


def _qs(request, drop):
    p = request.GET.copy()
    for k in drop:
        p.pop(k, None)
    return p.urlencode()


@staff_required
def enquiries_list(request):
    return _inbox(request, Enquiry.TYPE_GENERAL)


@staff_required
def custom_enquiries_list(request):
    return _inbox(request, Enquiry.TYPE_CUSTOMIZATION)


@staff_required
@require_POST
def enquiry_update_status(request, pk):
    e = get_object_or_404(Enquiry, pk=pk)
    fields = []
    new = request.POST.get('status')
    if new is not None:
        if new not in STATUS_LABEL:
            return JsonResponse({'success': False, 'error': 'Invalid status'}, status=400)
        if new != e.status:
            e.status = new; fields.append('status')
    if 'note' in request.POST:          # an empty note clears it
        note = request.POST.get('note', '')[:4000]
        if note != e.staff_note:
            e.staff_note = note; fields.append('staff_note')
    if fields:
        e.save(update_fields=fields + ['updated_at'])
    return JsonResponse({'success': True, 'status': e.status, 'label': STATUS_LABEL[e.status],
                         'counts': _counts(e.enquiry_type), 'saved_at': timezone.localtime(e.updated_at).strftime('%I:%M %p').lstrip('0')})


@staff_required
@require_POST
def enquiry_delete(request, pk):
    e = get_object_or_404(Enquiry, pk=pk)
    back = reverse(KINDS.get(e.enquiry_type, KINDS[Enquiry.TYPE_GENERAL])['url'])
    e.delete()
    if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
        return JsonResponse({'success': True})
    nxt = request.POST.get('next', '')
    messages.success(request, 'Enquiry deleted.')
    return redirect(nxt if nxt.startswith(back) else back)


def _safe(v):
    """Stop spreadsheet apps treating a cell as a formula."""
    v = '' if v is None else str(v)
    return "'" + v if v[:1] in ('=', '+', '-', '@', '\t', '\r') else v


def _export(kind, filename, header, row):
    response = HttpResponse(content_type='text/csv')
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    w = csv.writer(response)
    w.writerow(header)
    qs = Enquiry.objects.filter(enquiry_type=kind)
    if kind == Enquiry.TYPE_CUSTOMIZATION:
        qs = qs.select_related('product').prefetch_related('products')
    for e in qs:
        w.writerow([_safe(x) for x in row(e)])
    return response


@staff_required
def export_enquiries(request):
    return _export(Enquiry.TYPE_GENERAL, 'enquiries.csv',
                   ['Name', 'Phone', 'Email', 'Subject', 'Message', 'Status', 'Staff note', 'Received'],
                   lambda e: [e.full_name, e.phone, e.email, e.subject, e.message, STATUS_LABEL.get(e.status, e.status),
                              e.staff_note, timezone.localtime(e.created_at).strftime('%d/%m/%Y %H:%M')])


@staff_required
def export_custom_enquiries(request):
    return _export(Enquiry.TYPE_CUSTOMIZATION, 'customization_enquiries.csv',
                   ['Name', 'Phone', 'Email', 'Product', 'Quantity', 'Budget', 'Request', 'Status', 'Staff note', 'Received'],
                   lambda e: [e.full_name, e.phone, e.email, e.product_names, e.quantity or '', e.budget, e.message,
                              STATUS_LABEL.get(e.status, e.status), e.staff_note, timezone.localtime(e.created_at).strftime('%d/%m/%Y %H:%M')])
