"""Internet addresses the owner blocked (Seller Hub → Security → Blocked addresses).

A blocked address gets a short "blocked" page for every page except the Razorpay
payment notice, so a payment is never lost. Team members' addresses and the owner's
own connection can't be blocked, so nobody locks themselves out. If it ever happens
anyway: python manage.py unblock_ip <address>"""
import ipaddress
import time
from datetime import timedelta

from django.db.models import F, Q
from django.utils import timezone

NEVER = ('/razorpay/webhook/', '/static/', '/favicon.ico', '/robots.txt')
DURATIONS = [('1', '24 hours'), ('7', '7 days'), ('30', '30 days'), ('0', 'Until I unblock it')]
AUTO_AFTER = 3          # scans or attacks from one address within an hour before it is blocked by itself
MEMO_SECONDS = 30       # each server process re-reads the list this often

_memo = {'at': 0.0, 'table': {}, 'opts': None}


def clean_ip(raw):
    """The address written the standard way, or '' when it is not an IP address."""
    try:
        return str(ipaddress.ip_address((raw or '').strip()))
    except ValueError:
        return ''


def _load():
    from .models import BlockedAddress, SecurityOptions
    now = timezone.now()
    rows = BlockedAddress.objects.filter(Q(until__isnull=True) | Q(until__gt=now)).values_list('ip_address', 'until')
    _memo['table'] = {ip: (until.timestamp() if until else 0) for ip, until in rows}
    o = SecurityOptions.objects.filter(pk=1).first()
    _memo['opts'] = (o.auto_block, o.auto_days) if o else (False, 7)
    _memo['at'] = time.monotonic()


def _fresh():
    if time.monotonic() - _memo['at'] > MEMO_SECONDS:
        _load()


def changed():
    """Call after any change so this process sees it at once (others within MEMO_SECONDS)."""
    _memo['at'] = 0.0


def is_blocked(ip):
    try:
        _fresh()
    except Exception:          # before migrations, or the database is busy: never block by mistake
        return False
    until = _memo['table'].get(ip)
    return until is not None and (until == 0 or until > time.time())


def refuse(request, ip):
    from django.http import HttpResponseForbidden
    from django.template.loader import render_to_string
    from .models import BlockedAddress
    email = ''
    try:
        BlockedAddress.objects.filter(ip_address=ip).update(hits=F('hits') + 1, last_hit_at=timezone.now())
        from store.context_processors import contact_details
        email = contact_details().get('email', '')
    except Exception:
        pass
    return HttpResponseForbidden(render_to_string('blocked.html', {'ip': ip, 'email': email}))


def team_addresses():
    from .models import StaffSession
    return set(StaffSession.objects.exclude(ip_address='').values_list('ip_address', flat=True).distinct())


def why_not(ip, request):
    """Why this address can't be blocked, or ''."""
    from store.guard import client_ip
    if not ip:
        return 'That is not a valid IP address. It looks like 41.218.208.43 or 2604:a880:4:1d0::1.'
    if ip == clean_ip(client_ip(request)):
        return 'This is the address you are using right now, so blocking it would lock you out.'
    if ip in team_addresses():
        return 'A team member has signed in from this address, so it can’t be blocked. Change their access in Team instead.'
    return ''


def block(ip, days, reason='', by='', auto=False):
    from .models import BlockedAddress
    until = timezone.now() + timedelta(days=days) if days else None
    row, _ = BlockedAddress.objects.update_or_create(ip_address=ip, defaults={
        'reason': reason[:200], 'auto': auto, 'created_by': by[:200], 'created_at': timezone.now(), 'until': until})
    changed()
    return row


def unblock(ip):
    from .models import BlockedAddress
    n = BlockedAddress.objects.filter(ip_address=ip).delete()[0]
    changed()
    return n


def maybe_auto_block(ip, kind_label):
    """After a scan or attack is recorded: block the address by itself when the owner turned that on."""
    from .models import SecurityEvent
    try:
        _fresh()
        on, days = _memo['opts'] or (False, 7)
        ip = clean_ip(ip)
        if not on or not ip or is_blocked(ip):
            return
        hour = timezone.now() - timedelta(hours=1)
        n = sum(SecurityEvent.objects.filter(ip_address=ip, last_at__gte=hour, kind__in=(SecurityEvent.SCAN, SecurityEvent.INJECT))
                .values_list('count', flat=True))
        if n >= AUTO_AFTER and ip not in team_addresses():
            block(ip, days, reason=f'Blocked automatically: {kind_label.lower()}', by='Automatic', auto=True)
    except Exception:
        pass
