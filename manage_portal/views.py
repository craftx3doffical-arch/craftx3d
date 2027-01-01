import logging
from django import forms
from django.core.exceptions import ValidationError
from django.core.validators import URLValidator
from django.urls import reverse
from store.deals import clear_deal_cache
from django.shortcuts import render, redirect, get_object_or_404
from django.conf import settings as django_settings
from django.http import JsonResponse, HttpResponse
from django.views.decorators.http import require_POST
from django.db import transaction
from django.db.models import Sum, Count, Avg, Q
from django.utils import timezone
from django.contrib import messages
import json
from .utils import safe_csv
from . import checks
from .decorators import staff_required, admin_required
from .models import StaffUser
from store.models import (
    Product, Category, CategoryImage, ProductImage, ProductFAQ,
    Review, Order, OrderItem, Coupon, HelpFAQ, Enquiry, Banner, BannerImage,
    AboutPageContent, StoreSettings, UserProfile, PackagingType,
    SizeOption, PackSizeOption, TermsCondition, PrivacyPolicy,
    RefundPolicy, ShippingPolicy, ContactInfo, CustomOrderPolicy, ProductDisclaimer,
    HomeTile, HeroSlide, HomeProductPick, DealSection, DealItem,
)
from django.contrib.auth.models import User


# ─── AUTH ────────────────────────────────────────────────────────────────────
# Sign-in, sign-out and check-out live in team_views.py (role tabs + attendance).
from .team_views import manage_login, manage_logout  # noqa: E402,F401
from .dashboard_views import dashboard  # noqa: E402,F401
from .catalog_views import (  # noqa: E402,F401
    products_list, product_bulk, categories_list, category_toggle, category_move,
    category_add, category_edit, category_image_cover,
    inventory, inventory_update, inventory_toggle_tracking)
from .content_views import (  # noqa: F401  (url names point here)
    faqs_list, faq_add, faq_edit, faq_delete, faq_toggle, faq_move,
    terms_list, terms_add, terms_edit, terms_delete, terms_toggle, terms_move,
    privacy_list, privacy_add, privacy_edit, privacy_delete, privacy_toggle, privacy_move,
    refund_list, refund_add, refund_edit, refund_delete, refund_toggle, refund_move,
    shipping_list, shipping_add, shipping_edit, shipping_delete, shipping_toggle, shipping_move,
    custom_order_policy_list, custom_order_policy_add, custom_order_policy_edit,
    custom_order_policy_delete, custom_order_policy_toggle, custom_order_policy_move,
    product_disclaimer_list, product_disclaimer_add, product_disclaimer_edit,
    product_disclaimer_delete, product_disclaimer_toggle, product_disclaimer_move,
)
from .page_views import about_page, contact_info_edit  # noqa: F401
from .enquiry_views import (  # noqa: E402,F401
    enquiries_list, custom_enquiries_list, enquiry_update_status, enquiry_delete, export_enquiries, export_custom_enquiries)
from .coupon_views import coupons_list, coupon_add, coupon_edit, coupon_toggle, coupon_delete  # noqa: E402,F401
from .order_views import (  # noqa: E402,F401
    orders_list, order_detail_manage, order_update_status, delivered_orders, cancelled_orders)


# ─── DASHBOARD ───────────────────────────────────────────────────────────────
# ─── PRODUCTS ────────────────────────────────────────────────────────────────


@staff_required
def product_add(request):
    from . import ai_views
    prefill = _from_estimate(request)
    categories = Category.objects.filter(is_active=True)
    packaging_types = PackagingType.objects.filter(is_active=True)
    if request.method == 'POST':
        problem = _product_problem(request)
        if problem:
            messages.error(request, f'Not saved. {problem}')
            draft = checks.pk(request.POST.get('ai_draft'))
            return redirect('manage:ai_listing_detail', pk=draft) if draft else redirect(request.path)
        product = _save_product(request, None)
        if product:
            from .ai_views import link_draft
            link_draft(request, product)
            messages.success(request, f'Product "{product.name}" added successfully.')
            return redirect('manage:products')
    from store.models import CUSTOMIZATION_TYPE_CHOICES, HIGHLIGHT_ICONS
    return render(request, 'manage/product_form.html', {
        'categories': categories,
        'packaging_types': packaging_types,
        'product': None,
        'customization_types': _customization_choices(None),
        'highlight_icons': HIGHLIGHT_ICONS,
        'store_brand': _store_brand(),
        'video_max_mb': _video_max_mb(),
        'prefill': prefill,
        'ai': ai_views.form_context(request, prefill, new=True),
    })


@staff_required
def product_edit(request, pk):
    from . import ai_views
    prefill = _from_estimate(request)
    product = get_object_or_404(Product, pk=pk)
    categories = Category.objects.filter(is_active=True)
    packaging_types = PackagingType.objects.filter(is_active=True)
    if request.method == 'POST':
        problem = _product_problem(request)
        if problem:
            messages.error(request, f'Not saved. {problem}')
            return redirect(request.path)
        product = _save_product(request, product)
        if product:
            messages.success(request, f'Product "{product.name}" updated.')
            return redirect('manage:products')
    from store.models import CUSTOMIZATION_TYPE_CHOICES, HIGHLIGHT_ICONS
    # Properly serialize customization_data to valid JSON for the builder
    customization_data_json = json.dumps(product.customization_data or {})
    return render(request, 'manage/product_form.html', {
        'categories': categories,
        'packaging_types': packaging_types,
        'product': product,
        'customization_types': _customization_choices(product),
        'highlight_icons': HIGHLIGHT_ICONS,
        'store_brand': _store_brand(),
        'video_max_mb': _video_max_mb(),
        'customization_data_json': customization_data_json,
        'prefill': prefill,
        'ai': ai_views.form_context(request, prefill, new=False),
    })


def _from_estimate(request):
    """Print costs → 'Use on a product': the model's name, weight and suggested price, for people who may see Print costs."""
    from . import access, costing
    from .middleware import current_staff
    from .models import ModelEstimate, PrintCosts
    raw = request.GET.get('estimate', '')
    if not checks.pk(raw) or not access.level_for(current_staff(request), 'costing'):
        return None
    e = ModelEstimate.objects.select_related('filament').filter(pk=checks.pk(raw)).first()
    if not e:
        return None
    bill = costing.price(e, PrintCosts.current())
    return {'pk': e.pk, 'name': e.name, 'weight': e.weight_g, 'price': bill['price'], 'cost': bill['cost'], 'profit': bill['profit'], 'size': e.size_text}


HIDDEN_CUSTOMIZATION_TYPES = ('photo', 'miniature')   # no longer offered when adding a product


def _customization_choices(product=None):
    """Customization types for the product form. Photography Accessories and
    3D Miniatures are no longer offered, except on a product that already uses one."""
    from store.models import CUSTOMIZATION_TYPE_CHOICES
    current = getattr(product, 'customization_type', None)
    return [(v, l) for v, l in CUSTOMIZATION_TYPE_CHOICES if v not in HIDDEN_CUSTOMIZATION_TYPES or v == current]


def _store_brand():
    from store.models import StoreSettings
    s = StoreSettings.objects.first()
    return ((s.company_legal_name or s.store_name) if s else '') or 'CraftX3D'


def _clip(v, n):
    return (v or '').strip()[:n]


def _pairs(data, a, b, la=120, lb=500):
    """Zip two repeated inputs into [{a, b}] rows, dropping rows where both are empty."""
    out = []
    for x, y in zip(data.getlist(a), data.getlist(b)):
        x, y = _clip(x, la), _clip(y, lb)
        if x or y:
            out.append((x, y))
    return out


