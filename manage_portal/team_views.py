"""Seller Hub: sign-in by role, check-in / check-out, and the owner's Team pages
(people and their access, attendance, activity log)."""
from datetime import datetime, timedelta

from django.contrib import messages
from django.contrib.auth.hashers import make_password
from django.contrib.auth.models import User
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db.models import Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from store.guard import SignInLimit

from . import access, security
from .decorators import SESSION_KEYS, owner_required, staff_required
from .middleware import _device, client_ip, current_staff
from .models import StaffActivity, StaffSession, StaffUser
from .utils import safe_csv

LOGIN_TABS = [
    ('owner', 'Owner', 'Full control of the store and the team'),
    ('manager', 'Manager', 'Runs day-to-day work with the access the owner gave'),
    ('staff', 'Staff', 'Works on the sections the owner assigned'),
]


def _log(staff, action, summary, request, section=''):
    StaffActivity.objects.create(staff=staff, staff_name=staff.display_name, staff_role=staff.role_label,
                                 action=action, section=section, summary=summary[:255],
                                 path=request.path[:255], ip_address=client_ip(request))


def _end_session(request, reason):
    sid = request.session.get('staff_session_id')
    if sid:
        StaffSession.objects.filter(pk=sid, check_out__isnull=True).update(check_out=timezone.now(), end_reason=reason)


def _known_staff(username):
    """The account whose sign-in was tried (which does not mean that person tried it)."""
    return StaffUser.objects.filter(username__iexact=username).first() if username else None


def _password_problem(password, username):
    """Why this password is too easy to guess, or ''."""
    try:
        validate_password(password, User(username=username))
    except ValidationError as e:
        return ' '.join(e.messages)
    return ''


# ─── SIGN IN / OUT ───────────────────────────────────────────────────────────
def manage_login(request):
    if request.session.get('staff_logged_in') and current_staff(request):
        return redirect('manage:dashboard')
    error = None
    tab = request.POST.get('login_as') or request.GET.get('as') or 'owner'
    if tab not in dict((t[0], 1) for t in LOGIN_TABS):
        tab = 'owner'
    username = ''
    if request.method == 'POST':
        username = request.POST.get('username', '').strip()
        password = request.POST.get('password', '')

        limit = SignInLimit(request, 'hub', username)
        fail_count = limit.count()
        if limit.blocked():
            error = 'Too many failed attempts. Please try again in 15 minutes.'
            security.record(request, 'locked', username=username, staff=_known_staff(username))
        else:
            staff = StaffUser.objects.filter(username__iexact=username, is_active=True).first()
            if not staff:
                make_password(password)     # takes as long as a real check, so timing does not reveal usernames
            if staff and staff.check_password(password):
                if staff.login_role != tab:
                    error = (f'This is {"an" if staff.role_label[0] in "AEIOU" else "a"} {staff.role_label} account. '
                             f'Choose the {staff.role_label} tab to sign in.')
                    security.record(request, 'tab', username=username, staff=staff, detail=f'Used the {tab.title()} tab')
                else:
                    if fail_count >= 3:
                        security.record(request, 'after', username=username, staff=staff, detail=f'{fail_count} wrong passwords first')
                    limit.right()
                    request.session.cycle_key()   # new session id on sign-in
                    request.session['staff_logged_in'] = True
                    request.session['staff_id'] = staff.pk
                    request.session['staff_username'] = staff.username
                    request.session['staff_role'] = staff.role
                    request.session['staff_key'] = staff.session_key
                    now = timezone.now()
                    # Close anything left open from a previous visit at the time they were last seen
                    for old in StaffSession.objects.filter(staff=staff, check_out__isnull=True):
                        old.check_out = old.last_seen
                        old.end_reason = StaffSession.END_AUTO
                        old.save(update_fields=['check_out', 'end_reason'])
                    s = StaffSession.objects.create(staff=staff, check_in=now, last_seen=now,
                                                    ip_address=client_ip(request), device=_device(request))
                    request.session['staff_session_id'] = s.pk
                    request.session['staff_seen_at'] = now.timestamp()
                    staff.total_logins += 1
                    staff.last_login = now
                    staff.save(update_fields=['total_logins', 'last_login'])
                    _log(staff, StaffActivity.ACTION_LOGIN, f'Signed in ({s.device})', request)
                    if _password_problem(password, staff.username):
                        messages.warning(request, 'Your password is easy to guess. ' + (
                            'Please set a stronger one: Team, then Edit next to your name.' if staff.is_owner else 'Please ask the owner to set a stronger one.'))
                    return redirect('manage:dashboard')
            else:
                limit.wrong()
                error = 'Incorrect username or password.'
                known = _known_staff(username)
                security.record(request, 'password', username=username, staff=known, detail=(
                    'No account has this username' if not known else
                    'Wrong password for a real account' if known.is_active else 'This account is switched off'))
    return render(request, 'manage/login.html', {'error': error, 'tab': tab, 'tabs': LOGIN_TABS, 'username': username})


