"""Owner approval for changes made by managers and staff.

How it works
------------
1. Someone who is not an owner saves a product or category, or deletes anything.
2. The middleware hands the save to `submit()`. It *rehearses* the normal view
   inside a transaction that is always undone, with file storage switched off.
   The form's own checks still run, and we learn exactly what would change.
3. The form data, the uploaded files and that list of changes are kept as an
   ApprovalRequest. Nothing in the store has changed.
4. The owner opens the request. `rehearse()` runs again, so they see what would
   change *now*. Approving runs the same view for real, as the owner.

An edit only ever writes the fields its sender changed: anything else that moved
in the meantime (for example stock, after an order) keeps its current value.
"""
import copy
import hashlib
import json
import threading

from django.contrib import messages
from django.contrib.messages import constants as levels
from django.core.files.storage import default_storage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import models, transaction
from django.db.models.fields.files import FieldFile
from django.http import JsonResponse, QueryDict
from django.shortcuts import redirect
from django.urls import resolve, reverse
from django.utils.datastructures import MultiValueDict

from . import access, audit

MAX_ROWS = 60        # fields listed per item
MAX_TEXT = 600       # characters shown per value


# ── Which saves need the owner ───────────────────────────────────────────────
def needs_approval(url_name, post):
    """True when this save has to go to the owner first (for everyone but owners)."""
    n = url_name or ''
    section = access.section_for(n)
    if section in ('', 'team'):
        return False
    if n.startswith('ai_listing'):
        return False                      # only drafts; adding one as a product goes to the owner
    if section in ('products', 'categories') or 'delete' in n:
        return True
    if n == 'inventory_update' and 'price' in post:
        return True                       # a price change is a product edit
    return n in ('home_products', 'todays_deals') and post.get('action') == 'remove'


# ── Rehearsal: run a view without keeping anything ───────────────────────────
_local = threading.local()
_real_save, _real_delete = FieldFile.save, FieldFile.delete


def _save(self, name, content, save=True):
    if not getattr(_local, 'no_files', False):
        return _real_save(self, name, content, save)
    self.name = self.field.generate_filename(self.instance, name).replace('\\', '/')
    setattr(self.instance, self.field.attname, self.name)
    self._committed = True
    if save:
        self.instance.save()


def _delete(self, save=True):
    if not getattr(_local, 'no_files', False):
        return _real_delete(self, save)
    if not self:
        return
    self.name = None
    setattr(self.instance, self.field.attname, self.name)
    if save:
        self.instance.save()


_save.alters_data = _delete.alters_data = True


def install():
    """Called once at start-up: file saves and deletes are skipped during a
    rehearsal. Only the thread doing the rehearsal is affected."""
    FieldFile.save, FieldFile.delete = _save, _delete


class _Undo(Exception):
    pass


class Outcome:
    def __init__(self):
        self.response, self.ok, self.changes, self.touched, self.notes = None, False, [], {}, []

    @property
    def signature(self):
        return signature(self.changes)


def signature(changes):
    """Fingerprint of a list of changes (row ids of new items are ignored)."""
    plain = [[c['op'], c['model'], c['object'], '' if c['op'] == 'created' else c['object_id'],
              [[f['label'], f['old'], f['new']] for f in c['fields']]] for c in changes]
    return hashlib.sha256(json.dumps(plain, sort_keys=True).encode()).hexdigest()


def _run(request, call, commit=False, only=None):
    """Run `call()` (a Seller Hub view) and report what it changed.
    Kept only when `commit` is true and the view succeeded."""
    from .models import ApprovalRequest
    out = Outcome()
    store = messages.get_messages(request)
    before = len(store._queued_messages)
    outer = audit.begin_full()
    _local.no_files = not commit
    try:
        with transaction.atomic():
            # Start with a write that matches nothing. SQLite then queues behind other
            # saves here, instead of failing half-way with "database is locked".
            ApprovalRequest.objects.filter(pk=0).update(seen=True)
            out.response = call()
            new = store._queued_messages[before:]
            out.notes = [str(m.message) for m in new if m.level >= levels.WARNING]
            out.ok = _succeeded(out.response) and not out.notes
            out.changes, out.touched = _collect(audit.events(), only)
            if not commit or not out.ok:
                raise _Undo
    except _Undo:
        pass
    finally:
        _local.no_files = False
        audit.end_full(outer)
    if commit or out.ok:
        del store._queued_messages[before:]      # we say what happened in our own words
    return out


