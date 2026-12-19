"""Field-level change tracking for the Seller Hub activity log.

While a Seller Hub save (POST) is running, the middleware opens a *collector*.
Model signals add every created / changed / deleted row to it with the old and
new value of each changed field. The middleware then stores it all as one
StaffActivity entry ("Edited product Moon Lamp — Price ₹399 → ₹449").
"""
import json
import threading
from decimal import Decimal

from django.db import models
from django.db.models.signals import pre_save, post_save, post_delete

_local = threading.local()

# Rows that change on their own or hold nothing a person edited
_SKIP_APPS = {'sessions', 'admin', 'contenttypes', 'auth', 'account', 'socialaccount'}
_SKIP_MODELS = {'StaffSession', 'StaffActivity', 'Cart', 'CartItem', 'OrderStatusLog', 'SiteVisit', 'ApprovalRequest', 'ApprovalFile',
                'SecurityEvent', 'CustomerEmail'}
_SKIP_FIELDS = {'updated_at', 'created_at', 'last_login', 'total_logins'}
_SECRET_FIELDS = {'password_hash', 'password'}
MAX_ENTRIES = 80
MAX_VALUE = 240


def start():
    _local.collector = {'entries': [], 'old': {}}


def stop():
    col = getattr(_local, 'collector', None)
    _local.collector = None
    return (col or {}).get('entries', [])


def begin_full():
    """Record whole rows (used by approvals). Returns the collector to put back."""
    outer = getattr(_local, 'collector', None)
    _local.collector = {'entries': [], 'old': {}, 'events': []}
    return outer


def events():
    return _local.collector['events']


def end_full(outer):
    _local.collector = outer


def _event(op, sender, instance, old=None):
    col = _active()
    if col is not None and 'events' in col:
        col['events'].append((op, sender, instance.pk, old, _repr(instance)))


def _active():
    return getattr(_local, 'collector', None)


def _tracked(sender):
    meta = sender._meta
    return not (meta.app_label in _SKIP_APPS or sender.__name__ in _SKIP_MODELS)


def _fields(instance):
    for f in instance._meta.concrete_fields:
        if f.primary_key or f.name in _SKIP_FIELDS:
            continue
        if getattr(f, 'auto_now', False) or getattr(f, 'auto_now_add', False):
            continue
        yield f


def _raw(instance, f):
    v = f.value_from_object(instance)
    if isinstance(f, models.FileField):
        return getattr(v, 'name', v) or ''
    return v


def _show(instance, f, raw, limit=MAX_VALUE):
    """Readable value for the log."""
    if f.name in _SECRET_FIELDS:
        return '••••••'
    if raw is None or raw == '':
        return '—'
    if isinstance(f, models.ForeignKey):
        try:
            obj = getattr(instance, f.name)
            return str(obj)[:limit] if obj is not None else '—'
        except Exception:
            return f'#{raw}'
    if isinstance(f, models.BooleanField):
        return 'Yes' if raw else 'No'
    if f.choices:
        return str(dict(f.flatchoices).get(raw, raw))[:MAX_VALUE]
    if isinstance(f, models.FileField):
        return str(raw).rsplit('/', 1)[-1][:MAX_VALUE]
    if isinstance(raw, Decimal):
        return format(raw.normalize(), 'f') if raw == raw.to_integral() else str(raw)
    if isinstance(raw, (dict, list)):
        try:
            s = json.dumps(raw, ensure_ascii=False, default=str)
        except Exception:
            s = str(raw)
        return s[:MAX_VALUE] + ('…' if len(s) > MAX_VALUE else '')
    if hasattr(raw, 'strftime'):
        try:
            from django.utils import timezone
            if hasattr(raw, 'tzinfo') and raw.tzinfo is not None:
                raw = timezone.localtime(raw)
            return raw.strftime('%d %b %Y, %I:%M %p') if hasattr(raw, 'hour') else raw.strftime('%d %b %Y')
        except Exception:
            pass
    s = str(raw)
    return s[:limit] + ('…' if len(s) > limit else '')