def _save_info_blocks(product, data):
    """Product highlights, All details (Specifications, Manufacturer info) and
    Know before you buy. Only runs when the new product form sent them."""
    from store.models import HIGHLIGHT_ICONS
    icons = {k for k, _ in HIGHLIGHT_ICONS}
    product.show_highlights = 'show_highlights' in data
    product.highlights_title = _clip(data.get('highlights_title'), 100) or 'Product highlights'
    product.highlights_subtitle = _clip(data.get('highlights_subtitle'), 150)
    product.highlights = [{'icon': i if i in icons else 'check-circle', 'text': t}
                          for i, t in _pairs(data, 'hl_icon[]', 'hl_text[]', 40, 160) if t][:20]

    product.all_details_title = _clip(data.get('all_details_title'), 100) or 'All details'
    product.show_showcase = 'show_showcase' in data
    product.showcase_title = _clip(data.get('showcase_title'), 60) or 'Showcase'
    product.show_specs = 'show_specs' in data
    product.specs_title = _clip(data.get('specs_title'), 60) or 'Specifications'
    groups = []
    for g in data.getlist('spec_group[]')[:20]:
        if not g.isalnum():
            continue
        rows = [{'label': l, 'value': v} for l, v in _pairs(data, f'spec_label_{g}[]', f'spec_value_{g}[]', 80, 300) if l and v]
        if rows:
            groups.append({'title': _clip(data.get(f'spec_gtitle_{g}'), 80), 'rows': rows[:40]})
    product.spec_groups = groups
    product.show_manufacturer = 'show_manufacturer' in data
    product.manufacturer_title = _clip(data.get('manufacturer_title'), 60) or 'Manufacturer info'
    product.manufacturer_rows = [{'label': l, 'value': v} for l, v in _pairs(data, 'mf_label[]', 'mf_value[]', 100, 400) if l and v][:20]

    product.show_know = 'show_know' in data
    product.know_title = _clip(data.get('know_title'), 100) or 'Know before you buy'
    product.know_points = [{'title': t, 'text': x} for t, x in _pairs(data, 'kb_title[]', 'kb_text[]', 80, 300)][:12]
    product.know_note = _clip(data.get('know_note'), 150)


def _save_showcase(request, product):
    """Showcase photos: keep / reorder / retitle the existing ones, add new ones,
    and delete the ones staff removed from the list."""
    from store.models import ProductShowcase
    data, files = request.POST, request.FILES
    existing = {str(s.pk): s for s in product.showcase.all()}
    kept, failed = set(), False
    for order, key in enumerate(data.getlist('sc_key[]')[:30]):
        title, sub = _clip(data.get(f'sc_title_{key}'), 120), _clip(data.get(f'sc_sub_{key}'), 200)
        img = files.get(f'sc_img_{key}')
        if key.startswith('e') and key[1:] in existing:
            s = existing[key[1:]]
            kept.add(key[1:])
            s.title, s.subtitle, s.display_order = title, sub, order
            if img:
                s.image = img
            try:
                s.save()
            except Exception:
                failed = True
        elif key.startswith('n') and key[1:].isdecimal() and img:
            try:
                ProductShowcase.objects.create(product=product, image=img, title=title, subtitle=sub, display_order=order)
            except Exception:
                failed = True
    for pk, s in existing.items():
        if pk not in kept:
            s.delete()
    if failed:
        messages.warning(request, 'One or more showcase photos could not be saved — please try uploading them again.')


def _video_max_mb():
    from django.conf import settings as conf
    return conf.PRODUCT_VIDEO_MAX_MB


def _video_problem(request):
    """Why the uploaded product video can't be used, or ''."""
    from django.conf import settings as conf
    f = request.FILES.get('video')
    if not f:
        return ''
    if not f.name.lower().endswith(('.mp4', '.mov', '.m4v', '.webm')):
        return 'The video must be an MP4, MOV or WebM file.'
    if f.size > conf.PRODUCT_VIDEO_MAX_MB * 1024 * 1024:
        return f'The video is too big. Use one under {conf.PRODUCT_VIDEO_MAX_MB} MB.'
    head = f.read(16)
    f.seek(0)
    if head[4:8] not in (b'ftyp', b'moov', b'mdat', b'wide', b'free', b'skip') and head[:4] != b'\x1aE\xdf\xa3':
        return 'This file is not a working video. Please export it again as MP4.'
    return ''


def _product_problem(request):
    """Why the product form can't be saved, or ''. Nothing is saved when there is a reason."""
    from store.views import _validate_uploaded_image
    data = request.POST
    if not data.get('name', '').strip():
        return 'Give the product a name.'
    price = checks.money(data.get('base_price', ''))
    if not price:
        return 'Enter a selling price of more than ₹0.'
    if data.get('compare_price', '').strip() and checks.money(data['compare_price']) is None:
        return 'The M.R.P. is not a valid amount.'
    if data.get('parcel_charge_price', '').strip() and checks.money(data['parcel_charge_price']) is None:
        return 'The parcel fee is not a valid amount.'
    for field in request.FILES:
        if field != 'video':
            for f in request.FILES.getlist(field):
                ok, why = _validate_uploaded_image(f)
                if not ok:
                    return why
    return _video_problem(request)


def _save_product(request, product=None):
    data = request.POST
    files = request.FILES
    if not product:
        product = Product()
    product.name = data.get('name', '').strip()
    cat_id = data.get('category')
    if cat_id:
        product.category = Category.objects.filter(pk=checks.pk(cat_id)).first() or product.category
    product.base_price = checks.money(data.get('base_price')) or 0
    product.compare_price = checks.money(data.get('compare_price')) or None
    old_video = product.video.name if product.video else None
    if files.get('video'):
        product.video = files['video']
    elif data.get('remove_video') == '1':
        product.video = None
    product.show_sale_timer = 'show_sale_timer' in data
    product.sale_timer_label = data.get('sale_timer_label', '').strip() or 'Sale ends in:'
    product.show_sale_stock = 'show_sale_stock' in data
    product.sale_stock_text = data.get('sale_stock_text', '').strip() or 'Only {n} left at this price!'
    _ends = data.get('sale_timer_ends_at', '').strip()
    if _ends:
        from django.utils.dateparse import parse_datetime
        try:
            _dt = parse_datetime(_ends)
        except ValueError:          # looks like a date but is not one, e.g. 31 February
            _dt = None
        if _dt is not None and 2000 <= _dt.year <= 2100:
            if timezone.is_naive(_dt):
                _dt = timezone.make_aware(_dt, timezone.get_current_timezone())
            product.sale_timer_ends_at = _dt
    else:
        product.sale_timer_ends_at = None
    product.show_mega_deal = 'show_mega_deal' in data
    product.mega_deal_label = data.get('mega_deal_label', '').strip() or 'Mega Festival Deal'
    product.show_parcel_charge = 'show_parcel_charge' in data
    product.parcel_charge_title = data.get('parcel_charge_title', '').strip() or 'Parcel & Packaging Fee'
    product.parcel_charge_price = checks.money(data.get('parcel_charge_price')) or 0
    # Fully editable: whatever the admin types is saved as-is; leaving it empty hides the badge.
    product.parcel_charge_free_label = data.get('parcel_charge_free_label', '').strip()[:100]
    _ctype = data.get('customization_type', 'none')
    _allowed = {v for v, _ in _customization_choices(product if product.pk else None)}
    product.customization_type = _ctype if _ctype in _allowed else 'none'
    product.description = data.get('description', '')
    product.description_title = data.get('description_title', '').strip() or 'Product Description'
    product.materials = data.get('materials', '')
    product.materials_title = data.get('materials_title', '').strip() or 'Materials & Specifications'
    product.dimensions = data.get('dimensions', '')
    product.production_info = data.get('production_info', '')
    product.production_info_title = data.get('production_info_title', '').strip() or 'Production & Shipping'
    for i in range(1, 6):
        setattr(product, f'extra_title_{i}', data.get(f'extra_title_{i}', '').strip())
        setattr(product, f'extra_content_{i}', data.get(f'extra_content_{i}', '').strip())
        if files.get(f'extra_image_{i}'):
            setattr(product, f'extra_image_{i}', files[f'extra_image_{i}'])
        elif data.get(f'extra_image_{i}_clear') == '1':
            setattr(product, f'extra_image_{i}', None)
    # Delivery days / estimate are no longer on the product form; keep the saved
    # values unless an older form still sends them.
    if 'standard_delivery_days' in data:
        product.standard_delivery_days = checks.whole(data.get('standard_delivery_days'), 7, 0, 365)
        product.standard_delivery_title = data.get('standard_delivery_title', '').strip() or 'Standard Delivery'
        product.express_delivery_days = checks.whole(data.get('express_delivery_days'), 3, 0, 365)
        product.express_delivery_title = data.get('express_delivery_title', '').strip() or 'Express Delivery'
        product.show_production_time = 'show_production_time' in data
        product.production_time_title = data.get('production_time_title', '').strip() or 'Production Time'
        product.production_time_days = checks.whole(data.get('production_time_days'), 2, 0, 365)
        product.show_delivery_estimate = 'show_delivery_estimate' in data

    product.show_short_description = 'show_short_description' in data
    product.short_description = data.get('short_description', '').strip()

    info_blocks = data.get('info_blocks') == '1'
    if info_blocks:
        _save_info_blocks(product, data)
    product.stock = checks.whole(data.get('stock'), 0)
    product.track_inventory = 'track_inventory' in data
    # Per-order limit (e.g. 10): the most units one customer can buy at a time. 0 = no limit.
    if 'search_keywords' in data:
        product.search_keywords = ' '.join(data.get('search_keywords', '').split())[:300]
    if 'estimated_weight_g' in data:
        raw = data.get('estimated_weight_g', '').strip()
        product.estimated_weight_g = checks.whole(raw, None, 1, 1000000) if raw else None
    product.max_order_quantity = checks.whole(data.get('max_order_quantity', 10) or 0, 10, 0, 10000)
    if 'standard_delivery_days' in data:
        product.show_standard_delivery = 'show_standard_delivery' in data
        product.show_express_delivery = 'show_express_delivery' in data
    product.is_active = 'is_active' in data
    product.is_featured = 'is_featured' in data
    product.is_bestseller = 'is_bestseller' in data
    product.photo_upload_enabled = 'photo_upload_enabled' in data
    # Customization JSON — only preserve builder data for 'field' type
    if product.customization_type == 'field':
        try:
            setup = checks.tidy_setup(json.loads(data.get('customization_data') or '{}'))
        except (ValueError, RecursionError):
            setup = {}
        product.customization_data = setup if isinstance(setup, dict) else {}
        secs = product.customization_data.get('sections')
        model = secs.get('select_model') if isinstance(secs, dict) else None
        if isinstance(model, dict):
            from store.models import model_options
            model['options'] = model_options(model)          # empty rows would ask customers for a choice they cannot see
    else:
        product.customization_data = {}
    try:
        order = json.loads(data.get('section_order') or '[]')
    except (ValueError, RecursionError):
        order = []
    product.section_order = [checks.tidy_setup(k) for k in order[:30] if isinstance(k, str)] if isinstance(order, list) else []
    checks.fit(product)
    try:
        with transaction.atomic():
            product.save()
    except Exception:
        if not files.get('video'):
            raise
        logging.getLogger(__name__).exception('Product video upload failed')
        product.video = old_video          # keep everything else they typed
        product.save()
        messages.warning(request, 'The video could not be uploaded. Please try adding it again.')
    if info_blocks:
        _save_showcase(request, product)
    # Handle product images — accept both 'images' (multiple) and 'image_N' (individual)
    existing_main = data.get('existing_main_image')
    has_existing = product.images.exists()
    img_order = product.images.aggregate(mx=__import__('django.db.models', fromlist=['Max']).Max('display_order'))['mx'] or 0
    image_upload_failed = False
    # Multiple files upload (from product_form)
    multi_imgs = files.getlist('images')
    for i, img_file in enumerate(multi_imgs):
        is_main = (i == 0 and not has_existing)
        try:
            ProductImage.objects.create(product=product, image=img_file, is_main=is_main, display_order=img_order + i + 1)
        except Exception:
            image_upload_failed = True
    # Individual image_N fields (legacy / slots)
    if not multi_imgs:
        for i in range(10):
            img_file = files.get(f'image_{i}')
            if img_file:
                is_main = (str(i) == data.get('main_image_index', '0')) and not has_existing
                try:
                    ProductImage.objects.create(product=product, image=img_file, is_main=is_main, display_order=img_order + i + 1)
                except Exception:
                    image_upload_failed = True
    if image_upload_failed:
        messages.warning(request, f'"{product.name}" was saved, but one or more photos failed to upload — please try re-uploading them.')
    return product


