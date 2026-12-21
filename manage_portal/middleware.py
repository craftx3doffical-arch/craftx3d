"""Seller Hub access control, attendance "last seen" and the activity log."""
from django.contrib import messages
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.utils import timezone

from store.guard import client_ip

from . import access, approvals, audit, security


def current_staff(request):
    """The signed-in Seller Hub account (cached on the request), or None."""
    if hasattr(request, '_staff_cache'):
        return request._staff_cache
    staff = None
    sid = request.session.get('staff_id') if hasattr(request, 'session') else None
    if sid and request.session.get('staff_logged_in'):
        from .models import StaffUser
        staff = StaffUser.objects.filter(pk=sid, is_active=True).first()
        if staff and request.session.get('staff_key') != staff.session_key:
            staff = None       # the password was changed after this sign-in
    request._staff_cache = staff
    return staff


# What a POST to each kind of page means, for the log wording
def _verb(url_name, entries):
    n = url_name or ''
    ops = {e['op'] for e in entries}
    if 'delete' in n or (ops == {'deleted'}):
        return 'delete'
    if n.endswith('_add') or (ops and ops <= {'created'}):
        return 'create'
    return 'update'


_VERB_WORDS = {'create': 'Added', 'update': 'Edited', 'delete': 'Deleted'}


def _summary(verb, section, url_name, entries, obj_repr):
    sec = access.SECTION_LABELS.get(section, '').lower() or 'settings'
    what = obj_repr or (entries[0]['object'] if entries else '')
    n = url_name or ''
    special = {
        'order_status': 'Updated order status', 'review_approve': 'Approved a review',
        'review_reject': 'Rejected a review', 'customer_block': 'Changed a customer\'s block status',
        'inventory_update': 'Updated stock', 'resend_order_email': 'Re-sent an order email',
        'sync_payments': 'Synced payments', 'review_toggle_feature': 'Changed a featured review',
        'review_email_send': 'Sent a review email', 'review_email_settings': 'Changed the review email',
    }
    head = special.get(n)
    if not head:
        if n.endswith('_toggle') or n.endswith('toggle_status') or 'toggle' in n:
            head = f'Switched a {sec[:-1] if sec.endswith("s") else sec} on/off'
        else:
            noun = 'team member' if section == 'team' else ((entries[0].get('model') or '').lower() if entries else '')
            if not noun:
                noun = sec[:-1] if sec.endswith('s') and sec != 'settings' else sec
            head = f'{_VERB_WORDS[verb]} {noun}'
    return (f'{head}: {what}' if what else head)[:255]


class StaffAccessMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if not request.path.startswith('/manage/'):
            response = self.get_response(request)
            try:
                security.watch(request, response)
            except Exception:
                pass   # watching must never break the store
            return response
        request._staff_log = None
        response = self.get_response(request)
        kind = security.attack_kind(request.path, request.META.get('QUERY_STRING', ''))
        if kind and not current_staff(request):
            security.record(request, kind, path=request.get_full_path(), status=response.status_code)
        elif getattr(request, '_no_login', None) is not None:
            security.record(request, 'no_login', section=request._no_login, status=response.status_code)
        log = getattr(request, '_staff_log', None)
        if log is not None:
            entries = audit.stop()
            if response.status_code < 400:
                self._save_log(request, log, entries)
        return response

    def process_view(self, request, view_func, view_args, view_kwargs):
        if not request.path.startswith('/manage/'):
            return None
        match = getattr(request, 'resolver_match', None)
        if not match or match.namespace != 'manage':
            return None
        staff = current_staff(request)
        if staff is None:
            if match.url_name not in ('login', 'logout', 'checkout', 'dashboard'):
                request._no_login = access.section_for(match.url_name) or ''      # recorded once the answer is known
            return None   # the view's own @staff_required sends them to the login page

        # Keep the session role in step with the account (owner may change it)
        if request.session.get('staff_role') != staff.role:
            request.session['staff_role'] = staff.role
        self._touch_session(request, staff)

        url_name = match.url_name
        section = access.section_for(url_name)
        level = access.level_for(staff, section)
        needed = access.needed_level(url_name, request.method)
        request.staff = staff
        request.staff_section = section
        request.staff_level = level

        if not access.allows(level, needed):
            return self._deny(request, staff, section, level, needed, url_name)

        if request.method == 'POST' and not staff.is_owner and approvals.needs_approval(url_name, request.POST):
            return approvals.submit(request, staff, section, url_name, view_func, view_args, view_kwargs)

        if request.method == 'POST' and url_name not in ('login', 'logout', 'checkout'):
            audit.start()
            request._staff_log = {'staff': staff, 'section': section, 'url_name': url_name,
                                  'kwargs': dict(view_kwargs or {})}
        return None

    # ── helpers ──
    def _touch_session(self, request, staff):
        from .models import StaffSession
        now = timezone.now()
        sid = request.session.get('staff_session_id')
        last = request.session.get('staff_seen_at', 0)
        if sid and now.timestamp() - last < 60:
            return
        updated = 0
        if sid:
            updated = StaffSession.objects.filter(pk=sid, staff=staff, check_out__isnull=True).update(last_seen=now)
        if not updated:
            # Signed in before attendance existed, or the session was closed: start one
            s = StaffSession.objects.create(staff=staff, check_in=now, last_seen=now, ip_address=client_ip(request),
                                            device=_device(request))
            request.session['staff_session_id'] = s.pk
        request.session['staff_seen_at'] = now.timestamp()

    def _deny(self, request, staff, section, level, needed, url_name):
        label = access.SECTION_LABELS.get(section, 'this page')
        security.record(request, 'access', staff=staff, section=section,
                        detail=f'Has {access.LEVEL_LABELS[level]} in {label}; this needs {access.LEVEL_LABELS[needed]}')
        if request.method == 'POST':
            from .models import StaffActivity
            StaffActivity.objects.create(
                staff=staff, staff_name=staff.display_name, staff_role=staff.role_label,
                action=StaffActivity.ACTION_DENIED, section=section,
                summary=(f'Blocked: tried to block someone in {label} (needs Full access)' if needed == 'full' and level else
                         f'Blocked: tried to save changes in {label} (needs Edit access)' if level else
                         f'Blocked: tried to change {label} (no access)')[:255],
                path=request.path[:255], ip_address=client_ip(request))
        if level and needed == 'full':
            msg = f'You can view and edit {label}, but not block. Ask the owner for Full access.'
        elif level:
            msg = f'You have view-only access to {label}. Ask the owner if you need to make changes.'
        else:
            msg = f"You don't have access to {label}."
        wants_json = (request.headers.get('X-Requested-With') == 'XMLHttpRequest'
                      or 'application/json' in request.headers.get('Accept', ''))
        if wants_json:
            return JsonResponse({'success': False, 'error': msg, 'message': msg}, status=403)
        if request.method == 'POST' and level:
            messages.error(request, msg)
            back = request.META.get('HTTP_REFERER') or ''
            return redirect(back if back.startswith(request.build_absolute_uri('/')) else 'manage:dashboard')
        return render(request, 'manage/no_access.html', {'section_label': label, 'message': msg}, status=403)

    def _save_log(self, request, log, entries):
        from .models import StaffActivity
        staff, section, url_name, kwargs = log['staff'], log['section'], log['url_name'], log['kwargs']
        if not entries and not any(w in (url_name or '') for w in ('delete', 'status', 'approve', 'reject', 'block', 'toggle', 'email', 'sync')):
            return   # nothing actually changed (e.g. a form saved with no edits)
        verb = _verb(url_name, entries)
        obj_id = str(kwargs.get('pk') or kwargs.get('order_id') or '')
        main = next((e for e in entries if obj_id and e['object_id'] == obj_id), entries[0] if entries else None)
        obj_repr = main['object'] if main else ''
        try:
            StaffActivity.objects.create(
                staff=staff, staff_name=staff.display_name, staff_role=staff.role_label,
                action={'create': StaffActivity.ACTION_CREATE, 'delete': StaffActivity.ACTION_DELETE}.get(verb, StaffActivity.ACTION_UPDATE),
                section=section, summary=_summary(verb, section, url_name, entries, obj_repr),
                object_type=(main or {}).get('model', '')[:60], object_id=(obj_id or (main or {}).get('object_id', ''))[:40],
                object_repr=obj_repr[:200], changes=entries, path=request.path[:255], ip_address=client_ip(request))
        except Exception:
            pass   # never break a save because the log could not be written


def _device(request):
    ua = request.META.get('HTTP_USER_AGENT', '')
    os_ = ('Android' if 'Android' in ua else 'iPhone' if 'iPhone' in ua else 'iPad' if 'iPad' in ua
           else 'Windows' if 'Windows' in ua else 'Mac' if 'Mac OS' in ua else 'Linux' if 'Linux' in ua else '')
    br = ('Edge' if 'Edg/' in ua else 'Chrome' if 'Chrome/' in ua else 'Firefox' if 'Firefox/' in ua
          else 'Safari' if 'Safari/' in ua else '')
    return ' · '.join(x for x in (br, os_) if x)[:120] or 'Unknown device'
