"""Seller Hub: Help FAQs and the policy pages (Terms, Privacy, Refund, Shipping,
Custom Order Policy, Product Disclaimer).

Every one of them is a list of sections (a title + text, an on/off switch and a
position), so one set of views and one template serve all seven pages. Each
page keeps its own url names (``terms_add``, ``privacy_edit`` ...) so the
access rules in ``access.py`` and old links keep working.
"""
from django.contrib import messages
from django.db import transaction
from django.db.models import Max
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from store.models import (
    HelpFAQ, TermsCondition, PrivacyPolicy, RefundPolicy, ShippingPolicy,
    CustomOrderPolicy, ProductDisclaimer,
)
from . import access
from .decorators import staff_required
from .middleware import current_staff

TITLE_MAX = 300
BODY_MAX = 20000

_POLICY = dict(
    is_faq=False, section='policies', parent='Policies', noun='section',
    f_title='title', f_body='content', l_title='Section title', l_body='Text',
    ph_body='Write this part of the policy in plain words. Each new line stays a new line on the store.',
)

KINDS = {
    'faqs': dict(
        model=HelpFAQ, p='faq', list='faqs', title='Help FAQs', icon='chat',
        is_faq=True, section='pages', parent='Pages', noun='question',
        f_title='question', f_body='answer', l_title='Question', l_body='Answer',
        ph_title='e.g. How long does delivery take?',
        ph_body='Answer in a few short lines, the way you would reply on WhatsApp.',
        sub='Questions and answers on the Help Centre page',
        store='store:help', store_label='Help Centre',
        hero='How can we help?', empty_store='',
        empty_why='The Help Centre shows only the contact form until you add questions. '
                  'Good first ones: delivery time, payment options, custom orders, returns.',
    ),
    'terms': dict(
        _POLICY, model=TermsCondition, p='terms', list='terms', title='Terms & Conditions', icon='file',
        ph_title='e.g. Orders & payment',
        sub='Linked from the signup form — customers tick “I agree” to create an account',
        store='store:terms', store_label='Terms page',
        hero='Please read these terms carefully before using CraftX3D.',
        empty_store='Our terms & conditions will be published here soon.',
        empty_why='New customers must tick “I agree to the Terms & Conditions” to sign up, '
                  'but the page they open is empty right now.',
    ),
    'privacy': dict(
        _POLICY, model=PrivacyPolicy, p='privacy', list='privacy', title='Privacy Policy', icon='lock',
        ph_title='e.g. Information we collect',
        sub='Linked from the signup form and the site footer',
        store='store:privacy', store_label='Privacy page',
        hero='Your privacy matters to us. Here’s how we handle your data.',
        empty_store='Our privacy policy will be published here soon.',
        empty_why='The signup form asks customers to agree to this policy, and payment '
                  'providers usually ask for one too.',
    ),
    'refund': dict(
        _POLICY, model=RefundPolicy, p='refund', list='refund', title='Refund Policy', icon='refresh',
        ph_title='e.g. Cancelling an order',
        sub='Shown in the footer as “Cancellation & Refunds”',
        store='store:refund', store_label='Refund page',
        hero='Everything you need to know about cancellations, refunds, and replacements.',
        empty_store='Our refund policy will be published here soon.',
        empty_why='Customers look for this before paying, and payment providers usually ask for it.',
    ),
    'shipping': dict(
        _POLICY, model=ShippingPolicy, p='shipping', list='shipping', title='Shipping Policy', icon='truck',
        ph_title='e.g. Delivery times',
        sub='Delivery times and charges, linked from the site footer',
        store='store:shipping', store_label='Shipping page',
        hero='Delivery timelines, charges, and everything shipping-related.',
        empty_store='Our shipping policy will be published here soon.',
        empty_why='Customers check delivery times and charges here before they order.',
    ),
    'custom_order_policy': dict(
        _POLICY, model=CustomOrderPolicy, p='custom_order_policy', list='custom_order_policy',
        title='Custom Order Policy', icon='palette',
        ph_title='e.g. Approving your design',
        sub='How custom and personalised orders work, linked from the site footer',
        store='store:custom_order_policy', store_label='Custom Order Policy page',
        hero='How custom and personalized orders are handled, from request to delivery.',
        empty_store='Our custom order policy will be published here soon.',
        empty_why='Explain design approval, advance payment and changes before customers send a custom request.',
    ),
    'product_disclaimer': dict(
        _POLICY, model=ProductDisclaimer, p='product_disclaimer', list='product_disclaimer',
        title='Product Disclaimer', icon='shield',
        ph_title='e.g. Colours and finish',
        sub='Notes on colour, size and finish of 3D-printed items, linked from the footer',
        store='store:product_disclaimer', store_label='Product Disclaimer page',
        hero='Important notes on colour, size, and material variation for 3D-printed products.',
        empty_store='Our product disclaimer will be published here soon.',
        empty_why='Small layer lines and colour differences are normal in 3D printing — saying so here avoids disputes.',
    ),
}