@admin_required
@require_POST
def product_delete(request, pk):
    product = get_object_or_404(Product, pk=pk)
    name = product.name
    product.delete()
    messages.success(request, f'Product "{name}" deleted.')
    return redirect('manage:products')


@staff_required
@require_POST
def product_toggle_status(request, pk):
    product = get_object_or_404(Product, pk=pk)
    product.is_active = not product.is_active
    product.save(update_fields=['is_active', 'updated_at'])     # not the stock, which an order may be changing now
    return JsonResponse({'success': True, 'is_active': product.is_active})


@staff_required
@require_POST
def delete_product_image(request, pk):
    img = get_object_or_404(ProductImage, pk=pk)
    img.image.delete()
    img.delete()
    return JsonResponse({'success': True})


# ─── CATEGORIES ──────────────────────────────────────────────────────────────


@staff_required
@require_POST
def category_delete(request, pk):
    cat = get_object_or_404(Category, pk=pk)
    if request.method == 'POST':
        cat.delete()
        if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
            return JsonResponse({'success': True})
        messages.success(request, f'Category deleted.')
        return redirect('manage:categories')
    # GET — redirect (don't delete on GET)
    return redirect('manage:categories')


@staff_required
@require_POST
def delete_category_image(request, pk):
    img = get_object_or_404(CategoryImage, pk=pk)
    img.image.delete()
    img.delete()
    return JsonResponse({'success': True})


# ─── INVENTORY ───────────────────────────────────────────────────────────────






@staff_required
def export_inventory(request):
    response = HttpResponse(content_type='text/csv')
    response['Content-Disposition'] = 'attachment; filename="inventory.csv"'
    writer = safe_csv(response)
    from .catalog_views import stock_state
    writer.writerow(['Product', 'Category', 'Price', 'M.R.P.', 'Stock', 'Track stock', 'Low-stock alert at', 'Stock status', 'Status'])
    for p in Product.objects.select_related('category').order_by('name'):
        writer.writerow([p.name, p.category.name if p.category else '', p.base_price, p.compare_price or '',
                         p.stock if p.track_inventory else '', 'Yes' if p.track_inventory else 'No',
                         p.low_stock_threshold, stock_state(p)[1], 'Live' if p.is_active else 'Hidden'])
    return response


# ─── ORDERS ──────────────────────────────────────────────────────────────────
@staff_required
@require_POST
def sync_payments(request):
    """Look at recent orders that are NOT marked paid and ask Razorpay whether the
    customer really paid. Any that were are confirmed and appear in Orders."""
    from datetime import timedelta
    from django.utils import timezone
    from store.views import _confirm_if_paid
    cutoff = timezone.now() - timedelta(days=14)
    qs = (Order.objects.filter(payment_status__in=['pending', 'failed'], created_at__gte=cutoff)
          .exclude(razorpay_order_id='').order_by('-created_at')[:100])
    recovered, unknown = 0, 0
    for order in qs:
        result = _confirm_if_paid(order, request=None)
        if result:
            recovered += 1
        elif result is None:
            unknown += 1
    if recovered:
        messages.success(request, f'Recovered {recovered} paid order(s) — they are now in your Orders list.')
    else:
        messages.info(request, 'Checked Razorpay: no missing paid orders found.')
    if unknown:
        messages.warning(request, f'{unknown} order(s) could not be checked (Razorpay unreachable). Try again in a minute.')
    return redirect('manage:orders')


@staff_required
@require_POST
def resend_order_email(request, order_id):
    order = get_object_or_404(Order, order_id=order_id)
    from store.emails import send_order_confirmation_email
    sent, error_detail = send_order_confirmation_email(order, request=request)
    if sent:
        messages.success(request, f'Confirmation email resent to {order.email}.')
    else:
        messages.error(request, 'Could not send the email right now.')
        if error_detail:
            messages.error(request, f'Diagnostic code (copy this if it keeps happening): {error_detail}')
    return redirect('manage:order_detail', order_id=order.order_id)


@staff_required
def order_invoice(request, order_id):
    """The same invoice the customer gets, plus the customer's files to download."""
    from store import invoice
    order = get_object_or_404(Order, order_id=order_id)
    settings = StoreSettings.objects.first() or StoreSettings()
    return render(request, 'invoice/invoice.html', {
        'order': order, 'store_settings': settings, 'inv': invoice.build(order, settings), 'seller_copy': True,
        'files': [(i.product_name, img) for i in order.items.all() for img in i.images.all()]})


@staff_required
def printing_invoice(request, order_id):
    """4x6 inch shipping label: address, courier barcode and, under the cut line, the bill."""
    from store import invoice
    order = get_object_or_404(Order, order_id=order_id)
    settings = StoreSettings.objects.first() or StoreSettings()
    return render(request, 'invoice/label.html', {'order': order, 'store_settings': settings, 'inv': invoice.build(order, settings)})


@staff_required
def export_orders(request):
    response = HttpResponse(content_type='text/csv')
    response['Content-Disposition'] = 'attachment; filename="orders.csv"'
    writer = safe_csv(response)
    writer.writerow(['Order ID', 'Date', 'Customer', 'Phone', 'City', 'State', 'Items', 'Total', 'Status', 'Payment Status', 'Razorpay Payment ID'])
    for o in Order.objects.filter(payment_status='paid'):
        writer.writerow([o.order_id, o.created_at.strftime('%d/%m/%Y'), o.full_name, o.phone, o.city, o.state, o.items.count(), o.total, o.status, o.get_payment_status_display(), o.razorpay_payment_id])
    return response


