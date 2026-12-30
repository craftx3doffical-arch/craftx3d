"""Seller Hub → Products → Add with AI. See listing_ai.py for how a listing is written."""
from django.contrib import messages
from django.http import JsonResponse
from django.urls import reverse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from store.models import Category, HIGHLIGHT_ICONS

from . import access, checks, listing_ai, model3d
from . import costing as calc
from .decorators import staff_required
from .middleware import current_staff
from .models import ApprovalRequest, Filament, ModelEstimate, PrintCosts, ProductDraft

SHAPE_FILES = ('.stl', '.3mf', '.obj')
MAX_FILES = 10                                   # files in one upload
MAX_TOTAL = model3d.MAX_BYTES * 3 // 2           # all of them together (kept on disk; measured one at a time)


def _mb(n):
    return n // 1024 // 1024


def files_problem(files):
    """What is wrong with the chosen 3D files, or ''."""
    if len(files) > MAX_FILES:
        return f'Choose up to {MAX_FILES} files at a time.'
    for f in files:
        if not f.name.lower().endswith(SHAPE_FILES):
            return f'“{f.name[:80]}” is not an STL, 3MF or OBJ file. The AI needs the 3D shape to look at.'
        if f.size > model3d.MAX_BYTES:
            return f'“{f.name[:80]}” is over {_mb(model3d.MAX_BYTES)} MB. Reduce the model and try again.'
    if sum(f.size for f in files) > MAX_TOTAL:
        return f'These files come to more than {_mb(MAX_TOTAL)} MB together. Upload fewer at a time.'
    return ''


def _read(files):
    """A temporary copy of each upload on disk, so waiting files do not fill the server's memory.
    The background work deletes them."""
    import os
    import tempfile
    out = []
    try:
        for f in files:
            fd, path = tempfile.mkstemp(prefix='cx3d-', suffix='.part')
            out.append((f.name, path))
            with os.fdopen(fd, 'wb') as dst:
                for chunk in f.chunks():
                    dst.write(chunk)
    except OSError:
        listing_ai._remove(out)
        raise
    return out


def _file_label(files):
    return (files[0].name if len(files) == 1 else f'{files[0].name} + {len(files) - 1} more')[:255]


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
        'max_mb': _mb(model3d.MAX_BYTES), 'max_files': MAX_FILES, 'max_total_mb': _mb(MAX_TOTAL),
    })


def _upload(request):
    """One file, several products (one per file), or one product printed in several parts."""
    p, files = request.POST, [f for f in request.FILES.getlist('model') if f]
    name = p.get('name', '').strip()[:200]
    separate = len(files) > 1 and p.get('mode') == 'separate'
    problem = ''
    if not listing_ai.enabled():
        problem = 'Add with AI is not turned on yet.'
    elif not files:
        problem = 'Choose the 3D file (STL, 3MF or OBJ).'
    elif files_problem(files):
        problem = files_problem(files)
    elif not name and not separate:
        problem = 'Give the product a name, e.g. “Spiral flower vase”.'
    elif not p.get('licence_ok'):
        problem = 'Tick the box to confirm you may sell prints of this design.' if len(files) == 1 else \
            'Tick the box to confirm you may sell prints of these designs.'
    if problem:
        messages.error(request, problem)
        return redirect('manage:ai_listing')
    from .costing_views import part_name
    notes, who, filament = ' '.join(p.get('notes', '').split())[:600], _who(request), checks.pk(p.get('filament')) or None
    groups = [[f] for f in files] if separate else [files]
    drafts = []
    for group in groups:
        draft = ProductDraft.objects.create(given_name=name if not separate else (part_name(group[0].name) or 'Untitled model'),
                                            notes=notes, file_name=_file_label(group), step='Waiting to start', created_by=who)
        listing_ai.start(draft.pk, _read(group), filament)
        drafts.append(draft)
    if len(drafts) == 1:
        return redirect('manage:ai_listing_detail', pk=drafts[0].pk)
    messages.success(request, f'{len(drafts)} drafts started, one for each file. Each is named from its file name; '
                              f'you can change the name in the product form.')
    return redirect('manage:ai_listing')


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
        status = 'failed' if draft.stuck else draft.status
        return JsonResponse({'status': status, 'step': draft.step,
                             'error': draft.error if not draft.stuck else 'This stopped before it finished. Try again.',
                             'fill': fill_payload(request, draft) if status == ProductDraft.READY else None})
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


def fill_payload(request, draft):
    """What the product form fills in from a finished draft."""
    e = draft.estimate
    out = {'pk': draft.pk, 'listing': draft.result or {}, 'weight': e.weight_g if e else None, 'price': None}
    if e and access.level_for(current_staff(request), 'costing'):
        out['price'] = str(calc.price(e, PrintCosts.current())['price'])
    return out


def form_context(request, prefill, new):
    """The Fill with AI box on the product form."""
    ctx = {'enabled': listing_ai.enabled(), 'can': _can_edit(request), 'estimate': None, 'pictures': False, 'fill': None, 'max_files': MAX_FILES}
    if prefill:
        e = ModelEstimate.objects.filter(pk=prefill['pk']).only('pk', 'name', 'previews', 'file_kind').first()
        if e:
            ctx.update(estimate=e.pk, estimate_name=e.name, pictures=bool(e.previews))
    pk = checks.pk(request.GET.get('draft'))
    if new and pk:
        d = ProductDraft.objects.select_related('estimate').filter(pk=pk, status=ProductDraft.READY).first()
        if d:
            ctx['fill'] = fill_payload(request, d)
    return ctx


@staff_required
@require_POST
def ai_listing_fill(request):
    """Product form → Fill with AI. Starts a draft and answers with where to check on it."""
    p, files = request.POST, [f for f in request.FILES.getlist('model') if f]
    name = ' '.join(p.get('name', '').split())[:200]
    est = None
    if access.level_for(current_staff(request), 'costing'):
        est = ModelEstimate.objects.filter(pk=checks.pk(p.get('estimate'))).first()
    problem = ''
    if not listing_ai.enabled():
        problem = 'Fill with AI is not turned on yet. The owner adds a free GEMINI_API_KEY.'
    elif files and files_problem(files):
        problem = files_problem(files)
    elif not files and not est:
        problem = 'Add the 3D file (STL, 3MF or OBJ) so the AI can see the model.'
    elif not name:
        problem = 'Type the product name first, e.g. “Spiral flower vase”.'
    elif not p.get('licence_ok'):
        problem = 'Tick the box to confirm you may sell prints of this design.'
    if problem:
        return JsonResponse({'ok': False, 'error': problem}, status=400)
    draft = ProductDraft.objects.create(given_name=name, notes=' '.join(p.get('notes', '').split())[:600],
                                        file_name=_file_label(files) if files else est.file_name[:255], estimate=None if files else est,
                                        step='Waiting to start', created_by=_who(request))
    if files:
        listing_ai.start(draft.pk, _read(files), checks.pk(p.get('filament')) or None)
    else:
        listing_ai.start(draft.pk)
    return JsonResponse({'ok': True, 'draft': draft.pk, 'state': reverse('manage:ai_listing_detail', args=[draft.pk]) + '?state=1'})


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
