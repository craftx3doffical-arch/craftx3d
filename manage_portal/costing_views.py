"""Seller Hub → Print costs. Upload a 3D file to learn its size, filament and print time,
and get a price from your own filament, electricity and margin. Private to Seller Hub:
customers only ever see the product's estimated weight."""
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from store.models import Product

from . import access, checks, model3d
from . import costing as calc
from .decorators import staff_required
from .middleware import current_staff
from .models import Filament, ModelEstimate, PrintCosts

STARTER_FILAMENTS = [('PLA', 1.24), ('PETG', 1.27)]


def _level(request):
    return access.level_for(current_staff(request), 'costing')


def _who(request):
    s = current_staff(request)
    return s.display_name if s else ''


def _num(raw, lo, hi, places=2):
    """A number typed by a person, or None when it isn't one in the range."""
    try:
        v = Decimal(str(raw).strip().replace(',', '').replace('₹', ''))
    except (InvalidOperation, ValueError):
        return None
    if not v.is_finite() or v < lo or v > hi or (not places and v != v.to_integral_value()):
        return None
    return v.quantize(Decimal(1).scaleb(-places)) if places else int(v)


def _filaments():
    return list(Filament.objects.filter(is_active=True))


def _default_filament():
    return Filament.objects.filter(is_active=True, is_default=True).first() or Filament.objects.filter(is_active=True).first()


# ── 3D models ────────────────────────────────────────────────────────────────
@staff_required
def costing(request):
    costs = PrintCosts.current()
    if request.method == 'POST':
        return _upload(request, costs)
    q = request.GET.get('q', '').strip()
    qs = ModelEstimate.objects.select_related('filament', 'product').defer('previews')
    if q:
        qs = qs.filter(Q(name__icontains=q) | Q(file_name__icontains=q) | Q(note__icontains=q) | Q(product__name__icontains=q)
                       | Q(product__model_name__icontains=q))
    page = Paginator(qs, 25).get_page(request.GET.get('page'))
    for e in page.object_list:
        e.bill = calc.price(e, costs)
    return render(request, 'manage/costing.html', {
        'page': page, 'estimates': page.object_list, 'costs': costs, 'filaments': _filaments(), 'search': q,
        'default_filament': _default_filament(), 'edit': _level(request), 'here': 'models', 'max_mb': model3d.MAX_BYTES // 1024 // 1024,
        'total': ModelEstimate.objects.count(),
        'needs_ok': not (current_staff(request) and current_staff(request).is_owner),
    })


def _upload(request, costs):
    f = request.FILES.get('model')
    if not f:
        messages.error(request, 'Choose a 3D file to upload.')
        return redirect('manage:costing')
    if f.size > model3d.MAX_BYTES:
        messages.error(request, f'This file is over {model3d.MAX_BYTES // 1024 // 1024} MB. Reduce the model, or upload the sliced G-code instead.')
        return redirect('manage:costing')
    filament = Filament.objects.filter(pk=_num(request.POST.get('filament'), 1, 10 ** 9, 0) or 0, is_active=True).first() or _default_filament()
    from . import listing_ai
    if not listing_ai._slots.acquire(timeout=20):        # one model in memory at a time
        messages.error(request, 'Another 3D model is being measured right now. Try again in a minute.')
        return redirect('manage:costing')
    try:
        data = f.read(model3d.MAX_BYTES + 1)
        shape = f.name.lower().endswith(('.stl', '.3mf', '.obj'))
        info = model3d.read(f.name, data, keep=listing_ai.KEEP_TRIANGLES if shape else 0)   # the shape is kept for the pictures
        data = None
        tris = info.pop('tris', None)
        e = make_estimate(info, f.name, f.size, request.POST.get('name', ''), filament, costs, _who(request))
    except model3d.Unreadable as e:
        messages.error(request, f'“{f.name[:80]}” could not be read. {e}')
        return redirect('manage:costing')
    finally:
        listing_ai._slots.release()
    listing_ai.start_previews(e.pk, tris)
    messages.success(request, f'“{e.name}” measured. Check the numbers, then use the price on a product.')
    return redirect('manage:costing_model', pk=e.pk)