@staff_required
def export_delivered(request):
    response = HttpResponse(content_type='text/csv')
    response['Content-Disposition'] = 'attachment; filename="delivered_orders.csv"'
    writer = safe_csv(response)
    writer.writerow(['Order ID', 'Date', 'Customer', 'Phone', 'Address', 'Payment', 'Items', 'Total', 'Tracking', 'Courier'])
    for o in Order.objects.filter(status='delivered'):
        writer.writerow([o.order_id, o.created_at.strftime('%d/%m/%Y'), o.full_name, o.phone, f"{o.address}, {o.city}, {o.state} - {o.pincode}", o.payment_method, o.items.count(), o.total, o.tracking_number, o.courier])
    return response


@staff_required
def export_cancelled(request):
    response = HttpResponse(content_type='text/csv')
    response['Content-Disposition'] = 'attachment; filename="cancelled_orders.csv"'
    writer = safe_csv(response)
    writer.writerow(['Order ID', 'Date', 'Customer', 'Phone', 'Address', 'Payment', 'Items', 'Total', 'Staff Note'])
    for o in Order.objects.filter(payment_status='paid', status='cancelled'):
        writer.writerow([o.order_id, o.created_at.strftime('%d/%m/%Y'), o.full_name, o.phone, f"{o.address}, {o.city}", o.payment_method, o.items.count(), o.total, o.staff_note])
    return response


# ─── COUPONS ─────────────────────────────────────────────────────────────────
# Coupons live in coupon_views.py


# ─── CUSTOMERS ───────────────────────────────────────────────────────────────
@staff_required
@require_POST
def customer_block(request, pk):
    user = get_object_or_404(User, pk=pk, is_staff=False)
    profile, _ = UserProfile.objects.get_or_create(user=user)
    profile.is_blocked = not profile.is_blocked       # store/guard.py signs a blocked customer out
    profile.save(update_fields=['is_blocked'])
    # AJAX callers get JSON; plain form/browser requests go back to the list
    if request.headers.get('X-Requested-With') == 'XMLHttpRequest' or 'application/json' in request.headers.get('Accept', ''):
        return JsonResponse({'success': True, 'blocked': profile.is_blocked})
    messages.success(request, f"{user.get_full_name() or user.email} is now {'blocked' if profile.is_blocked else 'active'}.")
    return redirect('manage:customers')


@admin_required
def export_customers(request):
    response = HttpResponse(content_type='text/csv')
    response['Content-Disposition'] = 'attachment; filename="customers.csv"'
    writer = safe_csv(response)
    writer.writerow(['Name', 'Email', 'Phone', 'City', 'Orders', 'Total Spent', 'Joined', 'Status'])
    for u in User.objects.filter(is_staff=False).select_related('profile'):
        profile = getattr(u, 'profile', None)
        writer.writerow([u.get_full_name(), u.email, profile.phone if profile else '', profile.city if profile else '', u.orders.filter(payment_status='paid').count(), u.orders.filter(payment_status='paid').exclude(status='cancelled').aggregate(s=Sum('total'))['s'] or 0, u.date_joined.strftime('%d %b %Y'), 'Blocked' if (profile and profile.is_blocked) else 'Active'])
    return response


# ─── REVIEWS ─────────────────────────────────────────────────────────────────
@staff_required
def reviews_list(request):
    product_filter = request.GET.get('product')
    status_filter = request.GET.get('status', 'all')
    qs = Review.objects.select_related('product', 'user').order_by('-created_at')
    if product_filter and product_filter.isdecimal() and len(product_filter) < 12:
        qs = qs.filter(product_id=product_filter)
    if status_filter != 'all':
        qs = qs.filter(status=status_filter)
    products = Product.objects.all()
    return render(request, 'manage/reviews.html', {'reviews': qs, 'products': products, 'product_filter': product_filter, 'status_filter': status_filter})


@staff_required
def review_add(request):
    """Staff add a review by hand — e.g. feedback a real customer sent on
    WhatsApp / Instagram / in person. Saved as approved so it shows straight away."""
    products = Product.objects.order_by('name')
    errors = []
    form = {}
    if request.method == 'POST':
        form = request.POST
        name = form.get('reviewer_name', '').strip()
        body = form.get('body', '').strip()
        title = form.get('title', '').strip()
        product_id = form.get('product', '').strip()
        try:
            rating = int(form.get('rating', 5))
        except (TypeError, ValueError):
            rating = 0
        if not name:
            errors.append('Customer name is required.')
        if not body:
            errors.append('Review text is required.')
        if rating < 1 or rating > 5:
            errors.append('Rating must be between 1 and 5.')
        product = None
        if product_id:
            product = Product.objects.filter(pk=checks.pk(product_id)).first()
            if not product:
                errors.append('Please choose a valid product.')
        photo = request.FILES.get('photo')
        if photo:
            from store.views import _validate_uploaded_image
            ok, msg = _validate_uploaded_image(photo)
            if not ok:
                errors.append(msg)
        if not errors:
            status = Review.STATUS_APPROVED if form.get('status', 'approved') == 'approved' else Review.STATUS_PENDING
            review = Review.objects.create(
                product=product,
                user=None,
                reviewer_name=name[:100],
                rating=rating,
                title=(title or body[:60])[:200],
                body=body[:5000],
                photo=photo,
                status=status,
                staff_reply=form.get('staff_reply', '').strip()[:2000],
                featured_on_home=bool(form.get('featured_on_home')) and status == Review.STATUS_APPROVED,
            )
            messages.success(request, f'Review by {review.reviewer_name} added.')
            return redirect('manage:reviews')
    return render(request, 'manage/review_form.html', {'products': products, 'errors': errors, 'form': form})


@staff_required
@require_POST
def review_approve(request, pk):
    review = get_object_or_404(Review, pk=pk)
    review.status = Review.STATUS_APPROVED
    reply = request.POST.get('reply', '').strip()[:2000]
    if reply:
        review.staff_reply = reply
    review.save()
    if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
        return JsonResponse({'success': True})
    messages.success(request, 'Review approved.')
    return redirect('manage:reviews')


@staff_required
@require_POST
def review_reject(request, pk):
    review = get_object_or_404(Review, pk=pk)
    review.status = Review.STATUS_REJECTED
    review.save()
    if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
        return JsonResponse({'success': True})
    messages.success(request, 'Review rejected.')
    return redirect('manage:reviews')


@staff_required
@require_POST
def review_delete(request, pk):
    review = get_object_or_404(Review, pk=pk)
    review.delete()
    if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
        return JsonResponse({'success': True})
    messages.success(request, 'Review deleted.')
    return redirect('manage:reviews')


@staff_required
@require_POST
def review_toggle_feature(request, pk):
    review = get_object_or_404(Review, pk=pk)
    if review.status != Review.STATUS_APPROVED:
        if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
            return JsonResponse({'success': False, 'message': 'Only approved reviews can be featured on the home page.'}, status=400)
        messages.error(request, 'Only approved reviews can be featured on the home page.')
        return redirect('manage:reviews')

    review.featured_on_home = not review.featured_on_home
    review.save(update_fields=['featured_on_home'])
    if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
        return JsonResponse({'success': True, 'featured_on_home': review.featured_on_home})
    messages.success(request, 'Updated.')
    return redirect('manage:reviews')


# ─── FAQS & POLICY PAGES ─── (live in content_views.py)
# ─── CONTACT INFO ─── (lives in page_views.py)


# ─── ENQUIRIES ─── (inbox pages live in enquiry_views.py)


# ─── BANNERS ─────────────────────────────────────────────────────────────────
@staff_required
def banners_list(request):
    # The old image banners were replaced by product Hero Slides (same spot on the
    # home page). Old banner rows are kept in the database but no longer shown.
    return redirect('manage:hero_slides')


def _banner_ok(request, banner):
    link = banner.cta_url
    if not ((link.startswith('/') and not link.startswith('//')) or link.startswith(('http://', 'https://'))):
        messages.error(request, 'Link must start with / (a page on this store) or http(s)://')
        return False
    for f in request.FILES.getlist('images'):
        ok, why = _validate_slide_image(f)
        if not ok:
            messages.error(request, why)
            return False
    return True


