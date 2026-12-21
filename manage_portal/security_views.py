"""Seller Hub: Security — who tried to get in without permission (owner only)."""
import csv
from datetime import timedelta

from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import Max, Min, Q, Sum
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from . import access, blocking
from .decorators import owner_required
from .middleware import current_staff
from .models import BlockedAddress, SecurityEvent, SecurityOptions, StaffSession

PERIODS = [('1', 'Today'), ('7', '7 days'), ('30', '30 days'), ('90', '90 days')]
TABS = [
    ('', 'All attempts', None),
    ('database', 'Database', SecurityEvent.database_q()),
    ('opened', 'Opened', SecurityEvent.opened_q()),
    ('signin', 'Sign-in', Q(kind__in=(SecurityEvent.PASSWORD, SecurityEvent.LOCKED, SecurityEvent.TAB, SecurityEvent.AFTER, SecurityEvent.ADMIN))),
    ('nologin', 'Not signed in', Q(kind=SecurityEvent.NO_LOGIN)),
    ('staff', 'Staff without access', Q(kind=SecurityEvent.ACCESS)),
    ('attack', 'Attacks and scans', Q(kind__in=(SecurityEvent.INJECT, SecurityEvent.SCAN))),
]


def _known(ips):
    """{address: names} of team members who signed in from these addresses."""
    out = {}
    for ip, s in ((s.ip_address, s) for s in StaffSession.objects.filter(ip_address__in=set(ips) - {''})
                  .select_related('staff').order_by('-check_in')[:500]):
        names = out.setdefault(ip, [])
        if s.staff.display_name not in names:
            names.append(s.staff.display_name)
    return out


def _safe(v):
    """Attackers choose some of this text: stop a spreadsheet running it as a formula."""
    v = str(v)
    return "'" + v if v[:1] in ('=', '+', '-', '@', '\t', '\r') else v


def _database_state(start):
    """For the banner: was the database opened by someone unknown? Refused tries count from when results
    were first kept; anything that got in is always shown."""
    since = SecurityOptions.current().watching_since
    everything = SecurityEvent.objects.filter(last_at__gte=start)
    rows = everything.filter(last_at__gte=since)
    let_in = [e for e in everything.filter(SecurityEvent.opened_q()) if e.needs_check]
    n = lambda q: q.aggregate(n=Sum('count'))['n'] or 0
    return {'check': len(let_in), 'opened': sum(e.kind == SecurityEvent.OPENED for e in let_in),
            'only': let_in[0].pk if len(let_in) == 1 else None,
            'tried': n(rows.filter(SecurityEvent.database_q()).exclude(SecurityEvent.opened_q())),
            'team': everything.filter(kind=SecurityEvent.OPENED).count() - sum(e.kind == SecurityEvent.OPENED for e in let_in),
            'since': since if since > start else None}


@owner_required
def security_log(request):
    period = request.GET.get('d', '30')
    period = period if period in dict(PERIODS) else '30'
    start = timezone.localtime().replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=int(period) - 1)
    tab, risk, q = request.GET.get('tab', ''), request.GET.get('risk', ''), request.GET.get('q', '').strip()
    kinds = {k: v for k, _l, v in TABS}
    tab = tab if tab in kinds else ''
    base = SecurityEvent.objects.filter(last_at__gte=start)
    qs = base
    if risk in ('1', '2', '3'):
        qs = qs.filter(severity=int(risk))
    if q:
        qs = qs.filter(Q(username__icontains=q) | Q(staff_name__icontains=q) | Q(ip_address__icontains=q) | Q(path__icontains=q))
    tabs = [(k, label, (qs.filter(v) if v else qs).count()) for k, label, v in TABS]
    if kinds[tab]:
        qs = qs.filter(kinds[tab])
    qs = qs.select_related('staff').order_by('-last_at')

    if request.GET.get('export') == 'csv':
        resp = HttpResponse(content_type='text/csv; charset=utf-8')
        resp['Content-Disposition'] = 'attachment; filename="security_attempts.csv"'
        resp.write('\ufeff')
        w = csv.writer(resp)
        w.writerow(['Last tried', 'First tried', 'What happened', 'Result', 'Risk', 'Times', 'Username typed', 'Team member',
                    'IP address', 'Device', 'Page', 'Browser details'])
        fmt = lambda t: timezone.localtime(t).strftime('%d-%m-%Y %I:%M %p')
        for e in qs[:5000]:
            w.writerow([_safe(x) for x in (fmt(e.last_at), fmt(e.first_at), e.get_kind_display(), e.result['label'], e.get_severity_display(),
                                           e.count, e.username, e.staff_name, e.ip_address, e.device, e.path, e.user_agent)])
        return resp

    page = Paginator(qs, 30).get_page(request.GET.get('page'))
    rows = list(page.object_list)
    known = _known(e.ip_address for e in rows)
    blocked = {b.ip_address for b in BlockedAddress.objects.filter(ip_address__in={e.ip_address for e in rows}) if b.is_live}
    for e in rows:
        e.known = known.get(e.ip_address, [])
        e.blocked = e.ip_address in blocked
        e.is_new = not e.seen
    SecurityEvent.objects.filter(pk__in=[e.pk for e in rows if not e.seen]).update(seen=True)
    params = request.GET.copy()
    for k in ('page', 'export'):
        params.pop(k, None)
    total = lambda *k: base.filter(kind__in=k).aggregate(n=Sum('count'))['n'] or 0
    return render(request, 'manage/security.html', {
        'page': page, 'rows': rows, 'tabs': tabs, 'tab': tab, 'risk': risk, 'q': q, 'period': period, 'periods': PERIODS,
        'qs': params.urlencode(), 'risks': SecurityEvent.SEVERITY_CHOICES,
        'db': _database_state(start),
        'n_blocked': sum(b.is_live for b in BlockedAddress.objects.all()),
        'kpi': {'all': base.aggregate(n=Sum('count'))['n'] or 0,
                'addresses': base.order_by().values('ip_address').distinct().count(),
                'passwords': total(SecurityEvent.PASSWORD, SecurityEvent.ADMIN),
                'locked': total(SecurityEvent.LOCKED), 'attacks': total(SecurityEvent.INJECT, SecurityEvent.SCAN)},
    })