def _succeeded(response):
    if response.status_code in (301, 302):
        return True
    if response.status_code == 200 and isinstance(response, JsonResponse):
        try:
            return json.loads(response.content).get('success') is not False
        except (ValueError, AttributeError):
            return False
    return False     # a form shown again with errors, or an error page


# ── What changed, in plain words ─────────────────────────────────────────────
def _words(key):
    s = str(key).replace('_', ' ').strip()
    return s[:1].upper() + s[1:]


def _flat(value, path=()):
    """{'Sizes 2 › Price': '199', …} for settings kept as JSON."""
    out = {}
    if isinstance(value, dict):
        for k, v in value.items():
            out.update(_flat(v, path if k == 'sections' else path + (_words(k),)))
    elif isinstance(value, list) and any(isinstance(x, (dict, list)) for x in value):
        for i, v in enumerate(value, 1):
            base = path[:-1] + (f'{path[-1]} {i}',) if path else (str(i),)
            out.update(_flat(v, base))
    else:
        text = audit._json_text(value)
        if text != '—':
            out[' › '.join(path)] = text[:MAX_TEXT]
    return out


def _is_json(*values):
    return any(isinstance(v, (dict, list)) for v in values)


def _rows(f, old, new):
    """Rows for one field that differs between two saved copies of an item."""
    label = audit._label(f)
    a = audit._raw(old, f) if old is not None else None
    b = audit._raw(new, f)
    if _is_json(a, b):
        fa, fb = _flat(a), _flat(b)
        keys = list(fb) + [k for k in fa if k not in fb]
        return [{'label': f'{label} › {k}' if k else label, 'old': fa.get(k, ''), 'new': fb.get(k, '')}
                for k in keys if fa.get(k) != fb.get(k)]
    show = lambda o, v: '' if o is None or v in (None, '') else audit._show(o, f, v, MAX_TEXT)
    return [{'label': label, 'old': show(old, a), 'new': show(new, b)}]


def _photo(instance):
    """The stored file name of a product or category photo (they have no name of their own)."""
    if instance is None or instance._meta.model_name not in ('productimage', 'categoryimage'):
        return ''
    return str(instance.image or '').replace('\\', '/')


def _photo_url(name):
    try:
        return default_storage.url(name) if name else ''
    except Exception:
        return ''


def _differs(f, old, new):
    a, b = audit._raw(old, f), audit._raw(new, f)
    return a != b and not (a in (None, '') and b in (None, ''))


def _collect(events, only):
    """Turn recorded saves into a tidy list, comparing what is really stored.
    `only` ({model:pk: [field names]}) limits an edit to the fields its sender changed."""
    order, seen = [], {}
    for op, model, pk, old, text in events:
        key = f'{model._meta.label_lower}:{pk}'
        e = seen.get(key)
        if e is None:
            e = seen[key] = {'op': op, 'model': model, 'pk': pk, 'old': old, 'text': text}
            order.append(key)
        elif op == 'deleted':
            e['op'] = 'gone' if e['op'] == 'created' else 'deleted'
            e['text'] = text
    changes, touched = [], {}
    for key in order:
        e = seen[key]
        model, pk = e['model'], e['pk']
        fields = []
        if e['op'] == 'gone':
            continue
        if e['op'] != 'deleted':
            now = model._base_manager.filter(pk=pk).first()
            if now is None:
                continue
            if e['op'] == 'updated':
                diff = [f for f in audit._fields(now) if _differs(f, e['old'], now)]
                if only is not None:
                    keep = only.get(key, [])
                    back = [f for f in diff if f.name not in keep]
                    if back:
                        model._base_manager.filter(pk=pk).update(**{f.attname: f.value_from_object(e['old']) for f in back})
                        diff = [f for f in diff if f.name in keep]
                if not diff:
                    continue
                touched[key] = [f.name for f in diff]
                for f in diff:
                    fields += _rows(f, e['old'], now)
            else:
                for f in audit._fields(now):
                    v = audit._raw(now, f)
                    if v in (None, '', [], {}) or v == f.get_default() or f.name in ('slug',) or \
                            _photo(now) and f.name in ('image', 'display_order'):
                        continue
                    if isinstance(f, models.ForeignKey) and any(k.endswith(f':{v}') and k in seen for k in order[:order.index(key)]):
                        continue       # "Product: Moon Lamp" on each of Moon Lamp's own new photos
                    fields += _rows(f, None, now)
            e['text'] = audit._repr(now)
        photo = _photo(e['old'] if e['op'] == 'deleted' else now)
        if photo:
            e['text'] = photo.rsplit('/', 1)[-1]
        changes.append({'op': e['op'], 'model': _words(model._meta.verbose_name), 'object_id': str(pk),
                        'object': e['text'], 'fields': fields[:MAX_ROWS], 'more': max(0, len(fields) - MAX_ROWS),
                        'pic': _photo_url(photo) if e['op'] == 'deleted' else ''})
    return changes[:80], touched