@staff_required
def banner_add(request):
    if request.method == 'POST':
        banner = Banner()
        banner.title = request.POST.get('title', '')
        banner.cta_text = request.POST.get('cta_text', 'Shop Now')
        # cta_url comes from either the product picker auto-fill OR manual entry
        banner.cta_url = request.POST.get('cta_url', '/products/') or '/products/'
        banner.display_order = checks.whole(request.POST.get('display_order'))
        banner.is_active = 'is_active' in request.POST
        if not _banner_ok(request, banner):
            return redirect(request.path)
        checks.fit(banner).save()
        for order, img in enumerate(request.FILES.getlist('images')):
            BannerImage.objects.create(banner=banner, image=img, display_order=order)
        messages.success(request, 'Banner added successfully.')
        return redirect('manage:banners')
    products = Product.objects.filter(is_active=True).order_by('name')
    return render(request, 'manage/banner_form.html', {'banner': None, 'products': products})


@staff_required
def banner_edit(request, pk):
    banner = get_object_or_404(Banner, pk=pk)
    if request.method == 'POST':
        banner.title = request.POST.get('title', banner.title)
        banner.cta_text = request.POST.get('cta_text', banner.cta_text)
        banner.cta_url = request.POST.get('cta_url', banner.cta_url) or '/products/'
        banner.display_order = checks.whole(request.POST.get('display_order'), banner.display_order)
        banner.is_active = 'is_active' in request.POST
        if not _banner_ok(request, banner):
            return redirect(request.path)
        checks.fit(banner).save()
        existing_max = banner.gallery_images.count()
        for i, img in enumerate(request.FILES.getlist('images')):
            BannerImage.objects.create(banner=banner, image=img, display_order=existing_max + i)
        messages.success(request, 'Banner updated successfully.')
        return redirect('manage:banners')
    products = Product.objects.filter(is_active=True).order_by('name')
    return render(request, 'manage/banner_form.html', {'banner': banner, 'products': products})


@staff_required
@require_POST
def banner_image_delete(request, pk):
    img = get_object_or_404(BannerImage, pk=pk)
    img.delete()
    if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
        return JsonResponse({'success': True})
    messages.success(request, 'Image removed.')
    return redirect('manage:banners')


@staff_required
@require_POST
def banner_delete(request, pk):
    get_object_or_404(Banner, pk=pk).delete()
    if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
        return JsonResponse({'success': True})
    messages.success(request, 'Banner deleted.')
    return redirect('manage:banners')


@staff_required
@require_POST
def banner_toggle(request, pk):
    banner = get_object_or_404(Banner, pk=pk)
    banner.is_active = not banner.is_active
    banner.save(update_fields=['is_active'])
    return JsonResponse({'success': True, 'is_active': banner.is_active})


# ─── HERO SLIDES (home page product slider) ───────────────────────────────
def _save_hero_slide(request, sl):
    """Fill a HeroSlide from the posted form. Returns an error message or ''."""
    pid = request.POST.get('product', '').strip()
    sl.product = Product.objects.filter(pk=checks.pk(pid)).first()
    sl.title = request.POST.get('title', '').strip()[:80]
    sl.subtitle = request.POST.get('subtitle', '').strip()[:120]
    sl.badge_text = request.POST.get('badge_text', '').strip()[:30]
    sl.price_label = request.POST.get('price_label', '').strip()[:20]
    sl.cta_text = request.POST.get('cta_text', '').strip()[:40]
    sl.show_price = 'show_price' in request.POST
    sl.show_rating = 'show_rating' in request.POST
    link = request.POST.get('link', '').strip()[:300]
    if link and not ((link.startswith('/') and not link.startswith('//')) or link.startswith(('http://', 'https://'))):
        return 'Link must start with / (a page on this store) or http(s)://'
    sl.link = link
    for field, default in (('bg_color', '#5A1D5C'), ('art_bg_color', '#FBEFE2')):
        val = request.POST.get(field, '').strip()
        setattr(sl, field, val if _HEX_COLOR.match(val) else default)
    tc = request.POST.get('text_color', HeroSlide.TEXT_LIGHT)
    sl.text_color = tc if tc in dict(HeroSlide.TEXT_CHOICES) else HeroSlide.TEXT_LIGHT
    sl.display_order = checks.whole(request.POST.get('display_order'))
    sl.is_active = 'is_active' in request.POST
    if request.FILES.get('image'):
        ok, err = _validate_slide_image(request.FILES['image'])
        if not ok:
            return err
        sl.image = request.FILES['image']
    elif request.POST.get('remove_image') and sl.image:
        sl.image = None
    if not sl.product and not sl.title:
        return 'Choose a product, or enter a title.'
    if not sl.product and not sl.image:
        return 'Without a product, please upload an image for the slide.'
    sl.save()
    return ''


def _validate_slide_image(f):
    import os as _os
    if f.size > 8 * 1024 * 1024:
        return False, 'Image is too large (max 8 MB).'
    if _os.path.splitext(f.name)[1].lower() not in {'.jpg', '.jpeg', '.png', '.webp'}:
        return False, 'Please upload a JPG, PNG or WEBP image.'
    from store.guard import is_real_image
    if not is_real_image(f):
        return False, 'That file could not be read as a picture. Please choose another one.'
    return True, ''


def _hero_form_context(sl, is_new):
    products = Product.objects.filter(is_active=True).order_by('name').prefetch_related('images')
    return {'slide': sl, 'is_new': is_new, 'products': products, 'text_choices': HeroSlide.TEXT_CHOICES}


def _move_in_order(model, pk, direction):
    """Move one row up or down a display_order list. Renumbers the list
    0, 1, 2 … first so equal or gappy numbers still move predictably."""
    rows = list(model.objects.order_by('display_order', 'id'))
    idx = next((i for i, r in enumerate(rows) if r.pk == pk), None)
    if idx is None:
        return False
    j = idx - 1 if direction == 'up' else idx + 1
    if direction not in ('up', 'down') or not 0 <= j < len(rows):
        return False
    rows[idx], rows[j] = rows[j], rows[idx]
    for n, r in enumerate(rows):
        if r.display_order != n:
            r.display_order = n
            r.save(update_fields=['display_order'])
    return True


@staff_required
@require_POST
def hero_slide_move(request, pk, direction):
    get_object_or_404(HeroSlide, pk=pk)
    _move_in_order(HeroSlide, pk, direction)
    return redirect(f"{reverse('manage:hero_slides')}#slide-{pk}")


@staff_required
@require_POST
def deal_section_move(request, pk, direction):
    get_object_or_404(DealSection, pk=pk)
    _move_in_order(DealSection, pk, direction)
    return redirect(f"{reverse('manage:deal_sections')}#deal-{pk}")


@staff_required
def hero_slides(request):
    slides = list(HeroSlide.objects.select_related('product').prefetch_related('product__images'))
    live = sum(1 for sl in slides if sl.is_active)
    stats = [('Total slides', len(slides)), ('Live', live), ('Hidden', len(slides) - live),
             ('Linked to products', sum(1 for sl in slides if sl.product_id))]
    return render(request, 'manage/hero_slides.html', {'slides': slides, 'stats': stats})


@staff_required
def hero_slide_add(request):
    sl = HeroSlide()
    if request.method == 'POST':
        err = _save_hero_slide(request, sl)
        if not err:
            messages.success(request, f'Slide "{sl.display_title}" added.')
            return redirect('manage:hero_slides')
        messages.error(request, err)
    return render(request, 'manage/hero_slide_form.html', _hero_form_context(sl, True))


@staff_required
def hero_slide_edit(request, pk):
    sl = get_object_or_404(HeroSlide, pk=pk)
    if request.method == 'POST':
        err = _save_hero_slide(request, sl)
        if not err:
            messages.success(request, f'Slide "{sl.display_title}" saved.')
            return redirect('manage:hero_slides')
        messages.error(request, err)
    return render(request, 'manage/hero_slide_form.html', _hero_form_context(sl, False))


@staff_required
@require_POST
def hero_slide_delete(request, pk):
    get_object_or_404(HeroSlide, pk=pk).delete()
    messages.success(request, 'Slide deleted.')
    return redirect('manage:hero_slides')


@staff_required
@require_POST
def hero_slide_toggle(request, pk):
    sl = get_object_or_404(HeroSlide, pk=pk)
    sl.is_active = not sl.is_active
    sl.save(update_fields=['is_active'])
    return JsonResponse({'success': True, 'is_active': sl.is_active})


