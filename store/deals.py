"""Extra % off from live deal blocks (Manage → Deal Sections).

A deal block's "Extra % off" is taken off the selling price of every product
in it; a product tile can set its own % instead (or 0 for none). It applies
for as long as the block is live (switched on and its countdown, if any, has
not ended). The discount is applied to the
cart line price, and taken back off if the deal ends before checkout.
"""
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from django.core.cache import cache
from django.utils import timezone

CACHE_KEY = 'deal_extra_off_map_v2'
CACHE_SECONDS = 60


def _build_map():
    from .models import DealItem
    now = timezone.now()
    rows = (DealItem.objects
            .filter(section__is_active=True, product__is_active=True)
            .select_related('section'))
    out = {}
    for it in rows:
        sec = it.section
        if sec.ends_at and sec.ends_at <= now:
            continue
        pct = min(it.off_percent, 90)
        if pct <= 0:
            continue
        cur = out.get(it.product_id)
        # A product in several live blocks gets the biggest extra discount.
        if not cur or pct > cur['percent']:
            out[it.product_id] = {'percent': pct, 'section_id': sec.pk,
                                  'title': sec.title, 'ends_at': sec.ends_at}
    return out


def extra_off_map():
    m = cache.get(CACHE_KEY)
    if m is None:
        m = _build_map()
        cache.set(CACHE_KEY, m, CACHE_SECONDS)
    return m


def clear_deal_cache():
    cache.delete(CACHE_KEY)


def extra_off_for(product_id):
    d = extra_off_map().get(product_id)
    if d and d['ends_at'] and d['ends_at'] <= timezone.now():
        return None   # ended since the map was cached
    return d


def apply_extra_off(price, percent):
    """Price after `percent`% off, rounded to the nearest rupee."""
    price = Decimal(price)
    if not percent:
        return price
    new = (price * (Decimal(100) - Decimal(percent)) / Decimal(100)).quantize(Decimal('1'), rounding=ROUND_HALF_UP)
    return max(new, Decimal(0))


def current_price(item):
    """What this cart line costs per unit today, before any deal, from the product's
    own prices. None when its size is no longer sold, so the price can't be known."""
    product = item.product
    price = product.base_price
    cfg = product.customization_data if isinstance(product.customization_data, dict) else {}
    sec = (cfg.get('sections') or {}).get('size_options')
    sizes = [z for z in (sec.get('sizes') or []) if z.get('label')] if isinstance(sec, dict) and sec.get('enabled') else []
    if sizes:
        title = sec.get('title') or 'Size'
        choices = (item.customization_data or {}).get('choices') or {}
        picked = [v for k, v in choices.items() if k == title or k.startswith(title + ' (')]
        size = next((z for z in sizes if z['label'] in picked), None)
        if size is None:
            return None
        try:
            fixed, extra = Decimal(str(size.get('price') or 0)), Decimal(str(size.get('extra_price') or 0))
        except InvalidOperation:
            fixed = extra = Decimal(0)
        price = fixed if fixed > 0 else price + extra
    if item.selected_size:
        size = product.sizes.filter(label=item.selected_size).first()
        if size is None:
            return None
        price += size.extra_price
    from .models import letters_price
    return letters_price(cfg, (item.customization_data or {}).get('letters'), price)


def refresh_item_price(item):
    """Bring a cart line up to the product's price today. True if it changed."""
    now = current_price(item)
    if now is None or now == item.unit_price + item.deal_saving:
        return False
    item.unit_price, item.deal_section_id, item.deal_percent, item.deal_saving = now, None, 0, Decimal(0)
    item.save(update_fields=['unit_price', 'deal_section', 'deal_percent', 'deal_saving'])
    return True


def refresh_item_deal(item):
    """Make one CartItem's price match the deals live right now.
    Returns 'applied', 'removed', 'changed' or ''. Saves the item if changed."""
    live = extra_off_for(item.product_id)
    had = bool(item.deal_percent)
    same = had and live and live['section_id'] == item.deal_section_id and live['percent'] == item.deal_percent
    if same or (not had and not live):
        return ''
    if had:   # put the old saving back first
        item.unit_price = item.unit_price + item.deal_saving
        item.deal_section_id, item.deal_percent, item.deal_saving = None, 0, Decimal(0)
    if live:
        new_price = apply_extra_off(item.unit_price, live['percent'])
        item.deal_saving = item.unit_price - new_price
        item.unit_price = new_price
        item.deal_section_id, item.deal_percent = live['section_id'], live['percent']
    item.save(update_fields=['unit_price', 'deal_section', 'deal_percent', 'deal_saving'])
    return 'changed' if had and live else ('applied' if live else 'removed')


def refresh_cart_deals(items):
    """Bring every CartItem in `items` up to today's price and deals. Returns product names
    in {'repriced': [...], 'applied': [...], 'removed': [...]}; 'dearer' is True when a line now costs more."""
    out = {'repriced': [], 'applied': [], 'removed': [], 'dearer': False}
    for item in items:
        before = item.unit_price
        repriced = refresh_item_price(item)
        r = refresh_item_deal(item)
        out['dearer'] = out['dearer'] or item.unit_price > before
        if repriced:
            if item.unit_price != before:
                out['repriced'].append(item.product.name)
        elif r in ('applied', 'changed'):
            out['applied'].append(item.product.name)
        elif r == 'removed':
            out['removed'].append(item.product.name)
    return out
