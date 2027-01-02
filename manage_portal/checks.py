"""Checks on what is typed into Seller Hub forms. The pages check too, but a form can be
sent without them, and the live database refuses text that is too long, numbers out of
range and some characters (the one used on a computer does not)."""
import re
from decimal import Decimal, InvalidOperation

from django.db import models

MAX_MONEY = Decimal('99999999.99')      # what the price columns hold


def whole(raw, default=0, low=0, high=1000000):
    """A whole number kept between low and high; `default` when it is not a number."""
    try:
        return min(high, max(low, int(str(raw).strip())))
    except (TypeError, ValueError):
        return default


def money(raw):
    """A price in rupees with two decimals, or None when it is not a usable amount."""
    try:
        v = Decimal(str(raw).strip())
        if not v.is_finite() or v < 0 or v > MAX_MONEY:
            return None
        return v.quantize(Decimal('0.01'))
    except (InvalidOperation, ValueError):
        return None


def pk(raw):
    """A row number from a form, or 0, which matches nothing."""
    raw = str(raw or '').strip()
    return int(raw) if raw.isdecimal() and len(raw) < 10 else 0


def fit(obj):
    """Cut every short text on a record to what its column holds."""
    for f in obj._meta.concrete_fields:
        if isinstance(f, models.CharField) and f.max_length:
            v = getattr(obj, f.attname)
            if isinstance(v, str) and len(v) > f.max_length:
                setattr(obj, f.attname, v[:f.max_length])
    return obj


# ─── The customisation setup, sent by the product form as JSON ───────────────
_NUMBERS = {'max_chars', 'min_qty', 'price', 'compare_price', 'extra_price', 'discount_percent', 'px',
            'max_chars_per_line', 'max_lines', 'image_id', 'price_per_letter', 'min_letters', 'max_letters'}
_COLOURS = {'hex', 'hex2', 'hex3', 'color1', 'color2'}
_HEX = re.compile(r'^#[0-9a-fA-F]{3,8}$')


def _text(v, most):
    return v.replace('\x00', '').encode('utf-8', 'ignore').decode('utf-8')[:most]


def _number(v):
    if isinstance(v, bool):
        return 0
    m = money(v)
    if m is None:
        return 0
    return int(m) if m == m.to_integral_value() else float(m)


def tidy_setup(v, key='', depth=0):
    """The same setup with only plain values in it: numbers where numbers belong, real
    colours, and text of a sensible length."""
    if depth > 8:
        return None
    if isinstance(v, dict):
        return {_text(str(k), 80): tidy_setup(x, k, depth + 1) for k, x in list(v.items())[:100]}
    if isinstance(v, list):
        return [tidy_setup(x, '', depth + 1) for x in v[:200]]
    if key in _NUMBERS and v not in (None, ''):
        return _number(v)
    if key in _COLOURS and v:
        return v if isinstance(v, str) and _HEX.match(v) else '#000000'
    if isinstance(v, str):
        return _text(v, 1000)
    if isinstance(v, float) and v != v or v in (float('inf'), float('-inf')):
        return 0
    return v if isinstance(v, (bool, int, float)) else None