def _sign_out(request, reason, words):
    staff = current_staff(request)
    if staff:
        _end_session(request, reason)
        _log(staff, StaffActivity.ACTION_LOGOUT, words, request)
    for key in SESSION_KEYS:
        request.session.pop(key, None)


def manage_logout(request):
    if request.headers.get('Sec-Fetch-Site', '') == 'cross-site':
        return redirect('manage:dashboard')      # a link on another site can't sign you out
    _sign_out(request, StaffSession.END_LOGOUT, 'Signed out')
    messages.success(request, 'You have signed out.')
    return redirect('manage:login')


@staff_required
@require_POST
def checkout(request):
    staff = current_staff(request)
    sid = request.session.get('staff_session_id')
    s = StaffSession.objects.filter(pk=sid).first() if sid else None
    _sign_out(request, StaffSession.END_CHECKOUT, 'Checked out')
    if s:
        s.refresh_from_db()
        messages.success(request, f'Checked out. You worked {_hm(s.duration_seconds)} this session.')
    return redirect('manage:login')


# ─── HELPERS ─────────────────────────────────────────────────────────────────
def _hm(seconds):
    seconds = int(seconds or 0)
    h, m = seconds // 3600, (seconds % 3600) // 60
    return f'{h}h {m:02d}m' if h else f'{m}m'


def _today_bounds():
    start = timezone.localtime().replace(hour=0, minute=0, second=0, microsecond=0)
    return start, start + timedelta(days=1)


def _seconds_in(sessions, start, end):
    """Time worked inside [start, end) across these sessions."""
    total = 0
    now = timezone.now()
    for s in sessions:
        s_end = s.check_out or (now if s.is_live else s.last_seen)
        a, b = max(s.check_in, start), min(s_end, end)
        if b > a:
            total += (b - a).total_seconds()
    return int(total)


def _parse_date(v, default):
    try:
        d = datetime.strptime(v, '%Y-%m-%d').date()
    except (TypeError, ValueError):
        return default
    return d if 2000 <= d.year <= 2100 else default


def _matrix(perms):
    rows = []
    for key, label, desc, icon in access.SECTIONS:
        rows.append({'key': key, 'label': label, 'desc': desc, 'icon': icon, 'pages': access.SECTION_PAGES[key], 'level': (perms or {}).get(key, '')})
    return rows