# ── Replaying a stored request ───────────────────────────────────────────────
def _replay_call(request, req):
    """The stored save as a view call, made by whoever is signed in on `request`."""
    match = resolve(req.path)
    r = copy.copy(request)
    r.META = {k: v for k, v in request.META.items() if k not in ('HTTP_X_REQUESTED_WITH', 'HTTP_ACCEPT')}
    if req.is_ajax:
        r.META['HTTP_X_REQUESTED_WITH'] = 'XMLHttpRequest'
    r.__dict__.pop('headers', None)
    r.method, r.path, r.path_info, r.resolver_match = 'POST', req.path, req.path, match
    r.GET = QueryDict('')
    post = QueryDict(mutable=True)
    for k, vals in req.post_data:
        post.setlist(k, vals)
    post._mutable = False
    files = MultiValueDict()
    for f in req.files.all():
        files.appendlist(f.field, SimpleUploadedFile(f.name, bytes(f.data), f.content_type))
    r._post, r._files = post, files
    return lambda: match.func(r, *match.args, **match.kwargs)


def _only(req):
    return req.touched if req.url_name.endswith('_edit') else None


def rehearse(request, req):
    """What approving this request would change right now. Nothing is kept."""
    return _guarded(lambda: _run(request, _replay_call(request, req), only=_only(req)))


def apply(request, req):
    """Make the change for real. Returns the Outcome; nothing is kept unless `.ok`."""
    return _guarded(lambda: _run(request, _replay_call(request, req), commit=True, only=_only(req)))


def _guarded(job):
    """A request can outlive the thing it was about: report that, don't crash."""
    from django.http import Http404
    try:
        return job()
    except Http404:
        out = Outcome()
        out.notes = ['This item no longer exists, so the change cannot be made.']
        return out


# ── Sending a request ────────────────────────────────────────────────────────
_VERB = {'create': 'Add', 'update': 'Edit', 'delete': 'Delete'}


def _verb(url_name, changes, post):
    ops = {c['op'] for c in changes}
    if 'image' in url_name and 'delete' in url_name:
        return 'update'
    if 'delete' in url_name or post.get('action') in ('delete', 'remove'):
        return 'delete'
    if url_name.endswith('_add') and 'created' in ops:
        return 'create'
    return 'update'


def target(url_name, kwargs):
    """(noun, object) the save is about, for products, categories and their photos."""
    from store.models import Category, CategoryImage, Product, ProductImage
    pk = kwargs.get('pk')
    if not pk:
        return '', None
    if url_name == 'delete_product_image':
        img = ProductImage.objects.filter(pk=pk).select_related('product').first()
        return 'product', img.product if img else None
    if url_name in ('delete_category_image', 'category_image_cover'):
        img = CategoryImage.objects.filter(pk=pk).select_related('category').first()
        return 'category', img.category if img else None
    if url_name.startswith('product_') and access.section_for(url_name) == 'products' or url_name == 'inventory_update':
        return 'product', Product.objects.filter(pk=pk).first()
    if url_name.startswith('category_'):
        return 'category', Category.objects.filter(pk=pk).first()
    return '', None


