"""Seller Hub catalogue: the Products list, Categories and Inventory pages.

Sales and view numbers here are real: units from paid orders that were not
cancelled, and product page views recorded by the visit tracker, both over
the last 30 days.
"""
from datetime import timedelta
from decimal import Decimal

from django.contrib import messages
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, F, IntegerField, OuterRef, Q, Subquery, Sum, Value
from django.db.models.functions import Coalesce
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from store.models import Category, CategoryImage, OrderItem, Product, SiteVisit

from . import access
from .checks import money
from .decorators import staff_required
from .middleware import current_staff

DAYS = 30


def _since():
    return timezone.now() - timedelta(days=DAYS)


def _sold_sub(since, ref='pk', field='product'):
    items = (OrderItem.objects.filter(**{field: OuterRef(ref)}, order__payment_status='paid', order__created_at__gte=since)
             .exclude(order__status='cancelled').values(field).annotate(s=Sum('quantity')).values('s'))
    return Coalesce(Subquery(items, output_field=IntegerField()), Value(0))


def _views_sub(since):
    v = (SiteVisit.objects.filter(product=OuterRef('pk'), kind='page', created_at__gte=since)
         .values('product').annotate(c=Count('id')).values('c'))
    return Coalesce(Subquery(v, output_field=IntegerField()), Value(0))


def stock_state(p):
    """('mto' | 'out' | 'low' | 'ok', label) — the same rule everywhere in Seller Hub."""
    if not p.track_inventory:
        return 'mto', 'Made to order'
    if p.stock <= 0:
        return 'out', 'Out of stock'
    if p.stock <= p.low_stock_threshold:
        return 'low', 'Low stock'
    return 'ok', 'In stock'


# Filters shared by the Products and Inventory tabs
_TRACKED = Q(track_inventory=True)
STOCK_FILTERS = {
    'out': _TRACKED & Q(stock__lte=0),
    'low': _TRACKED & Q(stock__gt=0, stock__lte=F('low_stock_threshold')),
    'mto': Q(track_inventory=False),
    'ok': _TRACKED & Q(stock__gt=F('low_stock_threshold')),
    'attention': _TRACKED & Q(stock__lte=F('low_stock_threshold')),
}


def _search(qs, q):
    if q:
        qs = qs.filter(Q(name__icontains=q) | Q(slug__icontains=q) | Q(category__name__icontains=q) | Q(model_name__icontains=q))
    return qs


def _category_filter(qs, cat):
    if cat == 'none':
        return qs.filter(category__isnull=True)
    if cat and cat.isdecimal():
        return qs.filter(category_id=int(cat))
    return qs


def _querystring(request, drop=('page',)):
    params = request.GET.copy()
    for k in drop:
        params.pop(k, None)
    return params.urlencode()


def _level(request, section):
    me = current_staff(request)
    return access.level_for(me, section) if me else 'full'


# ─── PRODUCTS ────────────────────────────────────────────────────────────────
PRODUCT_TABS = [('', 'All'), ('live', 'Live'), ('hidden', 'Hidden'), ('out', 'Out of stock'), ('low', 'Low stock'), ('mto', 'Made to order')]
PRODUCT_SORTS = [('new', 'Newest first'), ('updated', 'Recently updated'), ('name', 'Name A–Z'),
                 ('price_low', 'Price: low to high'), ('price_high', 'Price: high to low'),
                 ('sold', 'Best selling (30 days)'), ('views', 'Most viewed (30 days)'), ('stock', 'Stock: lowest first')]
_PRODUCT_ORDER = {'new': ['-created_at'], 'updated': ['-updated_at'], 'name': ['name'], 'price_low': ['base_price', 'name'],
                  'price_high': ['-base_price', 'name'], 'sold': ['-sold30', 'name'], 'views': ['-views30', 'name'],
                  'stock': ['-track_inventory', 'stock', 'name']}