def _json_text(v):
    if v is None or v == '' or v == [] or v == {}:
        return '—'
    if isinstance(v, bool):
        return 'Yes' if v else 'No'
    if isinstance(v, list) and all(isinstance(x, (str, int, float)) for x in v):
        s = ', '.join(str(x) for x in v)
    elif isinstance(v, (dict, list)):
        s = json.dumps(v, ensure_ascii=False, default=str)
    else:
        s = str(v)
    return s[:MAX_VALUE] + ('…' if len(s) > MAX_VALUE else '')


def _json_diff(label, a, b):
    """Settings kept as JSON (e.g. the customization builder): one row per setting that changed."""
    if not b and a:
        return [{'label': label, 'old': f'{len(a)} setting{"s" if len(a) != 1 else ""}', 'new': 'Cleared'}]
    rows = []
    for k in list(a.keys()) + [k for k in b.keys() if k not in a]:
        if a.get(k) != b.get(k):
            name = str(k).replace('_', ' ')
            rows.append({'label': f'{label} › {name[:1].upper() + name[1:]}', 'old': _json_text(a.get(k)), 'new': _json_text(b.get(k))})
    return rows[:20]


def _label(f):
    v = str(f.verbose_name or f.name).replace('_', ' ')
    return v[:1].upper() + v[1:]


def _repr(instance):
    try:
        return str(instance)[:200]
    except Exception:
        return f'{instance._meta.verbose_name} #{instance.pk}'


def _add(entry):
    col = _active()
    if col is not None and len(col['entries']) < MAX_ENTRIES:
        col['entries'].append(entry)


def _on_pre_save(sender, instance, raw=False, **kw):
    col = _active()
    if col is None or raw or not _tracked(sender) or instance.pk is None:
        return
    try:
        old = sender._base_manager.filter(pk=instance.pk).first()
    except Exception:
        old = None
    if old is not None:
        col['old'][(sender.__name__, str(instance.pk))] = old


def _on_post_save(sender, instance, created=False, raw=False, **kw):
    col = _active()
    if col is None or raw or not _tracked(sender):
        return
    model = str(sender._meta.verbose_name).capitalize()
    if created:
        _event('created', sender, instance)
        # New row: list what was filled in (first few fields with a value)
        fields = []
        for f in _fields(instance):
            v = _raw(instance, f)
            if v in (None, '', [], {}) or v is False or f.name in _SECRET_FIELDS:
                continue
            fields.append({'label': _label(f), 'old': '', 'new': _show(instance, f, v)})
            if len(fields) >= 12:
                break
        _add({'model': model, 'object_id': str(instance.pk), 'object': _repr(instance), 'op': 'created', 'fields': fields})
        return
    old = col['old'].pop((sender.__name__, str(instance.pk)), None)
    if old is None:
        return
    _event('updated', sender, instance, old)
    fields = []
    for f in _fields(instance):
        a, b = _raw(old, f), _raw(instance, f)
        if a == b or (a in (None, '') and b in (None, '')):
            continue
        if isinstance(f, models.JSONField) and isinstance(a or {}, dict) and isinstance(b or {}, dict):
            fields.extend(_json_diff(_label(f), a or {}, b or {}))
            continue
        fields.append({'label': _label(f), 'old': _show(old, f, a), 'new': _show(instance, f, b)})
    if fields:
        # A repeat save of the same row in one request: merge into its entry
        for e in (col['entries']):
            if e['op'] == 'updated' and e['model'] == model and e['object_id'] == str(instance.pk):
                seen = {x['label']: x for x in e['fields']}
                for x in fields:
                    if x['label'] in seen:
                        seen[x['label']]['new'] = x['new']
                    else:
                        e['fields'].append(x)
                return
        _add({'model': model, 'object_id': str(instance.pk), 'object': _repr(instance), 'op': 'updated', 'fields': fields})


def _on_post_delete(sender, instance, **kw):
    if _active() is None or not _tracked(sender):
        return
    _event('deleted', sender, instance, instance)
    _add({'model': str(sender._meta.verbose_name).capitalize(), 'object_id': str(instance.pk),
          'object': _repr(instance), 'op': 'deleted', 'fields': []})


pre_save.connect(_on_pre_save, dispatch_uid='manage_audit_pre_save')
post_save.connect(_on_post_save, dispatch_uid='manage_audit_post_save')
post_delete.connect(_on_post_delete, dispatch_uid='manage_audit_post_delete')