# ─── HOME PRODUCTS (Suggested For You / More Products For You) ────────────
def _seed_todays_deals():
    """Today's Deals with nothing picked fills itself (biggest discount first).
    Put those same products in as cards so staff can see and edit what shoppers see."""
    if HomeProductPick.objects.filter(list_name=HomeProductPick.LIST_DEALS).exists():
        return
    from store.views import _deal_products   # same list and order the store shows
    prods = list(_deal_products(12))
    HomeProductPick.objects.bulk_create([HomeProductPick(list_name=HomeProductPick.LIST_DEALS, product=p, display_order=i)
                                         for i, p in enumerate(prods[:12])], ignore_conflicts=True)


@staff_required
def todays_deals(request):
    return home_products(request, only=HomeProductPick.LIST_DEALS)


@staff_required
def home_products(request, only=None):
    lists = dict(HomeProductPick.LIST_CHOICES)
    if request.method == 'POST':
        action = request.POST.get('action')
        list_name = request.POST.get('list_name')
        xhr = request.headers.get('x-requested-with') == 'XMLHttpRequest'
        if list_name not in lists:
            if xhr:
                return JsonResponse({'success': False, 'error': 'Unknown list.'}, status=400)
            messages.error(request, 'Unknown list.')
            return redirect('manage:home_products')
        if action == 'add':
            ids = [checks.pk(i) for i in request.POST.getlist('product') if checks.pk(i)]
            last = HomeProductPick.objects.filter(list_name=list_name).order_by('-display_order').first()
            order = (last.display_order + 1) if last else 0
            added = 0
            for pid in ids:
                prod = Product.objects.filter(pk=pid).first()
                if prod and list_name == HomeProductPick.LIST_DEALS and not prod.is_deal:
                    if xhr:
                        return JsonResponse({'success': False, 'error': f'"{prod.name}" is not priced below its M.R.P., so it cannot go in Today\'s Deals. Set an M.R.P. on the product first.'}, status=400)
                    continue
                if prod and not HomeProductPick.objects.filter(list_name=list_name, product=prod).exists():
                    HomeProductPick.objects.create(list_name=list_name, product=prod, display_order=order)
                    order += 1; added += 1
            if xhr:
                if not ids:
                    return JsonResponse({'success': False, 'error': 'No product chosen.'}, status=400)
                pick = HomeProductPick.objects.filter(list_name=list_name, product_id=ids[0]).first()
                if not pick:
                    return JsonResponse({'success': False, 'error': 'That product could not be added.'}, status=400)
                return JsonResponse({'success': True, 'pick': pick.pk, 'order': pick.display_order, 'added': added})
            messages.success(request, f'Added {added} product{"s" if added != 1 else ""} to {lists[list_name]}.' if added else 'Those products are already in the list.')
        elif action == 'remove':
            HomeProductPick.objects.filter(pk=checks.pk(request.POST.get('pick')), list_name=list_name).delete()
            if xhr:
                return JsonResponse({'success': True})
            messages.success(request, 'Removed.')
        elif action in ('hide', 'show'):
            HomeProductPick.objects.filter(pk=checks.pk(request.POST.get('pick')), list_name=list_name).update(hidden=(action == 'hide'))
            if xhr:
                return JsonResponse({'success': True})
            messages.success(request, 'Hidden from the row.' if action == 'hide' else 'Shown in the row again.')
        elif action == 'row_settings' and list_name == HomeProductPick.LIST_DEALS:
            ss = StoreSettings.objects.first() or StoreSettings()
            link = request.POST.get('deals_link', '').strip()[:300]
            if link and not ((link.startswith('/') and not link.startswith('//')) or link.startswith(('http://', 'https://'))):
                messages.error(request, 'The "See all deals" link must start with / or http(s)://')
                return redirect(f"{request.path}#list-{list_name}")
            ss.show_deals_section = 'show_deals_section' in request.POST
            ss.deals_title = request.POST.get('deals_title', '').strip()[:80] or "Today's Deals"
            ss.deals_subtitle = request.POST.get('deals_subtitle', '').strip()[:120]
            ss.deals_link = link
            ss.save()
            messages.success(request, "Today's Deals row settings saved.")
        elif action == 'reorder':
            for pick in HomeProductPick.objects.filter(list_name=list_name):
                val = request.POST.get(f'order_{pick.pk}', '')
                if val.isdecimal():
                    pick.display_order = checks.whole(val); pick.save(update_fields=['display_order'])
            if xhr:
                return JsonResponse({'success': True})
            messages.success(request, 'Order saved.')
        return redirect(f"{request.path}#list-{list_name}")
    HomeProductPick.sync_more()   # every product sits in "More Products For You"
    _seed_todays_deals()
    picks = HomeProductPick.objects.select_related('product').prefetch_related('product__images')
    all_products = list(Product.objects.filter(is_active=True).prefetch_related('images').select_related('category').order_by('name'))
    deal_pool = [p for p in all_products if p.is_deal]
    groups = []
    for key, label in HomeProductPick.LIST_CHOICES:
        rows = [p for p in picks if p.list_name == key and (key != HomeProductPick.LIST_MORE or p.product.is_active)]
        chosen = {p.product_id for p in rows}
        groups.append({'key': key, 'label': label, 'picks': rows, 'chosen': chosen,
                       'shown': [p for p in rows if not p.hidden], 'hidden_picks': [p for p in rows if p.hidden],
                       'auto': key == HomeProductPick.LIST_MORE,
                       'board': [p for p in rows if not p.hidden] if key == HomeProductPick.LIST_MORE else rows,
                       'deals': key == HomeProductPick.LIST_DEALS,
                       'pool': deal_pool if key == HomeProductPick.LIST_DEALS else all_products,
                       'available': [p for p in all_products if p.pk not in chosen]})
    if only:
        groups = [g for g in groups if g['key'] == only]
        g = groups[0]
        stats = [('Deals showing', sum(1 for p in g['picks'] if p.product.is_active and p.product.is_deal)),
                 ('Not a deal now', sum(1 for p in g['picks'] if not p.product.is_deal)),
                 ('More products on offer', len([p for p in g['pool'] if p.pk not in g['chosen']]))]
    else:
        groups = [g for g in groups if g['key'] != HomeProductPick.LIST_DEALS]
        stats = [(g['label'], len(g['shown'])) for g in groups] + [('Active products', len(all_products))]
    return render(request, 'manage/home_products.html', {'groups': groups, 'stats': stats, 'all_products': all_products, 'only': only,
                                                         'settings': StoreSettings.objects.first() or StoreSettings()})


# ─── DEAL SECTIONS ("Top Deals of the sale", "Extra 15% Off" …) ────────────
def _parse_local_datetime(val):
    from datetime import datetime
    val = (val or '').strip()
    if not val:
        return None
    for fmt in ('%Y-%m-%dT%H:%M', '%Y-%m-%dT%H:%M:%S'):
        try:
            when = datetime.strptime(val, fmt)
        except ValueError:
            continue
        if 2000 <= when.year <= 2100:
            return timezone.make_aware(when)
    raise ValueError('bad date')


def _save_deal_section(request, sec):
    sec.title = request.POST.get('title', '').strip()[:80]
    sec.subtitle = request.POST.get('subtitle', '').strip()[:120]
    sec.badge_text = request.POST.get('badge_text', '').strip()[:30]
    for field, default in (('bg_color', '#1A3FD6'), ('label_bg_color', '#FFE11B')):
        val = request.POST.get(field, '').strip()
        setattr(sec, field, val if _HEX_COLOR.match(val) else default)
    link = request.POST.get('see_all_link', '').strip()[:300]
    if link and not ((link.startswith('/') and not link.startswith('//')) or link.startswith(('http://', 'https://'))):
        return 'The "View all" link must start with / or http(s)://'
    sec.see_all_link = link
    try:
        sec.ends_at = _parse_local_datetime(request.POST.get('ends_at'))
    except ValueError:
        return 'Countdown end time is not a valid date and time.'
    raw_off = (request.POST.get('extra_off_percent', '') or '0').strip().rstrip('%').strip() or '0'
    if not raw_off.isdecimal() or not 0 <= int(raw_off) <= 90:
        return 'Extra % off must be a whole number from 0 to 90.'
    sec.extra_off_percent = int(raw_off)
    if sec.pk is None:   # new blocks go to the end; the list page arrows move them
        last = DealSection.objects.order_by('-display_order').first()
        sec.display_order = (last.display_order + 1) if last else 0
    sec.is_active = 'is_active' in request.POST
    if request.FILES.get('badge_image'):
        ok, err = _validate_slide_image(request.FILES['badge_image'])
        if not ok:
            return err
        sec.badge_image = request.FILES['badge_image']
    elif request.POST.get('remove_badge_image') and sec.badge_image:
        sec.badge_image = None
    if not sec.title:
        return 'Title is required.'

    # Items: rows item_<n>_product / _label / _caption / _order / _image / _id / _remove
    rows = []
    for key in request.POST:
        if key.startswith('item_') and key.endswith('_product'):
            rows.append(key[len('item_'):-len('_product')])
    own_off = {}
    for pos, n in enumerate(rows, start=1):
        img = request.FILES.get(f'item_{n}_image')
        if img:
            ok, err = _validate_slide_image(img)
            if not ok:
                return err
        if request.POST.get(f'item_{n}_remove'):
            continue
        raw = (request.POST.get(f'item_{n}_off', '') or '').strip().rstrip('%').strip()
        if raw == '':
            own_off[n] = None          # follow the block's extra % off
        elif raw.isdecimal() and 0 <= int(raw) <= 90:
            own_off[n] = int(raw)
        else:
            return f'Tile {pos}: extra % off must be a whole number from 0 to 90 (or blank to use the block\'s).'
    with transaction.atomic():      # all of the block, or none of it
        _save_deal_rows(request, sec, rows, own_off)
    clear_deal_cache()
    return ''


