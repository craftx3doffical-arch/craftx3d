"""Approvals: the owner's queue of staff changes, and each person's own requests.

A change goes live in two steps: the owner approves it, then the person who sent it
clicks OK. Only exactly what the owner approved can go live; if the item changed in
between, the request goes back to the owner."""
from django.contrib import messages
from django.core.paginator import Paginator
from django.db import transaction
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from . import access, approvals, audit
from .decorators import owner_required, staff_required
from .middleware import client_ip, current_staff
from .models import ApprovalRequest, StaffActivity

TABS = [(ApprovalRequest.PENDING, 'Waiting'), (ApprovalRequest.READY, 'Approved'), (ApprovalRequest.APPROVED, 'Live'),
        (ApprovalRequest.REJECTED, 'Declined')]
# Staff could once withdraw a request; those old ones are listed with the declined ones.
IN_TAB = {k: [k] for k, _ in TABS}
IN_TAB[ApprovalRequest.REJECTED].append(ApprovalRequest.WITHDRAWN)
TYPES = [('create', 'Add'), ('update', 'Edit'), ('delete', 'Delete')]
INLINE = ('image/jpeg', 'image/png', 'image/webp', 'image/gif', 'video/mp4', 'video/webm')


def _mine(request):
    """Requests this person may see: owners all of them, everyone else their own."""
    me = current_staff(request)
    qs = ApprovalRequest.objects.select_related('staff')
    return me, (qs if me.is_owner else qs.filter(staff=me))


def _thumb(req):
    """A picture for the request: a newly sent photo, or the item's current one."""
    f = next((x for x in req.files.all() if x.content_type in INLINE[:4]), None)
    if f and req.action == 'create':
        return 'file', f.pk
    noun, obj = approvals.target(req.url_name, {'pk': req.object_pk}) if req.object_pk.isdecimal() and \
        req.url_name not in ('delete_product_image', 'delete_category_image', 'category_image_cover') else ('', None)
    if obj is not None:
        img = obj.main_image if noun == 'product' else obj.images.first()
        if img and img.image:
            return 'url', img.image.url
    return ('file', f.pk) if f else ('', '')


@staff_required
def approval_list(request):
    me, base = _mine(request)
    start = ApprovalRequest.PENDING
    if not me.is_owner and base.filter(status=ApprovalRequest.READY).exists():
        start = ApprovalRequest.READY               # something is waiting for their OK
    tab = request.GET.get('tab', start)
    if tab not in dict(TABS):
        tab = ApprovalRequest.PENDING
    kind, who, q = request.GET.get('type', ''), request.GET.get('who', ''), request.GET.get('q', '').strip()
    qs = base
    if kind in dict(TYPES):
        qs = qs.filter(action=kind)
    if me.is_owner and who.isdecimal():
        qs = qs.filter(staff_id=who)
    if q:
        qs = qs.filter(title__icontains=q)
    counts = {k: qs.filter(status__in=IN_TAB[k]).count() for k, _ in TABS}
    rows = qs.filter(status__in=IN_TAB[tab]).prefetch_related('files')
    rows = rows.order_by('created_at') if tab == ApprovalRequest.PENDING else rows.order_by('-decided_at', '-created_at')
    page = Paginator(rows.defer('post_data'), 25).get_page(request.GET.get('page'))
    for r in page.object_list:
        r.thumb_kind, r.thumb = _thumb(r)
    if not me.is_owner:
        fresh = set(base.filter(seen=False).values_list('pk', flat=True))
        for r in page.object_list:
            r.is_fresh = r.pk in fresh
        if tab != ApprovalRequest.PENDING:
            base.filter(seen=False, status=tab).update(seen=True)
    keep = request.GET.copy()
    keep.pop('page', None)
    tabless = keep.copy()
    tabless.pop('tab', None)
    people = []
    if me.is_owner:
        people = list(ApprovalRequest.objects.exclude(staff=None).order_by('staff_name').values_list('staff_id', 'staff_name').distinct())
    return render(request, 'manage/approvals.html', {
        'page': page, 'tab': tab, 'tabs': [(k, label, counts[k]) for k, label in TABS], 'types': TYPES, 'kind': kind,
        'who': who, 'people': people, 'q': q, 'qs': keep.urlencode(), 'qs_tabless': tabless.urlencode(),
        'filtered': bool(kind or who or q),
    })


@staff_required
def approval_detail(request, pk):
    me, base = _mine(request)
    req = get_object_or_404(base.prefetch_related('files'), pk=pk)
    live, problem, moved = None, '', False
    if req.is_pending and me.is_owner:
        live = approvals.rehearse(request, req)
        if not live.ok:
            problem = ' '.join(live.notes) or 'This change can no longer be made as it was sent.'
        elif not live.changes:
            problem = 'The store already matches this request, so there is nothing left to change.'
        moved = not problem and live.signature != req.signature
    if not me.is_owner and not req.seen and not req.is_pending:
        ApprovalRequest.objects.filter(pk=req.pk).update(seen=True)
    req.thumb_kind, req.thumb = _thumb(req)
    changes = live.changes if live and not problem else req.changes
    others = (base.filter(status=ApprovalRequest.PENDING, section=req.section, object_pk=req.object_pk).exclude(pk=req.pk)
              if req.is_pending and req.object_pk else [])
    queue = base.filter(status=ApprovalRequest.PENDING).exclude(pk=req.pk).count() if me.is_owner else 0
    return render(request, 'manage/approval_detail.html', {
        'r': req, 'changes': changes, 'problem': problem, 'moved': moved, 'others': others, 'queue': queue,
        'sig': live.signature if live else '', 'files': req.files.all(),
        'section_label': access.SECTION_LABELS.get(req.section, ''),
    })