# ─── TEAM ────────────────────────────────────────────────────────────────────
@owner_required
def team(request):
    me = current_staff(request)
    day_start, day_end = _today_bounds()
    week_start = day_start - timedelta(days=day_start.weekday())
    members = list(StaffUser.objects.all().order_by('-is_active', 'role', 'full_name', 'username'))
    sess = list(StaffSession.objects.filter(Q(check_out__isnull=True) | Q(check_out__gte=week_start)))
    changes_today = StaffActivity.objects.filter(created_at__gte=day_start,
                                                 action__in=['create', 'update', 'delete']).values_list('staff_id', flat=True)
    change_counts = {}
    for sid in changes_today:
        change_counts[sid] = change_counts.get(sid, 0) + 1
    last_seen = {}
    for s in StaffSession.objects.order_by('-last_seen')[:500]:
        last_seen.setdefault(s.staff_id, s)
    rows, live_n, today_total = [], 0, 0
    for m in members:
        mine = [s for s in sess if s.staff_id == m.pk]
        live = next((s for s in mine if s.is_live), None)
        today = _seconds_in(mine, day_start, day_end)
        week = _seconds_in(mine, week_start, day_end)
        today_total += today
        live_n += 1 if live else 0
        lvls = [] if m.is_owner else [(access.SECTION_LABELS[k], v) for k, v in (m.permissions or {}).items() if k in access.SECTION_LABELS]
        rows.append({'m': m, 'live': live, 'last': last_seen.get(m.pk), 'today': _hm(today), 'week': _hm(week),
                     'changes': change_counts.get(m.pk, 0), 'levels': lvls})
    kpis = {
        'members': sum(1 for m in members if m.is_active),
        'live': live_n,
        'hours_today': _hm(today_total),
        'changes_today': sum(change_counts.values()),
    }
    recent_activity = StaffActivity.objects.select_related('staff')[:8]
    return render(request, 'manage/team.html', {'rows': rows, 'kpis': kpis, 'me': me, 'recent_activity': recent_activity})


@owner_required
def team_member(request, pk=None):
    me = current_staff(request)
    member = get_object_or_404(StaffUser, pk=pk) if pk else None
    errors = {}
    data = request.POST if request.method == 'POST' else None
    if data is not None:
        username = data.get('username', '').strip()
        role = data.get('role', 'staff')
        if role not in ('owner', 'manager', 'staff'):
            role = 'staff'
        password = data.get('password', '')
        if not username:
            errors['username'] = 'Enter a username.'
        elif len(username) > 100:
            errors['username'] = 'Keep the username under 100 characters.'
        elif not username.replace('_', '').replace('.', '').replace('-', '').isalnum():
            errors['username'] = 'Use letters, numbers, dots, dashes or underscores only.'
        elif StaffUser.objects.filter(username__iexact=username).exclude(pk=getattr(member, 'pk', None)).exists():
            errors['username'] = 'That username is already taken.'
        if not member or password:
            problem = _password_problem(password, username) if password else 'Set a password of at least 8 characters.'
            if problem:
                errors['password'] = problem
        active = data.get('is_active') == 'on'
        if member and member.is_owner and (role != 'owner' or not active):
            others = StaffUser.objects.filter(role__in=['owner', 'admin'], is_active=True).exclude(pk=member.pk).count()
            if not others:
                errors['role'] = 'This is the only active owner. Add another owner first.'
        if member and member.pk == me.pk and member.is_owner and role != 'owner':
            errors['role'] = "You can't change your own role. Ask another owner to do it."
        if member and member.pk == me.pk and not active:
            errors['is_active'] = "You can't switch off your own account."
        if not errors:
            creating = member is None
            if creating:
                member = StaffUser(created_by=me)
            member.username = username
            member.full_name = data.get('full_name', '').strip()[:200]
            member.phone = data.get('phone', '').strip()[:20]
            member.email = data.get('email', '').strip()[:254]
            member.job_title = data.get('job_title', '').strip()[:80]
            if not (member.pk and member.role == 'admin' and role == 'owner'):
                member.role = role
            member.permissions = {} if role == 'owner' else access.clean_permissions(data)
            member.is_active = active
            if password:
                member.set_password(password)
            member.save()
            if password and member.pk == me.pk:
                request.session['staff_key'] = member.session_key     # stay signed in here; other devices are signed out
            if not active:
                StaffSession.objects.filter(staff=member, check_out__isnull=True).update(
                    check_out=timezone.now(), end_reason=StaffSession.END_AUTO)
            messages.success(request, f'{member.display_name} {"added" if creating else "updated"}.'
                             + (' They can sign in now.' if creating else ''))
            return redirect('manage:team')
    perms = access.clean_permissions(data) if data is not None else (member.permissions if member else access.PRESETS['staff'])
    role = (data.get('role') if data is not None else (member.login_role if member else 'staff')) or 'staff'
    return render(request, 'manage/team_member.html', {
        'member': member, 'errors': errors, 'form': data, 'role': role,
        'matrix': _matrix(perms), 'levels': [(l, access.LEVEL_LABELS[l]) for l in access.LEVELS[1:]],
        'presets': access.PRESETS, 'me': me,
    })


