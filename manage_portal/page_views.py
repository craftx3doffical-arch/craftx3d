"""Seller Hub: the About page editor and the Contact info page."""
import re
from html import unescape

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.shortcuts import redirect, render

from store.context_processors import FOOTER_FALLBACK
from store.models import AboutPageContent, ContactInfo
from . import access
from .decorators import staff_required
from .middleware import current_staff


def _level(request, section):
    return access.level_for(current_staff(request), section)


# ─── ABOUT PAGE ──────────────────────────────────────────────────────────────
# name, label, max length (None = long text), required
ABOUT_FIELDS = [
    ('hero_heading', 'Heading', 200, True),
    ('hero_subheading', 'Intro line', 300, False),
    ('story_title', 'Story title', 200, True),
    ('story_content', 'Story', 6000, True),
    ('mission_statement', 'Mission', 600, False),
    ('team_section_title', 'Team title', 200, True),
    ('team_subtitle', 'Team subtitle', 300, False),
    ('team_quote', 'Team quote', 600, False),
]


@staff_required
def about_page(request):
    content = AboutPageContent.objects.first()
    if not content:
        content = AboutPageContent()
        content.save()
    errors = {}
    if request.method == 'POST':
        for name, label, mx, required in ABOUT_FIELDS:
            val = (request.POST.get(name, getattr(content, name)) or '').replace('\r\n', '\n').strip()
            if name == 'team_quote':
                val = val.strip('"“”').strip()   # the store page adds the quote marks
            if required and not val:
                errors[name] = '%s can’t be empty — it is a heading on the page.' % label if 'title' in name or 'heading' in name else '%s can’t be empty.' % label
            elif mx and len(val) > mx:
                errors[name] = 'Keep it under %d characters (now %d).' % (mx, len(val))
            setattr(content, name, val)
        if not errors:
            content.save()
            messages.success(request, 'About page saved — it is live on the store now.')
            return redirect('manage:about_page')
    paras = [p.strip() for p in (content.story_content or '').splitlines() if p.strip()]
    return render(request, 'manage/about_page.html', {
        'content': content, 'errors': errors, 'fields': {f[0]: f for f in ABOUT_FIELDS},
        'paras': paras, 'edit': _level(request, 'pages'),
    })


# ─── CONTACT INFO ────────────────────────────────────────────────────────────
MAP_PREFIXES = ('https://www.google.com/maps/embed', 'https://maps.google.com/maps')


def clean_map_url(raw):
    """A Google Maps embed address from what was pasted (the address itself or
    the whole <iframe> code Google gives). Returns (url, error)."""
    raw = (raw or '').strip()
    if not raw:
        return '', ''
    m = re.search(r'src\s*=\s*["\']([^"\']+)["\']', raw, re.I)
    if m:
        raw = unescape(m.group(1)).strip()
    if raw.startswith('http://'):
        raw = 'https://' + raw[7:]
    if raw.startswith('https://google.com/'):
        raw = 'https://www.' + raw[8:]
    if not raw.startswith(MAP_PREFIXES):
        return raw, ('Paste the embed link from Google Maps: Share → Embed a map → Copy HTML. '
                     'It starts with https://www.google.com/maps/embed')
    if raw.startswith('https://maps.google.com/maps') and 'output=embed' not in raw:
        return raw, 'That is a normal Maps link. Use Share → Embed a map instead, so the map can show on your page.'
    if len(raw) > 2000 or any(c in raw for c in '"<> '):
        return raw, 'That link doesn’t look right — copy it again from Google Maps.'
    return raw, ''


def clean_whatsapp(raw):
    digits = re.sub(r'\D', '', raw or '')
    if not digits:
        return '', ''
    if len(digits) == 11 and digits.startswith('0'):
        digits = digits[1:]
    if len(digits) == 10:
        digits = '91' + digits
    if not 11 <= len(digits) <= 15:
        return digits, 'Enter the WhatsApp number with country code, e.g. 91 98765 43210.'
    return digits, ''


def pretty_phone(digits):
    """919876543210 -> +91 98765 43210 (other countries: +<digits>)."""
    d = re.sub(r'\D', '', digits or '')
    if len(d) == 12 and d.startswith('91'):
        return '+91 %s %s' % (d[2:7], d[7:])
    return '+' + d if d else ''


@staff_required
def contact_info_edit(request):
    info, _ = ContactInfo.objects.get_or_create(pk=1)
    errors = {}
    if request.method == 'POST':
        email = request.POST.get('email', info.email).strip()
        phone = re.sub(r'\s+', ' ', request.POST.get('phone', '')).strip()
        wa, wa_err = clean_whatsapp(request.POST.get('whatsapp_number', ''))
        address = request.POST.get('address_line', '').replace('\r\n', '\n').strip()
        hours = re.sub(r'\s+', ' ', request.POST.get('business_hours', '')).strip()
        map_url, map_err = clean_map_url(request.POST.get('map_embed_url', ''))

        if not email:
            errors['email'] = 'Customers need an email to reach you.'
        else:
            try:
                validate_email(email)
            except ValidationError:
                errors['email'] = 'That email doesn’t look right.'
        if phone:
            nd = len(re.sub(r'\D', '', phone))
            if not re.fullmatch(r'[+0-9 ()\-]{6,20}', phone) or nd < 6:
                errors['phone'] = 'Use digits, spaces and + only, e.g. +91 98765 43210.'
        if wa_err:
            errors['whatsapp_number'] = wa_err
        if len(address) > 500:
            errors['address_line'] = 'Keep the address under 500 characters.'
        if len(hours) > 200:
            errors['business_hours'] = 'Keep it under 200 characters.'
        if map_err:
            errors['map_embed_url'] = map_err

        info.email, info.phone, info.whatsapp_number = email, phone, wa
        info.address_line, info.business_hours, info.map_embed_url = address, hours, map_url
        if not errors:
            info.save()
            messages.success(request, 'Contact info saved — the Contact page and footer show it now.')
            return redirect('manage:contact_info')
    return render(request, 'manage/contact_info.html', {
        'info': info, 'errors': errors, 'edit': _level(request, 'pages'),
        'wa_pretty': pretty_phone(info.whatsapp_number),
        'fallback_wa': pretty_phone(FOOTER_FALLBACK['whatsapp']),
        'fallback_hours': FOOTER_FALLBACK['hours'],
    })
