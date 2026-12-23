"""Seller Hub → Products → Add with AI. See listing_ai.py for how a listing is written."""
from django.contrib import messages
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from store.models import Category, HIGHLIGHT_ICONS

from . import access, checks, listing_ai, model3d
from . import costing as calc
from .decorators import staff_required
from .middleware import current_staff
from .models import ApprovalRequest, Filament, PrintCosts, ProductDraft

SHAPE_FILES = ('.stl', '.3mf', '.obj')


def _who(request):
    s = current_staff(request)
    return s.display_name if s else ''


def _can_edit(request):
    return access.level_for(current_staff(request), 'products') in ('edit', 'full')


@staff_required
def ai_listing(request):
    if request.method == 'POST':
        return _upload(request)
    drafts = ProductDraft.objects.select_related('product').defer('previews', 'result')[:30]
    from .costing_views import _default_filament
    return render(request, 'manage/ai_listing.html', {
        'drafts': drafts, 'enabled': listing_ai.enabled(), 'can_edit': _can_edit(request),
        'filaments': Filament.objects.filter(is_active=True), 'default_filament': _default_filament(),
        'max_mb': model3d.MAX_BYTES // 1024 // 1024,
    })


def _upload(request):
    p, f = request.POST, request.FILES.get('model')
    name = p.get('name', '').strip()[:200]
    problem = ''
    if not listing_ai.enabled():
        problem = 'Add with AI is not turned on yet.'
    elif not f:
        problem = 'Choose the 3D file (STL, 3MF or OBJ).'
    elif not f.name.lower().endswith(SHAPE_FILES):
        problem = 'Use an STL, 3MF or OBJ file. The AI needs the 3D shape to look at.'
    elif f.size > model3d.MAX_BYTES:
        problem = f'This file is over {model3d.MAX_BYTES // 1024 // 1024} MB. Reduce the model and try again.'
    elif not name:
        problem = 'Give the product a name, e.g. “Spiral flower vase”.'
    elif 'licence_ok' not in p:
        problem = 'Tick the box to confirm you may sell prints of this design.'
    if problem:
        messages.error(request, problem)
        return redirect('manage:ai_listing')
    draft = ProductDraft.objects.create(given_name=name, notes=' '.join(p.get('notes', '').split())[:600], file_name=f.name[:255],
                                        step='Waiting to start', created_by=_who(request))
    listing_ai.start(draft.pk, f.name, f.read(model3d.MAX_BYTES + 1), checks.pk(p.get('filament')) or None)
    return redirect('manage:ai_listing_detail', pk=draft.pk)


def _sent_to_owner(draft):
    """The staff member already asked the owner to add this listing."""
    for r in ApprovalRequest.objects.filter(url_name='product_add', status__in=(ApprovalRequest.PENDING, ApprovalRequest.READY)).only('post_data', 'status', 'pk'):
        if any(k == 'ai_draft' and str(draft.pk) in v for k, v in r.post_data or []):
            return r
    return None


@staff_required
def ai_listing_detail(request, pk):
    draft = get_object_or_404(ProductDraft.objects.select_related('estimate', 'product'), pk=pk)
    if request.GET.get('state'):
        return JsonResponse({'status': 'failed' if draft.stuck else draft.status, 'step': draft.step,
                             'error': draft.error if not draft.stuck else 'This stopped before it finished. Try again.'})
    e, price = draft.estimate, None
    see_costs = access.level_for(current_staff(request), 'costing')
    if e and see_costs:
        price = calc.price(e, PrintCosts.current())
    r = draft.result or {}
    return render(request, 'manage/ai_listing_detail.html', {
        'draft': draft, 'r': r, 'e': e, 'price': price, 'can_edit': _can_edit(request),
        'categories': Category.objects.filter(is_active=True).order_by('name'),
        'highlight_icons': HIGHLIGHT_ICONS, 'sent': _sent_to_owner(draft) if draft.status == ProductDraft.READY else None,
        'is_owner': bool(current_staff(request) and current_staff(request).is_owner),
        'stuck': draft.stuck, 'enabled': listing_ai.enabled(),
    })


@staff_required
@require_POST
def ai_listing_retry(request, pk):
    draft = get_object_or_404(ProductDraft, pk=pk)
    if draft.status == ProductDraft.USED or (draft.status == ProductDraft.WORKING and not draft.stuck):
        return redirect('manage:ai_listing_detail', pk=pk)
    if not draft.can_retry:
        messages.error(request, 'The 3D file could not be read, so upload it again.')
        return redirect('manage:ai_listing')
    ProductDraft.objects.filter(pk=pk).update(status=ProductDraft.WORKING, step='Waiting to start', error='', started_at=timezone.now(), finished_at=None)
    listing_ai.start(pk)
    return redirect('manage:ai_listing_detail', pk=pk)


@staff_required
@require_POST
def ai_listing_discard(request, pk):
    draft = get_object_or_404(ProductDraft, pk=pk)
    draft.delete()
    messages.success(request, f'Draft “{draft.given_name}” removed. Its measurements stay in Print costs.')
    return redirect('manage:ai_listing')


def link_draft(request, product):
    """Product form saved a new product that started as an AI draft."""
    pk = checks.pk(request.POST.get('ai_draft'))
    if pk:
        draft = ProductDraft.objects.filter(pk=pk, product__isnull=True).first()
        if draft:
            ProductDraft.objects.filter(pk=draft.pk).update(product=product, status=ProductDraft.USED)
            if draft.estimate_id:
                from .models import ModelEstimate
                ModelEstimate.objects.filter(pk=draft.estimate_id, product__isnull=True).update(product=product)