@staff_required
def products_list(request):
    tab = request.GET.get('tab', '')
    if tab not in dict(PRODUCT_TABS):
        tab = ''
    q = request.GET.get('q', '').strip()
    cat = request.GET.get('category', '')
    sort = request.GET.get('sort', 'new')
    if sort not in _PRODUCT_ORDER:
        sort = 'new'
    view_mode = 'grid' if request.GET.get('view') == 'grid' else 'table'

    base = _category_filter(_search(Product.objects.all(), q), cat)
    counts = {
        '': base.count(), 'all': base.count(), 'live': base.filter(is_active=True).count(), 'hidden': base.filter(is_active=False).count(),
        **{k: base.filter(STOCK_FILTERS[k]).count() for k in ('out', 'low', 'mto')},
    }
    qs = base
    if tab == 'live':
        qs = qs.filter(is_active=True)
    elif tab == 'hidden':
        qs = qs.filter(is_active=False)
    elif tab:
        qs = qs.filter(STOCK_FILTERS[tab])
    since = _since()
    qs = (qs.select_related('category').prefetch_related('images')
          .annotate(sold30=_sold_sub(since), views30=_views_sub(since)).order_by(*_PRODUCT_ORDER[sort], '-pk'))

    page = Paginator(qs, 24 if view_mode == 'grid' else 25).get_page(request.GET.get('page'))
    for p in page.object_list:
        p.state, p.state_label = stock_state(p)
    total_all = Product.objects.count()
    return render(request, 'manage/products.html', {
        'page': page, 'products': page.object_list, 'counts': counts, 'tab': tab, 'tabs': PRODUCT_TABS,
        'search': q, 'selected_cat': cat, 'sort': sort, 'sorts': PRODUCT_SORTS, 'view_mode': view_mode,
        'categories': Category.objects.order_by('display_order', 'name'),
        'uncategorized': Product.objects.filter(category__isnull=True).count(),
        'total_all': total_all, 'filtered': bool(q or cat),
        'qs': _querystring(request), 'qs_tabless': _querystring(request, drop=('page', 'tab')),
        'qs_viewless': _querystring(request, drop=('page', 'view')),
        'days': DAYS,
    })


BULK_ACTIONS = {
    'show': ('is_active', True, 'shown in the store'),
    'hide': ('is_active', False, 'hidden from the store'),
    'feature': ('is_featured', True, 'marked featured'),
    'unfeature': ('is_featured', False, 'no longer featured'),
    'bestseller': ('is_bestseller', True, 'marked bestseller'),
    'unbestseller': ('is_bestseller', False, 'no longer marked bestseller'),
}


@staff_required
@require_POST
def product_bulk(request):
    """Apply one action to the ticked products."""
    action = request.POST.get('action', '')
    ids = [int(i) for i in request.POST.getlist('ids') if str(i).isdecimal()][:500]
    back = request.POST.get('next') or reverse('manage:products')
    if not back.startswith('/manage/'):
        back = reverse('manage:products')
    ajax = request.headers.get('X-Requested-With') == 'XMLHttpRequest'

    def done(ok, msg, status=200):
        if ajax:
            return JsonResponse({'success': ok, 'message': msg}, status=status)
        (messages.success if ok else messages.error)(request, msg)
        return redirect(back)

    products = list(Product.objects.filter(pk__in=ids))
    if not products:
        return done(False, 'Tick at least one product first.', 400)
    n = len(products)
    noun = f'{n} product{"s" if n != 1 else ""}'
    if action == 'delete':
        with transaction.atomic():
            for p in products:
                p.delete()
        return done(True, f'Deleted {noun}.')
    if action == 'category':
        raw = request.POST.get('category', '')
        target = None
        if raw and raw != 'none':
            target = Category.objects.filter(pk=raw).first() if raw.isdecimal() else None
            if not target:
                return done(False, 'Choose a category to move them to.', 400)
        with transaction.atomic():
            for p in products:
                if p.category_id != (target.pk if target else None):
                    p.category = target
                    p.save(update_fields=['category', 'updated_at'])
        return done(True, f'Moved {noun} to {target.name if target else "No category"}.')
    if action not in BULK_ACTIONS:
        return done(False, 'Choose what to do with the ticked products.', 400)
    field, value, said = BULK_ACTIONS[action]
    with transaction.atomic():
        for p in products:
            if getattr(p, field) != value:
                setattr(p, field, value)
                p.save(update_fields=[field, 'updated_at'])
    return done(True, f'{noun[0].upper() + noun[1:]} {said}.')