def _k(kind):
    k = dict(KINDS[kind])
    k['key'] = kind
    k['list_url'] = reverse('manage:' + k['list'])
    k['add_url'] = reverse('manage:%s_add' % k['p'])
    # /manage/terms/  -> /manage/terms/<pk>/edit/ etc.
    k['base'] = k['list_url']
    k['store_url'] = reverse(k['store'])
    return k


def _is_ajax(request):
    return request.headers.get('X-Requested-With') == 'XMLHttpRequest'


def _level(request, k):
    return access.level_for(current_staff(request), k['section'])


def _stamp(obj):
    return getattr(obj, 'updated_at', None) or getattr(obj, 'created_at', None)


def _row(k, obj):
    title = getattr(obj, k['f_title'])
    body = getattr(obj, k['f_body'])
    return {
        'pk': obj.pk, 'title': title, 'body': body, 'active': obj.is_active,
        'order': obj.display_order, 'updated': _stamp(obj),
        'words': len(body.split()),
    }


def _ordered(model):
    return model.objects.order_by('display_order', 'id')


def section_list(request, kind):
    k = _k(kind)
    rows = [_row(k, o) for o in _ordered(k['model'])]
    live = [r for r in rows if r['active']]
    words = sum(r['words'] for r in live)
    stamps = [r['updated'] for r in rows if r['updated']]
    stats = {
        'total': len(rows), 'live': len(live), 'hidden': len(rows) - len(live),
        'words': words, 'minutes': max(1, round(words / 200)) if words else 0,
        'updated': max(stamps) if stamps else None,
    }
    data = [{'pk': r['pk'], 'title': r['title'], 'body': r['body'], 'active': r['active']} for r in rows]
    return render(request, 'manage/content_sections.html', {
        'k': k, 'rows': rows, 'stats': stats, 'rows_json': data,
        'edit': _level(request, k), 'title_max': TITLE_MAX, 'body_max': BODY_MAX,
    })


def _read(request, k, obj=None):
    """(title, body, errors) from the POSTed form."""
    title = (request.POST.get(k['f_title'], '') or '').strip()
    body = (request.POST.get(k['f_body'], '') or '').replace('\r\n', '\n').strip()
    errors = {}
    if not title:
        errors[k['f_title']] = 'Enter the %s.' % k['l_title'].lower()
    elif len(title) > TITLE_MAX:
        errors[k['f_title']] = 'Keep it under %d characters.' % TITLE_MAX
    if not body:
        errors[k['f_body']] = 'Enter the %s.' % k['l_body'].lower()
    elif len(body) > BODY_MAX:
        errors[k['f_body']] = 'That is too long — split it into two %ss.' % k['noun']
    if not errors and k['is_faq']:
        dup = k['model'].objects.filter(question__iexact=title)
        if obj is not None:
            dup = dup.exclude(pk=obj.pk)
        if dup.exists():
            errors[k['f_title']] = 'This question is already in the list.'
    return title, body, errors


def _int_or(value, fallback):
    try:
        return max(0, min(100000, int(str(value).strip())))
    except (TypeError, ValueError):
        return fallback


def _fail(request, k, errors):
    msg = next(iter(errors.values()))
    if _is_ajax(request):
        return JsonResponse({'success': False, 'errors': errors, 'message': msg}, status=400)
    messages.error(request, msg)
    return redirect(k['list_url'])


def section_add(request, kind):
    k = _k(kind)
    if request.method != 'POST':
        return redirect(k['list_url'])
    title, body, errors = _read(request, k)
    if errors:
        return _fail(request, k, errors)
    model = k['model']
    last = model.objects.aggregate(m=Max('display_order'))['m']
    end = (last or 0) + 10
    obj = model()
    setattr(obj, k['f_title'], title)
    setattr(obj, k['f_body'], body)
    obj.display_order = _int_or(request.POST.get('display_order'), end) if request.POST.get('display_order') else end
    obj.is_active = 'is_active' in request.POST
    obj.save()
    label = 'Question added.' if k['is_faq'] else 'Section added.'
    if _is_ajax(request):
        return JsonResponse({'success': True, 'id': obj.pk, k['f_title']: title, 'message': label})
    messages.success(request, label)
    return redirect(k['list_url'])