@owner_required
@require_POST
def team_member_delete(request, pk):
    me = current_staff(request)
    member = get_object_or_404(StaffUser, pk=pk)
    if member.pk == me.pk:
        messages.error(request, "You can't delete your own account.")
    elif member.is_owner and not StaffUser.objects.filter(role__in=['owner', 'admin'], is_active=True).exclude(pk=member.pk).exists():
        messages.error(request, "You can't delete the only owner.")
    else:
        name = member.display_name
        member.delete()   # attendance goes with it; the activity log keeps their name
        messages.success(request, f'{name} was removed. Their past activity stays in the log.')
    return redirect('manage:team')


# ─── ATTENDANCE ──────────────────────────────────────────────────────────────
@owner_required
def team_attendance(request):
    today = timezone.localdate()
    d_from = _parse_date(request.GET.get('from'), today - timedelta(days=6))
    d_to = _parse_date(request.GET.get('to'), today)
    if d_to < d_from:
        d_from, d_to = d_to, d_from
    tz = timezone.get_current_timezone()
    start = timezone.make_aware(datetime.combine(d_from, datetime.min.time()), tz)
    end = timezone.make_aware(datetime.combine(d_to + timedelta(days=1), datetime.min.time()), tz)
    who = request.GET.get('member', '')
    qs = StaffSession.objects.select_related('staff').filter(check_in__lt=end).filter(
        Q(check_out__isnull=True, last_seen__gte=start) | Q(check_out__gte=start))
    if who.isdecimal():
        qs = qs.filter(staff_id=int(who))
    sessions = list(qs.order_by('-check_in'))

    # Per person per day: first check-in, last check-out, time worked
    days = {}
    for s in sessions:
        d = timezone.localtime(s.check_in).date()
        key = (s.staff_id, d)
        row = days.setdefault(key, {'staff': s.staff, 'date': d, 'first_in': s.check_in, 'last_out': s.ended_at,
                                    'live': False, 'seconds': 0, 'count': 0})
        row['first_in'] = min(row['first_in'], s.check_in)
        if s.is_live:
            row['live'] = True
        elif s.ended_at and (row['last_out'] is None or s.ended_at > row['last_out']):
            row['last_out'] = s.ended_at
        row['seconds'] += s.duration_seconds
        row['count'] += 1
    day_rows = sorted(days.values(), key=lambda r: (r['date'], r['first_in']), reverse=True)
    for r in day_rows:
        r['hours'] = _hm(r['seconds'])

    totals = {}
    for r in day_rows:
        t = totals.setdefault(r['staff'].pk, {'staff': r['staff'], 'days': 0, 'seconds': 0})
        t['days'] += 1
        t['seconds'] += r['seconds']
    total_rows = sorted(totals.values(), key=lambda t: -t['seconds'])
    for t in total_rows:
        t['hours'] = _hm(t['seconds'])
        t['avg'] = _hm(t['seconds'] / t['days']) if t['days'] else '0m'

    if request.GET.get('export') == 'csv':
        resp = HttpResponse(content_type='text/csv')
        resp['Content-Disposition'] = f'attachment; filename="attendance_{d_from}_{d_to}.csv"'
        w = safe_csv(resp)
        w.writerow(['Name', 'Username', 'Role', 'Check in', 'Check out', 'Ended by', 'Time worked', 'Device', 'IP'])
        for s in sessions:
            w.writerow([s.staff.display_name, s.staff.username, s.staff.role_label,
                        timezone.localtime(s.check_in).strftime('%d-%m-%Y %I:%M %p'),
                        timezone.localtime(s.ended_at).strftime('%d-%m-%Y %I:%M %p') if s.ended_at else 'Still checked in',
                        s.get_end_reason_display() if s.ended_at else '', _hm(s.duration_seconds), s.device, s.ip_address])
        return resp

    return render(request, 'manage/team_attendance.html', {
        'sessions': sessions[:300], 'day_rows': day_rows, 'total_rows': total_rows,
        'members': StaffUser.objects.order_by('full_name', 'username'), 'who': who,
        'd_from': d_from, 'd_to': d_to, 'hm': _hm,
    })