# ─── CATEGORIES ──────────────────────────────────────────────────────────────
@staff_required
def categories_list(request):
    q = request.GET.get('q', '').strip()
    since = _since()
    sold = (OrderItem.objects.filter(product__category=OuterRef('pk'), order__payment_status='paid', order__created_at__gte=since)
            .exclude(order__status='cancelled').values('product__category').annotate(s=Sum('quantity')).values('s'))
    cats = (Category.objects.prefetch_related('images')
            .annotate(n_total=Count('products', distinct=True),
                      n_live=Count('products', filter=Q(products__is_active=True), distinct=True),
                      n_alert=Count('products', filter=Q(products__track_inventory=True, products__stock__lte=F('products__low_stock_threshold')), distinct=True),
                      sold30=Coalesce(Subquery(sold, output_field=IntegerField()), Value(0)))
            .order_by('display_order', 'name'))
    all_cats = list(cats)
    shown = [c for c in all_cats if not q or q.lower() in c.name.lower() or q.lower() in (c.description or '').lower()]
    ids = [c.pk for c in all_cats]
    for c in shown:
        i = ids.index(c.pk)
        c.can_up, c.can_down = i > 0, i < len(ids) - 1
        c.cover = c.images.all()[0] if c.images.all() else None
    return render(request, 'manage/categories.html', {
        'categories': shown, 'search': q, 'days': DAYS,
        'kpi': {'total': len(all_cats), 'live': sum(1 for c in all_cats if c.is_active),
                'hidden': sum(1 for c in all_cats if not c.is_active),
                'empty': sum(1 for c in all_cats if not c.n_total)},
        'uncategorized': Product.objects.filter(category__isnull=True).count(),
    })


@staff_required
@require_POST
def category_toggle(request, pk):
    cat = get_object_or_404(Category, pk=pk)
    cat.is_active = not cat.is_active
    cat.save(update_fields=['is_active'])
    return JsonResponse({'success': True, 'is_active': cat.is_active})


@staff_required
@require_POST
def category_move(request, pk):
    """Swap a category with its neighbour in the shop order (up / down)."""
    cats = list(Category.objects.order_by('display_order', 'name'))
    idx = next((i for i, c in enumerate(cats) if c.pk == pk), None)
    if idx is None:
        return JsonResponse({'success': False}, status=404)
    j = idx - 1 if request.POST.get('dir') == 'up' else idx + 1
    if 0 <= j < len(cats):
        cats[idx], cats[j] = cats[j], cats[idx]
        with transaction.atomic():
            for n, c in enumerate(cats):
                if c.display_order != n:
                    c.display_order = n
                    c.save(update_fields=['display_order'])
    if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
        return JsonResponse({'success': True})
    return redirect('manage:categories')


MAX_CATEGORY_IMAGES = 12


def _ajax(request):
    return request.headers.get('X-Requested-With') == 'XMLHttpRequest'


def _check_images(cat, files):
    """Problems with the uploaded files, before anything is saved."""
    from store.views import _validate_uploaded_image
    errors = []
    have = cat.images.count() if cat and cat.pk else 0
    if have + len(files) > MAX_CATEGORY_IMAGES:
        errors.append(f'A category can have up to {MAX_CATEGORY_IMAGES} images'
                      + (f' — it already has {have}.' if have else '.'))
    for f in files:
        ok, msg = _validate_uploaded_image(f)
        if ok and not f.name.lower().endswith(('.heic', '.heif')):
            try:   # make sure it really is a picture, not a renamed file
                from PIL import Image
                Image.open(f).verify()
            except Exception:
                ok, msg = False, f'“{f.name}” could not be read as an image.'
            finally:
                f.seek(0)
        if not ok:
            errors.append(msg)
    return errors


def _save_images(cat, files):
    """Add the files after the category's existing images, in the order chosen."""
    last = cat.images.order_by('-display_order').values_list('display_order', flat=True).first()
    nxt = 0 if last is None else last + 1
    saved = 0
    for f in files:
        try:
            CategoryImage.objects.create(category=cat, image=f, display_order=nxt)
            nxt += 1; saved += 1
        except Exception:
            pass   # storage hiccup: keep the category and the other images
    return saved


def _read_category_form(request, cat):
    name = request.POST.get('name', '').strip()[:100]
    errors = [] if name else ['Give the category a name.']
    dup = Category.objects.filter(name__iexact=name).exclude(pk=cat.pk).first() if name else None
    if dup:
        errors.append(f'There is already a category called “{dup.name}”.')
    cat.name = name or cat.name
    cat.description = request.POST.get('description', '').strip()[:5000]
    try:
        cat.display_order = min(100000, max(0, int(request.POST.get('display_order', cat.display_order or 0) or 0)))
    except (TypeError, ValueError):
        pass
    cat.is_active = 'is_active' in request.POST
    return errors


