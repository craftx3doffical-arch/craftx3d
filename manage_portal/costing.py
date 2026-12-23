"""What a print costs and the price that keeps your profit. All money is Decimal.

    making  = filament + electricity + machine wear
    cost    = making + packaging + shipping
    profit  = cost × margin %
    price   = (cost + profit), raised so the payment fee is covered, then rounded up
"""
import math
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal

P = Decimal('0.01')


def _d(v):
    return Decimal(str(v or 0))


def grams_from_model(volume_cm3, area_cm2, density, costs):
    """Plastic in a print, from the model alone: solid walls, the inside filled at the infill %."""
    vol, area = _d(volume_cm3), _d(area_cm2)
    shell = min(vol, area * _d(costs.wall_mm) / 10)          # cm² × mm → cm³
    plastic = shell + (vol - shell) * _d(costs.infill_percent) / 100
    return (plastic * _d(density)).quantize(P, ROUND_HALF_UP)


def minutes_from_grams(grams, costs):
    speed = _d(costs.grams_per_hour)
    return int(math.ceil(_d(grams) / speed * 60)) if speed > 0 else 0


def round_price(value, how):
    value = _d(value)
    if value <= 0:
        return Decimal('0')
    if how == 9:                                             # ₹249, ₹299 ...
        n = int(value.to_integral_value(ROUND_CEILING))
        return Decimal(n + (9 - n % 10) % 10)
    step = Decimal(how or 1)
    return ((value / step).to_integral_value(ROUND_CEILING) * step)


def price(estimate, costs, filament=None):
    """The lines of the bill for one piece, with the suggested price."""
    filament = filament or estimate.filament
    per_kg = _d(filament.price_per_kg) if filament else Decimal('0')
    hours = _d(estimate.minutes) / 60
    used = _d(estimate.grams) * (1 + _d(costs.waste_percent) / 100)
    lines = {
        'filament': used * per_kg / 1000,
        'power': _d(costs.printer_watts) / 1000 * hours * _d(costs.electricity_rate),
        'machine': hours * _d(costs.machine_per_hour),
    }
    lines = {k: v.quantize(P, ROUND_HALF_UP) for k, v in lines.items()}
    making = sum(lines.values())
    cost = making + _d(costs.packaging_cost) + _d(costs.shipping_cost)
    fee_rate = _d(costs.payment_fee_percent) / 100
    wanted = cost * (1 + _d(costs.margin_percent) / 100)
    before_round = wanted / (1 - fee_rate) if fee_rate < 1 else wanted
    final = round_price(before_round, costs.round_to)
    out = _result(final, cost, fee_rate)
    out.update(lines, used_grams=used.quantize(P), per_kg=per_kg, hours=hours.quantize(P), making=making,
               packaging=_d(costs.packaging_cost), shipping=_d(costs.shipping_cost), price=final, has_filament=bool(filament))
    return out


def _result(selling, cost, fee_rate):
    fee = (selling * fee_rate).quantize(P, ROUND_HALF_UP)
    profit = selling - fee - cost
    return {'cost': cost.quantize(P), 'fee': fee, 'profit': profit.quantize(P),
            'margin': (profit / cost * 100).quantize(Decimal('0.1')) if cost > 0 else None}


def at_price(selling, bill, costs):
    """What you keep if you sell at another price, e.g. the product's current price."""
    return _result(_d(selling), bill['cost'], _d(costs.payment_fee_percent) / 100)