def _save_deal_rows(request, sec, rows, own_off):
    sec.save()
    kept = 0
    for n in rows:
        g = lambda f: request.POST.get(f'item_{n}_{f}', '').strip()
        item_id = g('id')
        item = DealItem.objects.filter(pk=checks.pk(item_id), section=sec).first() if sec.pk else None
        if g('remove'):
            if item:
                item.delete()
            continue
        pid = g('product')
        prod = Product.objects.filter(pk=checks.pk(pid)).first()
        if not prod:
            if item:
                item.delete()
            continue
        item = item or DealItem(section=sec)
        item.product = prod
        item.label = g('label')[:40]
        item.caption = g('caption')[:60]
        if f'item_{n}_off' in request.POST:   # older forms without the column keep the value
            item.extra_off_percent = own_off.get(n)
        item.display_order = kept   # rows are saved in the order they appear on the form
        if request.FILES.get(f'item_{n}_image'):
            item.image = request.FILES[f'item_{n}_image']
        elif g('remove_image') and item.image:
            item.image = None
        item.save()
        kept += 1


def _deal_form_context(sec, is_new):
    products = Product.objects.filter(is_active=True).order_by('name').prefetch_related('images')
    items = list(sec.items.select_related('product').prefetch_related('product__images')) if sec.pk else []
    return {'sec': sec, 'is_new': is_new, 'products': products, 'items': items}


@staff_required
def deal_sections(request):
    secs = list(DealSection.objects.prefetch_related('items__product__images'))
    now = timezone.now()
    live = [x for x in secs if x.is_active and (not x.ends_at or x.ends_at > now)]
    stats = [('Sections', len(secs)), ('Live', len(live)),
             ('With countdown', sum(1 for x in live if x.ends_at)),
             ('Product tiles', sum(len(x.items.all()) for x in secs))]
    return render(request, 'manage/deal_sections.html', {'sections': secs, 'now': now, 'stats': stats})


@staff_required
def deal_section_add(request):
    sec = DealSection()
    if request.method == 'POST':
        err = _save_deal_section(request, sec)
        if not err:
            messages.success(request, f'Deal section "{sec.title}" added.')
            return redirect('manage:deal_sections')
        messages.error(request, err)
    return render(request, 'manage/deal_section_form.html', _deal_form_context(sec, True))


@staff_required
def deal_section_edit(request, pk):
    sec = get_object_or_404(DealSection, pk=pk)
    if request.method == 'POST':
        err = _save_deal_section(request, sec)
        if not err:
            messages.success(request, f'Deal section "{sec.title}" saved.')
            return redirect('manage:deal_sections')
        messages.error(request, err)
    return render(request, 'manage/deal_section_form.html', _deal_form_context(sec, False))


@staff_required
@require_POST
def deal_section_delete(request, pk):
    get_object_or_404(DealSection, pk=pk).delete()
    messages.success(request, 'Deal section deleted.')
    clear_deal_cache()
    return redirect('manage:deal_sections')


@staff_required
@require_POST
def deal_section_toggle(request, pk):
    sec = get_object_or_404(DealSection, pk=pk)
    sec.is_active = not sec.is_active
    sec.save(update_fields=['is_active'])
    clear_deal_cache()
    return JsonResponse({'success': True, 'is_active': sec.is_active})


# ─── HOME PAGE TILES (Shop by Price / promo cards) ─────────────────────────
import re as _re
_HEX_COLOR = _re.compile(r'^#[0-9A-Fa-f]{3,8}$')


def _tile_section_choices(tile):
    """Promo cards are no longer on the home page: only offer them for an old promo tile."""
    return [c for c in HomeTile.SECTION_CHOICES if c[0] == HomeTile.SECTION_PRICE or tile.section == c[0]]


def _save_home_tile(request, tile):
    """Fill a HomeTile from the posted form. Returns an error message or ''."""
    section = request.POST.get('section', HomeTile.SECTION_PRICE)
    tile.section = section if section in dict(HomeTile.SECTION_CHOICES) else HomeTile.SECTION_PRICE
    tile.title = request.POST.get('title', '').strip()[:80]
    tile.subtitle = request.POST.get('subtitle', '').strip()[:120]
    raw_price = request.POST.get('max_price', '').strip()
    if raw_price:
        tile.max_price = checks.money(raw_price)
        if tile.max_price is None:
            return 'Max price must be a number, 0 or more.'
    else:
        tile.max_price = None
    link = request.POST.get('link', '').strip()[:300]
    if link and not (link.startswith('/') and not link.startswith('//')) and not link.startswith(('http://', 'https://')):
        return 'Link must start with / (a page on this store) or http(s)://'
    tile.link = link
    color = request.POST.get('bg_color', '').strip()
    tile.bg_color = color if _HEX_COLOR.match(color) else '#FFF3E8'
    tcolor = request.POST.get('text_color', '').strip()
    tile.text_color = tcolor if _HEX_COLOR.match(tcolor) else '#FFE11B'
    tile.display_order = checks.whole(request.POST.get('display_order'))
    tile.is_active = 'is_active' in request.POST
    if request.FILES.get('image'):
        ok, err = _validate_slide_image(request.FILES['image'])
        if not ok:
            return err
        tile.image = request.FILES['image']
    elif request.POST.get('remove_image') and tile.image:
        tile.image = None
    if not tile.title:
        return 'Title is required.'
    if tile.section == HomeTile.SECTION_PRICE and tile.max_price is None and not tile.link:
        return 'A price tile needs a max price (or a custom link).'
    tile.save()
    return ''


@staff_required
def home_tiles(request):
    tiles = list(HomeTile.objects.all())
    price = [t for t in tiles if t.section == HomeTile.SECTION_PRICE]
    stats = [('Price tiles', len(price)), ('Live', sum(1 for t in price if t.is_active)),
             ('Hidden', sum(1 for t in price if not t.is_active))]
    return render(request, 'manage/home_tiles.html', {'price_tiles': price, 'stats': stats})


@staff_required
def home_tile_add(request):
    tile = HomeTile(section=HomeTile.SECTION_PRICE)
    if request.method == 'POST':
        err = _save_home_tile(request, tile)
        if not err:
            messages.success(request, f'Tile "{tile.title}" added.')
            return redirect('manage:home_tiles')
        messages.error(request, err)
    return render(request, 'manage/home_tile_form.html', {'tile': tile, 'is_new': True,
                                                          'section_choices': _tile_section_choices(tile)})


@staff_required
def home_tile_edit(request, pk):
    tile = get_object_or_404(HomeTile, pk=pk)
    if request.method == 'POST':
        err = _save_home_tile(request, tile)
        if not err:
            messages.success(request, f'Tile "{tile.title}" saved.')
            return redirect('manage:home_tiles')
        messages.error(request, err)
    return render(request, 'manage/home_tile_form.html', {'tile': tile, 'is_new': False,
                                                          'section_choices': _tile_section_choices(tile)})


@staff_required
@require_POST
def home_tile_delete(request, pk):
    get_object_or_404(HomeTile, pk=pk).delete()
    messages.success(request, 'Tile deleted.')
    return redirect('manage:home_tiles')


@staff_required
@require_POST
def home_tile_toggle(request, pk):
    tile = get_object_or_404(HomeTile, pk=pk)
    tile.is_active = not tile.is_active
    tile.save(update_fields=['is_active'])
    return JsonResponse({'success': True, 'is_active': tile.is_active})


# ─── ABOUT PAGE ─── (lives in page_views.py)