def _category_reply(request, ok, errors=None, cat=None, saved=0, redirect_to=None, created=False):
    if _ajax(request):
        if not ok:
            return JsonResponse({'success': False, 'error': ' '.join(errors)}, status=400)
        return JsonResponse({'success': True, 'id': cat.pk, 'name': cat.name, 'images': saved,
                             'edit_url': reverse('manage:category_edit', args=[cat.pk])})
    if not ok:
        for e in errors:
            messages.error(request, e)
        return None
    extra = f' with {saved} image{"s" if saved != 1 else ""}' if saved else ''
    messages.success(request, f'Category “{cat.name}” {"added" if created else "saved"}{extra}.')
    return redirect(redirect_to or 'manage:categories')


@staff_required
def category_add(request):
    cat = Category()
    if request.method == 'POST':
        files = request.FILES.getlist('images')
        errors = _read_category_form(request, cat) + _check_images(None, files)
        if errors:
            reply = _category_reply(request, False, errors)
            return reply or render(request, 'manage/category_form.html', {'category': None, 'max_images': MAX_CATEGORY_IMAGES})
        with transaction.atomic():
            if 'display_order' not in request.POST:
                cat.display_order = Category.objects.count()
            cat.save()
        saved = _save_images(cat, files)
        return _category_reply(request, True, cat=cat, saved=saved, created=True)
    return render(request, 'manage/category_form.html', {'category': None, 'max_images': MAX_CATEGORY_IMAGES})


@staff_required
def category_edit(request, pk):
    cat = get_object_or_404(Category, pk=pk)
    if request.method == 'POST':
        files = request.FILES.getlist('images')
        errors = _read_category_form(request, cat) + _check_images(cat, files)
        if errors:
            cat.refresh_from_db()
            reply = _category_reply(request, False, errors)
            return reply or render(request, 'manage/category_form.html', {'category': cat, 'max_images': MAX_CATEGORY_IMAGES})
        cat.save()
        saved = _save_images(cat, files)
        return _category_reply(request, True, cat=cat, saved=saved, redirect_to=reverse('manage:category_edit', args=[cat.pk]))
    return render(request, 'manage/category_form.html', {'category': cat, 'max_images': MAX_CATEGORY_IMAGES})


@staff_required
@require_POST
def category_image_cover(request, pk):
    """Make one saved image the category's cover (first); the rest keep their order."""
    img = get_object_or_404(CategoryImage, pk=pk)
    imgs = [img] + [i for i in img.category.images.order_by('display_order', 'pk') if i.pk != img.pk]
    with transaction.atomic():
        for n, i in enumerate(imgs):
            if i.display_order != n:
                i.display_order = n
                i.save(update_fields=['display_order'])
    return JsonResponse({'success': True})


# ─── INVENTORY ───────────────────────────────────────────────────────────────
INV_TABS = [('', 'All'), ('attention', 'Needs restock'), ('out', 'Out of stock'), ('low', 'Low stock'), ('ok', 'In stock'), ('mto', 'Made to order')]
INV_SORTS = [('stock', 'Stock: lowest first'), ('cover', 'Runs out soonest'), ('sold', 'Best selling (30 days)'), ('name', 'Name A–Z'), ('updated', 'Recently updated')]
_INV_ORDER = {'stock': ['-track_inventory', 'stock', 'name'], 'sold': ['-sold30', 'name'], 'name': ['name'], 'updated': ['-updated_at']}


