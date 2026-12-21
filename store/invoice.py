"""The figures printed on invoices and shipping labels, worked out in one place so the
customer's copy, the seller's copy and the label always agree with what was paid."""
from decimal import ROUND_HALF_UP, Decimal

from . import barcode

PAISA = Decimal('0.01')
_STATES = {   # the first two digits of a GSTIN
    '01': 'jammu and kashmir', '02': 'himachal pradesh', '03': 'punjab', '04': 'chandigarh', '05': 'uttarakhand', '06': 'haryana',
    '07': 'delhi', '08': 'rajasthan', '09': 'uttar pradesh', '10': 'bihar', '11': 'sikkim', '12': 'arunachal pradesh', '13': 'nagaland',
    '14': 'manipur', '15': 'mizoram', '16': 'tripura', '17': 'meghalaya', '18': 'assam', '19': 'west bengal', '20': 'jharkhand',
    '21': 'odisha', '22': 'chhattisgarh', '23': 'madhya pradesh', '24': 'gujarat', '26': 'dadra and nagar haveli and daman and diu',
    '27': 'maharashtra', '29': 'karnataka', '30': 'goa', '31': 'lakshadweep', '32': 'kerala', '33': 'tamil nadu', '34': 'puducherry',
    '35': 'andaman and nicobar islands', '36': 'telangana', '37': 'andhra pradesh', '38': 'ladakh'}
_ALSO = {'new delhi': 'delhi', 'nct of delhi': 'delhi', 'orissa': 'odisha', 'pondicherry': 'puducherry', 'uttaranchal': 'uttarakhand', 'tamilnadu': 'tamil nadu'}


def _money(v):
    return Decimal(v).quantize(PAISA, rounding=ROUND_HALF_UP)


def _state(name):
    name = ' '.join((name or '').lower().replace('&', ' and ').split())
    name = _ALSO.get(name, name)
    return name if name in _STATES.values() else ''


def tax_kind(gstin, buyer_state):
    """'split' (CGST + SGST) inside the seller's state, 'igst' to another state, 'gst' when the state can't be told."""
    seller, buyer = _STATES.get((gstin or '')[:2], ''), _state(buyer_state)
    if not seller or not buyer:
        return 'gst'
    return 'split' if seller == buyer else 'igst'


def _details(item):
    """[(label, value)] of the size and personalisation the customer chose."""
    from .views import _normalize_order_item_customization
    data = item.customization_data if isinstance(item.customization_data, dict) else {}
    out = [('Size', str(data['selected_size']))] if data.get('selected_size') else []
    for c in _normalize_order_item_customization(item)[0]:
        label = c['label']
        if label.startswith('_') or label in ('selected_size', 'uploaded_files') or (label == 'Size' and out):
            continue
        value = c['value'].replace('✅', '').strip()
        if value and value[0] not in '[{':
            out.append((label.replace('_', ' ').strip().capitalize(), value))
    return out


def _share(discount, rows):
    """Spread the discount over the rows by their price; the last row takes the odd paisa."""
    whole = sum(r['gross'] for r in rows)
    left = discount
    for i, r in enumerate(rows):
        r['discount'] = left if i == len(rows) - 1 else min(left, _money(discount * r['gross'] / whole)) if whole else Decimal(0)
        left -= r['discount']


def build(order, settings):
    from manage_portal.utils import amount_in_words_inr
    items = list(order.items.prefetch_related('images').all())
    rows = [{'name': i.product_name, 'details': _details(i), 'files': len(i.images.all()), 'qty': i.quantity, 'price': i.unit_price,
             'gross': _money(i.total_price), 'discount': Decimal(0), 'extra': False} for i in items]
    n_items = len(rows)

    def add(name, amount):
        amount = _money(amount or 0)
        if amount:
            rows.append({'name': name, 'details': [], 'files': 0, 'qty': 1, 'price': amount, 'gross': amount, 'discount': Decimal(0), 'extra': True})
    add('Parcel and packaging', order.parcel_charge_total)
    if order.gift_wrap:
        add('Gift wrap', order.gift_wrap_price)
    discount = _money(order.discount_amount or 0)
    # Anything else that was part of the price paid, so the rows always add up to the total
    gap = order.total - (sum(r['gross'] for r in rows) - discount)
    add('Other charges' if gap > 0 else 'Adjustment', gap)
    if discount and rows:
        first = rows[:n_items]
        _share(discount, first if first and sum(r['gross'] for r in first) >= discount else rows)

    gstin = settings.gst_number.strip() if settings.show_gst_on_invoice else ''
    rate = Decimal(settings.gst_rate) if gstin else Decimal(0)
    kind = tax_kind(gstin, order.state) if gstin else ''
    for n, r in enumerate(rows, 1):
        r['no'], r['net'] = n, r['gross'] - r['discount']
        if kind == 'split':                 # two equal halves
            r['half'] = _money(r['net'] * rate / 2 / (100 + rate))
            r['tax'] = r['half'] * 2
        else:
            r['tax'] = _money(r['net'] * rate / (100 + rate)) if rate else Decimal(0)
        r['taxable'] = r['net'] - r['tax']
    add_up = lambda k: sum((r[k] for r in rows), Decimal(0))
    tax = add_up('tax')
    taxes = []
    if gstin:
        taxes = ([(f'CGST {_plain(rate / 2)}%', tax / 2), (f'SGST {_plain(rate / 2)}%', tax / 2)] if kind == 'split'
                 else [(f'{"IGST" if kind == "igst" else "GST"} {_plain(rate)}%', tax)])
    if order.status == 'cancelled' or order.payment_status == 'refunded':
        stamp = 'Refunded' if order.payment_status == 'refunded' else 'Cancelled'
    else:
        stamp = '' if order.is_confirmed else 'Not paid'
    track = order.tracking_number.strip()
    return {
        'title': 'Tax Invoice' if gstin else 'Invoice', 'number': f'INV-{order.order_id}', 'stamp': stamp,
        'rows': rows, 'items': rows[:n_items], 'n_units': sum(r['qty'] for r in rows[:n_items]), 'discount': discount,
        'gstin': gstin, 'rate': _plain(rate), 'hsn': settings.hsn_code if gstin else '', 'taxes': taxes,
        'sum_gross': add_up('gross'), 'sum_taxable': add_up('taxable'), 'sum_tax': tax, 'total': order.total,
        'words': amount_in_words_inr(order.total), 'seller': settings.company_legal_name or settings.store_name,
        'order_bars': barcode.svg(order.order_id), 'track': track, 'track_bars': barcode.svg(track),
    }


def _plain(v):
    return '{:f}'.format(Decimal(v).normalize())