@staff_required
def approval_file(request, pk, file_pk):
    """A photo or video that is waiting for approval. It is not public yet."""
    _me, base = _mine(request)
    f = get_object_or_404(get_object_or_404(base, pk=pk).files.defer(None), pk=file_pk)
    inline = f.content_type in INLINE
    resp = HttpResponse(bytes(f.data), content_type=f.content_type if inline else 'application/octet-stream')
    resp['X-Content-Type-Options'] = 'nosniff'
    resp['Cache-Control'] = 'private, max-age=600'
    if not inline:
        resp['Content-Disposition'] = 'attachment'
    return resp


@owner_required
@require_POST
def approval_decide(request, pk):
    audit.stop()                    # logged below in clearer words than the automatic log
    request._staff_log = None
    me = current_staff(request)
    req = get_object_or_404(ApprovalRequest, pk=pk)
    yes = request.POST.get('decision') == 'approve'
    if not yes and request.POST.get('decision') != 'reject':
        raise Http404
    if not req.is_pending and not (req.is_ready and not yes):       # an approved change can still be stopped until it is live
        messages.info(request, f'This request was already {req.get_status_display().lower()}.')
        return redirect('manage:approval_detail', pk=pk)
    note = request.POST.get('note', '').strip()[:500]
    sender = req.staff_name
    update = {'status': ApprovalRequest.READY if yes else ApprovalRequest.REJECTED, 'owner_note': note,
              'decided_by': me.display_name, 'decided_at': timezone.now(), 'seen': False}
    if yes:
        live = approvals.rehearse(request, req)
        if not live.ok or not live.changes:
            messages.error(request, 'Not approved. ' + (' '.join(live.notes) or 'This change can no longer be made as it was sent.'))
            return redirect('manage:approval_detail', pk=pk)
        if live.signature != request.POST.get('sig'):
            messages.warning(request, 'Something changed while you were reading. Please check the changes again.')
            return redirect('manage:approval_detail', pk=pk)
        update.update(changes=live.changes, signature=live.signature)       # exactly what may go live
    with transaction.atomic():
        claimed = ApprovalRequest.objects.filter(pk=pk, status=req.status).update(**update)
        if claimed:
            if not yes:
                req.files.all().delete()
            _log(request, me, req, StaffActivity.ACTION_APPROVE if yes else StaffActivity.ACTION_REJECT,
                 f'{"Approved" if yes else "Declined"} {sender}’s request: {req.title}')
    if not claimed:
        messages.info(request, 'This request was already decided.')
    elif yes:
        messages.success(request, f'Approved: {req.title}. It goes live when {sender} clicks OK.')
    else:
        messages.success(request, f'Declined: {req.title}')
    return redirect('manage:approvals')


def _log(request, me, req, action, summary, changes=()):
    StaffActivity.objects.create(
        staff=me, staff_name=me.display_name, staff_role=me.role_label, action=action, section=req.section, summary=summary[:255],
        object_id=req.object_pk, object_repr=req.object_name, changes=list(changes), path=request.path[:255], ip_address=client_ip(request))


@staff_required
@require_POST
def approval_live(request, pk):
    """The sender's OK (or the owner's, if the sender is away): make an approved change live."""
    audit.stop()
    request._staff_log = None
    me, base = _mine(request)
    req = get_object_or_404(base, pk=pk)
    back = redirect('manage:approval_detail', pk=pk)
    if not req.is_ready:
        messages.info(request, 'This is already live.' if req.status == ApprovalRequest.APPROVED else 'The owner has not approved this.')
        return back
    if not access.allows(access.level_for(me, req.section), 'edit'):
        messages.error(request, f'You no longer have Edit access to {access.SECTION_LABELS.get(req.section, "this section")}. Ask the owner.')
        return back
    check = approvals.rehearse(request, req)
    if not check.ok or check.signature != req.signature:
        ApprovalRequest.objects.filter(pk=pk, status=ApprovalRequest.READY).update(
            status=ApprovalRequest.PENDING, decided_by='', decided_at=None, seen=True)
        messages.warning(request, 'This item changed after it was approved, so the request went back to the owner to check again.')
        return back
    out = None
    with transaction.atomic():
        claimed = ApprovalRequest.objects.filter(pk=pk, status=ApprovalRequest.READY).update(status=ApprovalRequest.APPROVED, decided_at=timezone.now(), seen=True)
        if claimed:
            out = approvals.apply(request, req)
            if out.ok and out.changes:
                ApprovalRequest.objects.filter(pk=pk).update(changes=out.changes)
                req.files.all().delete()
                _log(request, me, req, req.action, f'Made live: {req.title} (approved by {req.decided_by})', out.changes)
            else:
                transaction.set_rollback(True)
    if out is not None and not (out.ok and out.changes):
        messages.error(request, 'It could not go live. ' + ' '.join(out.notes))
        return back
    messages.success(request, f'Done. {req.title} is {"finished" if req.action == "delete" else "live now"}.')
    return redirect('manage:approvals')