# ─── ACTIVITY ────────────────────────────────────────────────────────────────
@owner_required
def team_activity(request):
    qs = StaffActivity.objects.select_related('staff')
    who = request.GET.get('member', '')
    sec = request.GET.get('section', '')
    act = request.GET.get('action', '')
    q = request.GET.get('q', '').strip()
    d_from = _parse_date(request.GET.get('from'), None)
    d_to = _parse_date(request.GET.get('to'), None)
    if who.isdecimal():
        qs = qs.filter(staff_id=int(who))
    if sec:
        qs = qs.filter(section=sec)
    if act == 'changes':
        qs = qs.filter(action__in=['create', 'update', 'delete'])
    elif act:
        qs = qs.filter(action=act)
    if q:
        qs = qs.filter(Q(summary__icontains=q) | Q(object_repr__icontains=q) | Q(staff_name__icontains=q))
    tz = timezone.get_current_timezone()
    if d_from:
        qs = qs.filter(created_at__gte=timezone.make_aware(datetime.combine(d_from, datetime.min.time()), tz))
    if d_to:
        qs = qs.filter(created_at__lt=timezone.make_aware(datetime.combine(d_to + timedelta(days=1), datetime.min.time()), tz))

    if request.GET.get('export') == 'csv':
        resp = HttpResponse(content_type='text/csv')
        resp['Content-Disposition'] = 'attachment; filename="staff_activity.csv"'
        w = safe_csv(resp)
        w.writerow(['When', 'Name', 'Role', 'Action', 'Section', 'What', 'Field', 'Old value', 'New value', 'IP'])
        for a in qs[:5000]:
            base = [timezone.localtime(a.created_at).strftime('%d-%m-%Y %I:%M %p'), a.staff_name, a.staff_role,
                    a.get_action_display(), access.SECTION_LABELS.get(a.section, ''), a.summary]
            rows = [(f"{c.get('model')}: {f['label']}", f['old'], f['new']) for c in (a.changes or []) for f in (c.get('fields') or [])]
            for r in rows or [('', '', '')]:
                w.writerow(base + list(r) + [a.ip_address])
        return resp

    page = Paginator(qs, 40).get_page(request.GET.get('page'))
    params = request.GET.copy()
    params.pop('page', None)
    return render(request, 'manage/team_activity.html', {
        'page': page, 'members': StaffUser.objects.order_by('full_name', 'username'),
        'sections': access.SECTIONS + [('team', 'Team', '', '')], 'section_labels': access.SECTION_LABELS,
        'who': who, 'sec': sec, 'act': act, 'q': q, 'd_from': d_from, 'd_to': d_to, 'qs': params.urlencode(),
        'action_choices': [('changes', 'All changes')] + StaffActivity.ACTION_CHOICES,
    })