@owner_required
def security_event(request, pk):
    e = get_object_or_404(SecurityEvent.objects.select_related('staff'), pk=pk)
    if not e.seen:
        SecurityEvent.objects.filter(pk=pk).update(seen=True)
    same = SecurityEvent.objects.filter(ip_address=e.ip_address)
    ip = blocking.clean_ip(e.ip_address)
    block = BlockedAddress.objects.filter(ip_address=ip).first() if ip else None
    return render(request, 'manage/security_event.html', {
        'e': e, 'known': _known([e.ip_address]).get(e.ip_address, []),
        'ip': ip, 'blk': block if block and block.is_live else None, 'cant_block': blocking.why_not(ip, request),
        'durations': blocking.DURATIONS,
        'section_label': access.SECTION_LABELS.get(e.section, ''),
        'totals': same.aggregate(n=Sum('count'), first=Min('first_at'), last=Max('last_at')),
        'names': list(same.exclude(username='').order_by().values_list('username', flat=True).distinct()[:30]),
        'others': same.exclude(pk=pk).order_by('-last_at')[:50],
    })


@owner_required
@require_POST
def security_mine(request, pk):
    """“This was me” on a record of the database admin being opened."""
    e = get_object_or_404(SecurityEvent, pk=pk, kind=SecurityEvent.OPENED)
    SecurityEvent.objects.filter(pk=e.pk).update(confirmed=True, severity=SecurityEvent.LOW, seen=True)
    messages.success(request, f'Thank you. {e.ip_address} is now treated as your address.')
    return redirect('manage:security_event', pk=e.pk)


# ── Blocked addresses ────────────────────────────────────────────────────────
def _back(request):
    nxt = request.POST.get('next', '')
    return redirect(nxt if nxt.startswith('/manage/team/security/') and '//' not in nxt else 'manage:security_blocked')


@owner_required
@require_POST
def security_block(request):
    ip = blocking.clean_ip(request.POST.get('ip'))
    why = blocking.why_not(ip, request)
    if why:
        messages.error(request, why)
        return _back(request)
    days = request.POST.get('days', '7')
    days = int(days) if days in dict(blocking.DURATIONS) else 7
    staff = current_staff(request)
    blocking.block(ip, days, reason=request.POST.get('reason', '').strip()[:200], by=staff.display_name if staff else '')
    messages.success(request, f'{ip} is blocked {"until you unblock it" if not days else "for " + dict(blocking.DURATIONS)[str(days)]}. '
                              'It sees a “blocked” page from now on.')
    return _back(request)


@owner_required
@require_POST
def security_unblock(request):
    ip = blocking.clean_ip(request.POST.get('ip'))
    if ip and blocking.unblock(ip):
        messages.success(request, f'{ip} is unblocked.')
    return _back(request)


@owner_required
def security_blocked(request):
    opts = SecurityOptions.current()
    if request.method == 'POST':
        opts.auto_block = request.POST.get('auto_block') == '1'
        opts.auto_days = int(request.POST.get('auto_days')) if request.POST.get('auto_days') in ('1', '7', '30') else 7
        opts.save()
        blocking.changed()
        messages.success(request, 'Automatic blocking is on.' if opts.auto_block else 'Automatic blocking is off.')
        return redirect('manage:security_blocked')
    now = timezone.now()
    rows = list(BlockedAddress.objects.all())
    live = [r for r in rows if r.is_live]
    return render(request, 'manage/security_blocked.html', {
        'live': live, 'ended': [r for r in rows if not r.is_live][:50], 'opts': opts, 'durations': blocking.DURATIONS,
        'auto_after': blocking.AUTO_AFTER, 'now': now,
        'kpi': {'live': len(live), 'auto': sum(r.auto for r in live), 'hits': sum(r.hits for r in live)},
    })