# ─── MANAGE LOGIN ────────────────────────────────────────────────────────────
# The old "Staff Logins" page is now Team (people, access, attendance, activity).
@staff_required
def manage_logins(request):
    return redirect('manage:team')


@staff_required
@require_POST
def staff_delete(request, pk):
    """Old JSON delete endpoint, kept for compatibility: owners only, and never
    the last owner or yourself."""
    from .middleware import current_staff
    me = current_staff(request)
    if not me or not me.is_owner:
        return JsonResponse({'success': False, 'error': 'Only the owner can remove team members.'}, status=403)
    staff = get_object_or_404(StaffUser, pk=pk)
    if staff.pk == me.pk:
        return JsonResponse({'success': False, 'error': "You can't delete your own account."})
    if staff.is_owner and not StaffUser.objects.filter(role__in=['owner', 'admin'], is_active=True).exclude(pk=staff.pk).exists():
        return JsonResponse({'success': False, 'error': 'Cannot delete the last owner'})
    staff.delete()
    return JsonResponse({'success': True})


# ─── SETTINGS ────────────────────────────────────────────────────────────────
BAR_COLOURS = [     # announcement strip: (strip, text, name), each easy to read
    ('#1C1C1E', '#FFFFFF', 'Charcoal'), ('#B3261E', '#FFFFFF', 'Festive red'), ('#14532D', '#FFFFFF', 'Forest green'), ('#1E3A8A', '#FFFFFF', 'Royal blue'),
    ('#C2410C', '#FFFFFF', 'Orange'), ('#6B21A8', '#FFFFFF', 'Purple'), ('#FFD84D', '#1C1C1E', 'Sale yellow'), ('#FFF1E6', '#7C2D12', 'Soft peach')]


@admin_required
def store_settings_view(request):
    settings = StoreSettings.objects.first()
    if not settings:
        settings = StoreSettings()
        settings.save()
    if request.method == 'POST':
        settings.store_name = request.POST.get('store_name', '').strip()[:200] or settings.store_name

        def _checked(name, field, label):
            """The typed value, or the saved one (with a message) when it is not valid."""
            old = getattr(settings, name)
            try:
                value = field.clean(request.POST.get(name, '' if old is None else str(old)).strip())
                return old if value is None else value
            except ValidationError:
                messages.warning(request, f'{label} was not saved because it is not valid.')
                return old
        def _autocrop_transparent(django_file):
            """Trim transparent margins from uploaded logos so they render at
            full size in the navbar/footer instead of shrinking inside their
            own empty padding. Always leaves the original upload rewound so
            it can still be sent to storage (Cloudinary) untouched."""
            def _original():
                try:
                    django_file.seek(0)
                except Exception:
                    pass
                return django_file
            try:
                from PIL import Image
                from io import BytesIO
                from django.core.files.base import ContentFile
                django_file.seek(0)
                img = Image.open(django_file).convert('RGBA')
                alpha = img.getchannel('A').point(lambda a: 255 if a > 60 else 0)
                bbox = alpha.getbbox()
                if not bbox:
                    return _original()
                l, t, r, b = bbox
                pad = max(4, int(0.02 * max(img.size)))
                l = max(0, l - pad); t = max(0, t - pad)
                r = min(img.width, r + pad); b = min(img.height, b + pad)
                if (r - l) >= img.width - 8 and (b - t) >= img.height - 8:
                    return _original()  # nothing meaningful to trim
                out = BytesIO()
                img.crop((l, t, r, b)).save(out, 'PNG')
                base = django_file.name.rsplit('.', 1)[0] or 'logo'
                return ContentFile(out.getvalue(), name=base + '.png')
            except Exception:
                return _original()

        from store.views import _validate_uploaded_image
        for field, label in (('logo', 'The logo'), ('footer_logo', 'The footer logo')):
            if request.FILES.get(field):
                ok, why = _validate_uploaded_image(request.FILES[field])
                if ok:
                    setattr(settings, field, _autocrop_transparent(request.FILES[field]))
                else:
                    messages.warning(request, f'{label} was not changed. {why}')
        if 'logo_remove' in request.POST and not request.FILES.get('logo'):
            settings.logo = None
        if 'footer_logo_remove' in request.POST and not request.FILES.get('footer_logo'):
            settings.footer_logo = None
        settings.announcement_bar_enabled = 'announcement_bar_enabled' in request.POST
        settings.announcement_bar_text = request.POST.get('announcement_bar_text', settings.announcement_bar_text).strip()
        for name, label in (('announcement_bg_color', 'The strip colour'), ('announcement_text_color', 'The strip text colour')):
            setattr(settings, name, _checked(name, forms.RegexField(r'^#[0-9A-Fa-f]{6}$'), label).upper())
        settings.instagram_url = _checked('instagram_url', forms.CharField(required=False, max_length=200, validators=[URLValidator(['http', 'https'])]), 'The Instagram link')
        settings.gift_wrap_enabled = 'gift_wrap_enabled' in request.POST
        settings.gift_wrap_price = _checked('gift_wrap_price', forms.DecimalField(required=False, min_value=0, max_digits=7, decimal_places=2), 'The gift wrap price')
        default_sort = request.POST.get('default_sort', settings.default_sort)
        if default_sort in dict(StoreSettings.DEFAULT_SORT_CHOICES):
            settings.default_sort = default_sort
        settings.new_order_alerts = 'new_order_alerts' in request.POST
        settings.review_notifications = 'review_notifications' in request.POST
        settings.low_stock_alerts = 'low_stock_alerts' in request.POST
        settings.invoice_enabled = 'invoice_enabled' in request.POST
        settings.company_legal_name = request.POST.get('company_legal_name', settings.company_legal_name).strip()
        settings.company_address = request.POST.get('company_address', settings.company_address).strip()
        settings.company_phone = request.POST.get('company_phone', settings.company_phone).strip()
        settings.company_email = _checked('company_email', forms.EmailField(required=False, max_length=254), 'The invoice email')
        settings.gst_number = request.POST.get('gst_number', settings.gst_number).strip().upper()[:15]
        settings.show_gst_on_invoice = 'show_gst_on_invoice' in request.POST
        settings.gst_rate = _checked('gst_rate', forms.DecimalField(required=False, min_value=0, max_value=40, max_digits=5, decimal_places=2), 'The GST rate')
        settings.hsn_code = _checked('hsn_code', forms.RegexField(r'^\d{4,8}$', required=False), 'The HSN code')
        settings.invoice_footer_note = request.POST.get('invoice_footer_note', settings.invoice_footer_note).strip()
        # Home page / app-style sections
        settings.show_deals_section = 'show_deals_section' in request.POST
        settings.deals_title = (request.POST.get('deals_title', settings.deals_title) or '').strip()[:80] or "Today's Deals"
        settings.show_price_tiles = 'show_price_tiles' in request.POST
        settings.price_tiles_title = (request.POST.get('price_tiles_title', settings.price_tiles_title) or '').strip()[:80] or 'Shop by Price'
        if 'price_tiles_link' in request.POST:
            pl = request.POST.get('price_tiles_link', '').strip()[:300]
            if pl and not ((pl.startswith('/') and not pl.startswith('//')) or pl.startswith(('http://', 'https://'))):
                pl = ''
                messages.warning(request, 'Price tiles link must start with / or http(s):// — it was cleared.')
            settings.price_tiles_link = pl
        settings.show_recently_viewed = 'show_recently_viewed' in request.POST
        settings.show_bottom_nav = 'show_bottom_nav' in request.POST
        settings.show_deliver_to = 'show_deliver_to' in request.POST
        settings.show_suggested = 'show_suggested' in request.POST
        settings.suggested_title = (request.POST.get('suggested_title', '') or '').strip()[:80] or 'Suggested For You'
        settings.show_more_products = 'show_more_products' in request.POST
        settings.more_products_title = (request.POST.get('more_products_title', '') or '').strip()[:80] or 'More Products For You'
        try:
            checks.fit(settings).save()
        except Exception:
            import logging
            logging.getLogger(__name__).exception('Settings save failed')
            messages.error(request, 'The settings could not be saved. Please try again. If you chose a new logo, try without it first.')
            return redirect('manage:settings')
        messages.success(request, 'Settings saved.')
        return redirect('manage:settings')
    razorpay_configured = bool(getattr(django_settings, 'RAZORPAY_KEY_ID', '') and getattr(django_settings, 'RAZORPAY_KEY_SECRET', ''))
    return render(request, 'manage/settings.html', {
        'settings': settings, 'razorpay_configured': razorpay_configured, 'sorts': StoreSettings.DEFAULT_SORT_CHOICES, 'bar_colours': BAR_COLOURS})