@staff_required
def inventory(request):
    tab = request.GET.get('tab', '')
    if tab not in dict(INV_TABS):
        tab = ''
    q = request.GET.get('q', '').strip()
    cat = request.GET.get('category', '')
    sort = request.GET.get('sort', 'stock')
    if sort not in dict(INV_SORTS):
        sort = 'stock'

    tracked = Product.objects.filter(track_inventory=True)
    kpi = {
        'units': tracked.filter(stock__gt=0).aggregate(s=Sum('stock'))['s'] or 0,
        'value': sum((p.base_price * p.stock for p in tracked.filter(stock__gt=0).only('base_price', 'stock')), Decimal('0')),
        'out': Product.objects.filter(STOCK_FILTERS['out']).count(),
        'low': Product.objects.filter(STOCK_FILTERS['low']).count(),
        'mto': Product.objects.filter(STOCK_FILTERS['mto']).count(),
        'total': Product.objects.count(),
    }
    base = _category_filter(_search(Product.objects.all(), q), cat)
    counts = {'': base.count(), 'all': base.count(), **{k: base.filter(STOCK_FILTERS[k]).count() for k in ('attention', 'out', 'low', 'ok', 'mto')}}
    qs = base.filter(STOCK_FILTERS[tab]) if tab else base
    since = _since()
    qs = qs.select_related('category').prefetch_related('images').annotate(sold30=_sold_sub(since))

    if sort == 'cover':
        rows = list(qs.order_by('name'))
    else:
        rows = None
        qs = qs.order_by(*_INV_ORDER[sort], '-pk')

    def decorate(p):
        p.state, p.state_label = stock_state(p)
        p.per_day = p.sold30 / DAYS
        p.cover_days = None
        if p.track_inventory and p.sold30:
            p.cover_days = int(max(p.stock, 0) / p.per_day)
        return p

    if rows is not None:
        for p in rows:
            decorate(p)
        # Tracked items that are selling come first, soonest to run out at the top.
        rows.sort(key=lambda p: (p.cover_days is None, p.cover_days if p.cover_days is not None else 0, p.name.lower()))
        page = Paginator(rows, 50).get_page(request.GET.get('page'))
    else:
        page = Paginator(qs, 50).get_page(request.GET.get('page'))
        for p in page.object_list:
            decorate(p)
    return render(request, 'manage/inventory.html', {
        'page': page, 'products': page.object_list, 'kpi': kpi, 'counts': counts, 'tab': tab, 'tabs': INV_TABS,
        'search': q, 'selected_cat': cat, 'sort': sort, 'sorts': INV_SORTS, 'days': DAYS,
        'categories': Category.objects.order_by('display_order', 'name'),
        'uncategorized': Product.objects.filter(category__isnull=True).count(),
        'qs': _querystring(request), 'qs_tabless': _querystring(request, drop=('page', 'tab')),
    })


def _int(raw, lo=0, hi=1000000):
    try:
        v = int(str(raw).strip())
    except (TypeError, ValueError):
        return None
    return v if lo <= v <= hi else None


@staff_required
@require_POST
def inventory_update(request, pk):
    """Save any of stock, low-stock alert level and price for one product."""
    product = get_object_or_404(Product, pk=pk)
    fields, errors = [], []
    if 'stock' in request.POST:
        v = _int(request.POST['stock'])
        if v is None:
            errors.append('Stock must be a whole number, 0 or more.')
        elif v != product.stock:
            product.stock = v; fields.append('stock')
    if 'low_stock_threshold' in request.POST:
        v = _int(request.POST['low_stock_threshold'], 0, 100000)
        if v is None:
            errors.append('Alert level must be a whole number, 0 or more.')
        elif v != product.low_stock_threshold:
            product.low_stock_threshold = v; fields.append('low_stock_threshold')
    if 'price' in request.POST:
        v = money(request.POST['price'])
        if not v:
            errors.append('Price must be more than ₹0.')
        elif v != product.base_price:
            product.base_price = v; fields.append('base_price')
    if errors:
        return JsonResponse({'success': False, 'error': ' '.join(errors), 'stock': product.stock,
                             'low_stock_threshold': product.low_stock_threshold, 'price': str(product.base_price)}, status=400)
    if fields:
        product.save(update_fields=fields + ['updated_at'])
    state, label = stock_state(product)
    return JsonResponse({'success': True, 'changed': bool(fields), 'stock': product.stock, 'state': state, 'label': label,
                         'low_stock_threshold': product.low_stock_threshold, 'price': str(product.base_price)})


@staff_required
@require_POST
def inventory_toggle_tracking(request, pk):
    product = get_object_or_404(Product, pk=pk)
    product.track_inventory = request.POST.get('track_inventory', 'true').lower() == 'true'
    product.save(update_fields=['track_inventory', 'updated_at'])
    state, label = stock_state(product)
    return JsonResponse({'success': True, 'track_inventory': product.track_inventory, 'state': state, 'label': label})