def _title(url_name, verb, changes, noun, obj):
    """e.g. 'Edit product: Moon Lamp', 'Hide product: Moon Lamp', 'Delete 4 products'."""
    main = changes[0]
    if obj is not None:
        name = obj.name
    else:
        noun, name = main['model'].lower(), main['object']
        same = [c for c in changes if c['model'] == main['model'] and c['op'] == main['op']]
        if len(same) > 1 and url_name == 'product_bulk':
            return f'{_VERB[verb]} {len(same)} products', '', 'products'
    word = _VERB[verb]
    if url_name in ('product_toggle', 'category_toggle'):
        shown = any(f['new'] == 'Yes' for c in changes for f in c['fields'])
        word = 'Show' if shown else 'Hide'
    tail = {'delete_product_image': ' (remove a photo)', 'delete_category_image': ' (remove an image)',
            'category_image_cover': ' (change the cover)', 'category_move': ' (change the order)',
            'inventory_update': ' (price)'}.get(url_name, '')
    return f'{word} {noun}{tail}: {name}'[:255], name, noun


def submit(request, staff, section, url_name, view_func, args, kwargs):
    """Middleware hook: rehearse a save by a non-owner and file it for approval.
    Returns the response to send back."""
    from .middleware import client_ip
    from .models import ApprovalFile, ApprovalRequest, StaffActivity
    noun, obj = target(url_name, kwargs)
    out = _run(request, lambda: view_func(request, *args, **kwargs))
    as_json = (isinstance(out.response, JsonResponse) or request.headers.get('Sec-Fetch-Dest') == 'empty'
               or request.headers.get('X-Requested-With') == 'XMLHttpRequest')
    if not out.ok:
        return out.response              # the form's own errors, exactly as before

    def reply(text, status='success', pk=None):
        if as_json:
            return JsonResponse({'success': False, 'pending': True, 'message': text, 'error': text,
                                 'url': reverse('manage:approval_detail', args=[pk]) if pk else ''}, status=202)
        getattr(messages, status)(request, text)
        return redirect(out.response['Location'])

    if not out.changes:
        return reply('Nothing was changed, so there is nothing to approve.', 'info')
    sig = out.signature
    twin = ApprovalRequest.objects.filter(status__in=[ApprovalRequest.PENDING, ApprovalRequest.READY], path=request.path, signature=sig).first()
    if twin and twin.is_ready:
        return reply('The owner already approved this. Open My requests and click OK to make it live.', 'info', twin.pk)
    if twin:
        return reply('This is already waiting for the owner to approve.', 'info', twin.pk)

    verb = _verb(url_name, out.changes, request.POST)
    title, name, noun = _title(url_name, verb, out.changes, noun, obj)
    post = [[k, v] for k, v in request.POST.lists() if k != 'csrfmiddlewaretoken']
    with transaction.atomic():
        req = ApprovalRequest.objects.create(
            staff=staff, staff_name=staff.display_name, staff_role=staff.role_label, section=section, action=verb,
            title=title, object_name=name[:200], url_name=url_name, path=request.path[:255],
            object_pk=str((obj.pk if obj is not None else kwargs.get('pk')) or '')[:40],
            post_data=post, is_ajax=request.headers.get('X-Requested-With') == 'XMLHttpRequest',
            changes=out.changes, touched=out.touched, signature=sig)
        for field, uploads in request.FILES.lists():
            for f in uploads:
                f.seek(0)
                ApprovalFile.objects.create(request=req, field=field, name=f.name[:200], size=f.size,
                                            content_type=(f.content_type or '')[:100], data=f.read())
        StaffActivity.objects.create(
            staff=staff, staff_name=staff.display_name, staff_role=staff.role_label, action=StaffActivity.ACTION_REQUEST,
            section=section, summary=f'Asked the owner to approve: {title}'[:255], object_type=noun[:60],
            object_id=req.object_pk, object_repr=name[:200], changes=out.changes, path=request.path[:255],
            ip_address=client_ip(request))
    return reply(f'Sent to the owner for approval: {title}. Once they approve it, click OK to make it live.', pk=req.pk)