def _measure(info, density, costs):
    """Grams, minutes, source and slicer for one file. Raises model3d.Unreadable when there is nothing to price."""
    sliced = info['sliced']
    vol = info['volume'] / 1000 if info['volume'] is not None else None
    area = info['area'] / 100 if info['area'] is not None else None
    if sliced and (sliced['grams'] or sliced['metres']):
        grams = Decimal(str(sliced['grams'])) if sliced['grams'] else Decimal(str(round(model3d.grams_from_metres(sliced['metres'], float(density)), 2)))
        minutes = -(-(sliced['seconds'] or 0) // 60) or calc.minutes_from_grams(grams, costs)
        return grams, minutes, 'sliced', sliced['slicer'], vol, area
    if vol:
        grams = calc.grams_from_model(vol, area, density, costs)
        return grams, calc.minutes_from_grams(grams, costs), 'model', '', vol, area
    raise model3d.Unreadable('It has no filament weight or 3D shape to measure.')


def part_name(file_name):
    """“lamp_shade.stl” → “Lamp shade”."""
    n = ' '.join(file_name.rsplit('.', 1)[0].replace('_', ' ').replace('-', ' ').split())[:200]
    return n[:1].upper() + n[1:]


def make_estimate(info, file_name, file_size, name, filament, costs, who):
    """Save what model3d.read() measured. Raises model3d.Unreadable when there is nothing to price."""
    return make_estimate_parts([(file_name, file_size, info)], name, filament, costs, who)


def make_estimate_parts(parts, name, filament, costs, who):
    """One estimate for a product printed as one or more parts: [(file name, size in bytes, info)].
    Grams, time and weight are added up; the size is the largest part along each side."""
    density = filament.density if filament else Decimal('1.24')
    grams, minutes, kinds, sources, slicers, vol, area, tris, closed, dims = Decimal(0), 0, [], set(), [], 0, 0, 0, True, []
    for file_name, _, info in parts:
        try:
            g, m, src, slicer, v, a = _measure(info, density, costs)
        except model3d.Unreadable as e:
            raise model3d.Unreadable(f'“{file_name[:80]}”: {e}' if len(parts) > 1 else str(e))
        grams, minutes = grams + g, minutes + m
        kinds.append(info['kind']); sources.add(src); slicer and slicers.append(slicer)
        vol, area, tris = vol + (v or 0), area + (a or 0), tris + info['triangles']
        closed = closed and info['closed'] is not False
        if info['size']:
            dims.append(info['size'])
    size = tuple(max(d[i] for d in dims) for i in range(3)) if dims else (None, None, None)
    if len(parts) == 1:
        closed = parts[0][2]['closed']
    first = parts[0][0]
    name = (name or '').strip()[:200] or first.rsplit('.', 1)[0].replace('_', ' ').strip()[:200] or 'Untitled model'
    note = f'{len(parts)} parts: ' + ', '.join(part_name(f) for f, _, _ in parts) if len(parts) > 1 else ''
    return ModelEstimate.objects.create(
        name=name, file_name=(first if len(parts) == 1 else f'{first} + {len(parts) - 1} more')[:255], file_kind=kinds[0],
        file_size=sum(n for _, n, _ in parts), source='sliced' if sources == {'sliced'} else 'model', slicer=slicers[0] if slicers else '',
        size_x=size[0], size_y=size[1], size_z=size[2], volume_cm3=vol or None, area_cm2=area or None, triangles=tris, closed=closed,
        filament=filament, filament_name=filament.name if filament else '', grams=grams, minutes=minutes,
        weight_g=max(1, int(grams.to_integral_value())), note=note[:300], created_by=who)


@staff_required
def costing_model(request, pk):
    e = get_object_or_404(ModelEstimate.objects.select_related('filament', 'product'), pk=pk)
    costs = PrintCosts.current()
    errors = {}
    if request.method == 'POST':
        p = request.POST
        name = p.get('name', '').strip()[:200]
        grams = _num(p.get('grams'), Decimal('0.01'), 100000)
        hours, mins = _num(p.get('hours') or 0, 0, 2000, 0), _num(p.get('mins') or 0, 0, 59, 0)
        weight = _num(p.get('weight_g'), 1, 1000000, 0) if p.get('weight_g', '').strip() else None
        filament = Filament.objects.filter(pk=_num(p.get('filament'), 1, 10 ** 9, 0) or 0).first()
        if not name:
            errors['name'] = 'Give it a name.'
        if grams is None:
            errors['grams'] = 'Enter the grams of filament, more than 0.'
        if hours is None or mins is None:
            errors['time'] = 'Enter hours and minutes, e.g. 2 h 15 min.'
        if p.get('weight_g', '').strip() and weight is None:
            errors['weight_g'] = 'Enter whole grams, e.g. 120.'
        if not errors:
            e.name, e.grams, e.minutes, e.weight_g, e.note = name, grams, hours * 60 + mins, weight, p.get('note', '').strip()[:300]
            if filament:
                e.filament, e.filament_name = filament, filament.name
            e.save()
            messages.success(request, 'Saved. The price below uses the new numbers.')
            return redirect('manage:costing_model', pk=e.pk)
    bill = calc.price(e, costs)
    current = calc.at_price(e.product.base_price, bill, costs) if e.product else None
    return render(request, 'manage/costing_model.html', {
        'e': e, 'bill': bill, 'costs': costs, 'filaments': Filament.objects.all(), 'errors': errors, 'edit': _level(request),
        'current': current, 'here': 'models', 'products': Product.objects.select_related('category').only('pk', 'name', 'model_name', 'base_price', 'is_active', 'category__name').order_by('name'),
        'hours': e.minutes // 60, 'mins': e.minutes % 60, 'can_products': access.level_for(current_staff(request), 'products'),
    })


@staff_required
@require_POST
def costing_model_use(request, pk):
    """Link the model to a product, then open that product with the weight filled in."""
    e = get_object_or_404(ModelEstimate, pk=pk)
    product = Product.objects.filter(pk=_num(request.POST.get('product'), 1, 10 ** 9, 0) or 0).first()
    if not product:
        messages.error(request, 'Choose the product this model is for.')
        return redirect('manage:costing_model', pk=pk)
    e.product = product
    e.save(update_fields=['product', 'updated_at'])
    if access.allows(access.level_for(current_staff(request), 'products'), 'edit'):
        return redirect(reverse('manage:product_edit', args=[product.pk]) + f'?estimate={e.pk}#pf-stock')
    messages.success(request, f'Linked to “{product.name}”.')
    return redirect('manage:costing_model', pk=pk)


@staff_required
@require_POST
def costing_model_delete(request, pk):
    e = get_object_or_404(ModelEstimate, pk=pk)
    e.delete()
    messages.success(request, f'“{e.name}” removed. Products that used it keep their weight and price.')
    return redirect('manage:costing')


@staff_required
@require_POST
def costing_model_bulk_delete(request):
    """Remove the ticked models from the list."""
    ids = {checks.pk(v) for v in request.POST.getlist('pk')[:500]} - {0}
    gone = ModelEstimate.objects.filter(pk__in=ids)
    n = gone.count()
    if not n:
        messages.error(request, 'Tick the models you want to remove.')
        return redirect('manage:costing')
    gone.delete()
    messages.success(request, f'{n} model{"s" if n != 1 else ""} removed. Products that used them keep their weight and price.')
    return redirect('manage:costing')


# ── Cost settings and filaments ──────────────────────────────────────────────
SETTINGS = [
    # field, low, high, decimal places
    ('electricity_rate', 0, 100, 2), ('printer_watts', 1, 5000, 0), ('machine_per_hour', 0, 10000, 2),
    ('waste_percent', 0, 100, 2), ('packaging_cost', 0, 100000, 2), ('shipping_cost', 0, 100000, 2),
    ('payment_fee_percent', 0, 30, 2), ('margin_percent', 0, 1000, 2),
    ('wall_mm', Decimal('0.1'), 10, 2), ('infill_percent', 0, 100, 0), ('grams_per_hour', Decimal('0.1'), 10000, 1),
]


@staff_required
def costing_settings(request):
    costs = PrintCosts.current()
    if not Filament.objects.exists():
        for i, (n, dens) in enumerate(STARTER_FILAMENTS):
            Filament.objects.create(name=n, price_per_kg=0, density=Decimal(str(dens)), is_default=(i == 0))
    errors = {}
    if request.method == 'POST':
        for field, lo, hi, places in SETTINGS:
            v = _num(request.POST.get(field, ''), lo, hi, places)
            if v is None:
                errors[field] = f'Enter a number from {lo} to {hi:,}.'
            else:
                setattr(costs, field, v)
        rnd = _num(request.POST.get('round_to'), 1, 50, 0)
        costs.round_to = rnd if rnd in dict(PrintCosts.ROUND_CHOICES) else costs.round_to
        if not errors:
            costs.updated_by = _who(request)
            costs.save()
            messages.success(request, 'Cost settings saved. Every model price now uses them.')
            return redirect('manage:costing_settings')
    sample = ModelEstimate(grams=Decimal('100'), minutes=300, filament=_default_filament())
    return render(request, 'manage/costing_settings.html', {
        'costs': costs, 'errors': errors, 'filaments': Filament.objects.annotate(used=Count('estimates')),
        'edit': _level(request), 'here': 'settings', 'sample': calc.price(sample, costs) if sample.filament else None,
        'round_choices': PrintCosts.ROUND_CHOICES,
    })


@staff_required
@require_POST
def costing_filament_save(request):
    p = request.POST
    f = Filament.objects.filter(pk=_num(p.get('pk'), 1, 10 ** 9, 0) or 0).first() if p.get('pk') else Filament()
    if f is None:
        return redirect('manage:costing_settings')
    name = p.get('name', '').strip()[:60]
    per_kg, density = _num(p.get('price_per_kg'), 0, 100000), _num(p.get('density'), Decimal('0.5'), 5)
    problem = (not name and 'Give the filament a name, e.g. PLA Silk.') or (per_kg is None and 'Enter the price for 1 kg, e.g. 1200.') \
        or (density is None and 'Enter the density from 0.5 to 5 g/cm³ (PLA is 1.24).') or \
        (Filament.objects.filter(name__iexact=name).exclude(pk=f.pk).exists() and f'You already have a filament called {name}.')
    if problem:
        messages.error(request, f'Not saved. {problem}')
        return redirect(reverse('manage:costing_settings') + '#filaments')
    f.name, f.price_per_kg, f.density = name, per_kg, density
    f.is_active = p.get('is_active', '1') == '1' or bool(p.get('is_default'))
    f.save()
    if p.get('is_default') or not Filament.objects.filter(is_default=True, is_active=True).exists():
        Filament.objects.exclude(pk=f.pk).update(is_default=False)
        Filament.objects.filter(pk=f.pk).update(is_default=True, is_active=True)
    messages.success(request, f'{f.name} saved at ₹{f.price_per_kg:,.2f} per kg.')
    return redirect(reverse('manage:costing_settings') + '#filaments')


@staff_required
@require_POST
def costing_filament_delete(request, pk):
    f = get_object_or_404(Filament, pk=pk)
    if Filament.objects.count() == 1:
        messages.error(request, 'Keep at least one filament, so prices can be worked out.')
        return redirect(reverse('manage:costing_settings') + '#filaments')
    was_default = f.is_default
    f.delete()
    if was_default:
        nxt = Filament.objects.filter(is_active=True).first() or Filament.objects.first()
        Filament.objects.filter(pk=nxt.pk).update(is_default=True, is_active=True)
    messages.success(request, f'{f.name} removed. Models that used it keep their grams; choose a new filament on them for a price.')
    return redirect(reverse('manage:costing_settings') + '#filaments')