def section_edit(request, kind, pk):
    k = _k(kind)
    obj = get_object_or_404(k['model'], pk=pk)
    if request.method != 'POST':
        if _is_ajax(request):
            r = _row(k, obj)
            return JsonResponse({'id': obj.pk, k['f_title']: r['title'], k['f_body']: r['body'],
                                 'display_order': obj.display_order, 'is_active': obj.is_active})
        return redirect(k['list_url'])
    title, body, errors = _read(request, k, obj)
    if errors:
        return _fail(request, k, errors)
    setattr(obj, k['f_title'], title)
    setattr(obj, k['f_body'], body)
    if request.POST.get('display_order'):
        obj.display_order = _int_or(request.POST.get('display_order'), obj.display_order)
    obj.is_active = 'is_active' in request.POST
    obj.save()
    label = 'Question saved.' if k['is_faq'] else 'Section saved.'
    if _is_ajax(request):
        return JsonResponse({'success': True, 'id': obj.pk, 'message': label})
    messages.success(request, label)
    return redirect(k['list_url'])


def section_delete(request, kind, pk):
    k = _k(kind)
    get_object_or_404(k['model'], pk=pk).delete()
    label = 'Question deleted.' if k['is_faq'] else 'Section deleted.'
    if _is_ajax(request):
        return JsonResponse({'success': True, 'message': label})
    messages.success(request, label)
    return redirect(k['list_url'])


def section_toggle(request, kind, pk):
    k = _k(kind)
    obj = get_object_or_404(k['model'], pk=pk)
    want = request.POST.get('is_active')
    obj.is_active = (want in ('1', 'true', 'on')) if want is not None else not obj.is_active
    obj.save(update_fields=['is_active'] + (['updated_at'] if hasattr(obj, 'updated_at') else []))
    return JsonResponse({'success': True, 'is_active': obj.is_active})


def section_move(request, kind, pk):
    """Move one section up or down (or to a position); renumbers 10, 20, 30…"""
    k = _k(kind)
    model = k['model']
    with transaction.atomic():
        items = list(_ordered(model).select_for_update())
        idx = next((i for i, o in enumerate(items) if o.pk == pk), None)
        if idx is None:
            return JsonResponse({'success': False, 'message': 'That section no longer exists.'}, status=404)
        d = request.POST.get('dir', '')
        if d == 'up':
            to = idx - 1
        elif d == 'down':
            to = idx + 1
        elif d == 'top':
            to = 0
        elif d == 'bottom':
            to = len(items) - 1
        else:
            to = _int_or(request.POST.get('to'), idx)
        to = max(0, min(len(items) - 1, to))
        obj = items.pop(idx)
        items.insert(to, obj)
        for n, o in enumerate(items, start=1):
            if o.display_order != n * 10:
                o.display_order = n * 10
                model.objects.filter(pk=o.pk).update(display_order=n * 10)
    return JsonResponse({'success': True, 'order': [o.pk for o in items]})


# ── url-facing views: same names as before, one set per page ─────────────────
def _make(kind):
    @staff_required
    def list_view(request):
        return section_list(request, kind)

    @staff_required
    def add_view(request):
        return section_add(request, kind)

    @staff_required
    def edit_view(request, pk):
        return section_edit(request, kind, pk)

    @staff_required
    @require_POST
    def delete_view(request, pk):
        return section_delete(request, kind, pk)

    @staff_required
    @require_POST
    def toggle_view(request, pk):
        return section_toggle(request, kind, pk)

    @staff_required
    @require_POST
    def move_view(request, pk):
        return section_move(request, kind, pk)

    return list_view, add_view, edit_view, delete_view, toggle_view, move_view


(faqs_list, faq_add, faq_edit, faq_delete, faq_toggle, faq_move) = _make('faqs')
(terms_list, terms_add, terms_edit, terms_delete, terms_toggle, terms_move) = _make('terms')
(privacy_list, privacy_add, privacy_edit, privacy_delete, privacy_toggle, privacy_move) = _make('privacy')
(refund_list, refund_add, refund_edit, refund_delete, refund_toggle, refund_move) = _make('refund')
(shipping_list, shipping_add, shipping_edit, shipping_delete, shipping_toggle, shipping_move) = _make('shipping')
(custom_order_policy_list, custom_order_policy_add, custom_order_policy_edit, custom_order_policy_delete,
 custom_order_policy_toggle, custom_order_policy_move) = _make('custom_order_policy')
(product_disclaimer_list, product_disclaimer_add, product_disclaimer_edit, product_disclaimer_delete,
 product_disclaimer_toggle, product_disclaimer_move) = _make('product_disclaimer')
