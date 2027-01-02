from django.shortcuts import render, redirect, get_object_or_404
from django.conf import settings
from django.urls import reverse
from django.contrib.auth import login, logout, authenticate
from django.contrib.auth.decorators import login_required
from django.contrib.auth.password_validation import validate_password
from django.contrib.auth.models import User
from django.contrib import messages
from django.http import JsonResponse
from django.core.exceptions import ValidationError
from django.views.decorators.http import require_POST
from django.views.decorators.csrf import csrf_exempt
from django.db.models import Avg, Count, Q, F, ExpressionWrapper, DecimalField
from decimal import Decimal, InvalidOperation
from urllib.parse import quote_plus
from django.core.cache import cache   # used for simple rate limiting
from django.utils import timezone
from datetime import timedelta
import json
import os
import logging

logger = logging.getLogger(__name__)

# ─── Simple rate-limiter using Django's cache backend ────────────────────────
# Usage: rate_limit(request, key, max_calls, period_seconds) → True if allowed
def _rate_limit(request, key_suffix, max_calls, period):
    """Return True if the request is within the rate limit, False if exceeded."""
    uid  = request.user.pk if request.user.is_authenticated else client_ip(request)
    key  = f'rl:{key_suffix}:{uid}'
    count = cache.get(key, 0)
    if count >= max_calls:
        return False
    cache.set(key, count + 1, timeout=period)
    return True

MAX_UPLOAD_SIZE = 8 * 1024 * 1024  # 8 MB
MAX_PHOTOS = 20                    # per product added to the cart
ALLOWED_IMAGE_EXTENSIONS = {'.jpg', '.jpeg', '.png', '.webp', '.gif', '.heic', '.heif'}
ALLOWED_IMAGE_CONTENT_TYPES = {'image/jpeg', 'image/png', 'image/webp', 'image/gif', 'image/heic', 'image/heif'}


def _validate_uploaded_image(f):
    """Returns (is_valid, error_message). Guards customization photo uploads
    against oversized files and non-image content disguised with an image
    extension."""
    if f.size > MAX_UPLOAD_SIZE:
        return False, f'"{f.name}" is too large (max 8 MB).'
    ext = os.path.splitext(f.name)[1].lower()
    if ext not in ALLOWED_IMAGE_EXTENSIONS:
        return False, f'"{f.name}" isn\'t a supported image type.'
    content_type = getattr(f, 'content_type', '') or ''
    if content_type and content_type.lower() not in ALLOWED_IMAGE_CONTENT_TYPES:
        return False, f'"{f.name}" isn\'t a supported image type.'
    if not is_real_image(f):
        return False, f'"{f.name}" could not be read as a picture. Please choose another photo.'
    return True, ''

from . import order_history
from .guard import SignInLimit, add_try, client_ip, is_real_image, tries
from .models import model_options, letter_lines, letters_count, letters_only_ok, letters_price
from .models import (
    Product, Category, Review, Cart, CartItem, Order, OrderItem,
    OrderItemImage, HelpFAQ, Enquiry, Banner, AboutPageContent,
    StoreSettings, UserProfile, Coupon, PackagingType, ProductImage, Favorite,
    SavedAddress, INDIAN_STATES, HomeTile, HeroSlide,
    HomeProductPick, DealSection, DealItem, ReviewHelpful,
)
from .adapters import prove_email
from .deals import refresh_item_deal, refresh_cart_deals
from .forms import CustomerRegistrationForm, ReviewForm, EnquiryForm, CustomEnquiryForm, CheckoutForm, normalize_phone


def get_or_create_cart(request):
    if request.user.is_authenticated:
        cart, _ = Cart.objects.get_or_create(user=request.user)
        return cart
    else:
        if not request.session.session_key:
            request.session.create()
        session_key = request.session.session_key
        cart, _ = Cart.objects.get_or_create(session_key=session_key, user=None)
        return cart


class _BuyNowItems:
    """Minimal stand-in for cart.items holding a single item."""
    def __init__(self, item):
        self._item = item
    def all(self):
        return [self._item]
    def select_related(self, *a, **k):
        return [self._item]
    def exists(self):
        return True


class BuyNowCart:
    """A one-item 'cart' for the Buy Now flow. Same read interface the checkout
    page and order creation use, but it is NOT the customer's real cart, so
    whatever is sitting in their cart is never charged or touched."""
    is_buy_now = True
    coupon = None
    coupon_id = None
    gift_wrap = False
    gift_wrap_price = 0
    notes = ''

    def __init__(self, item, coupon=None):
        self.item = item
        self.items = _BuyNowItems(item)
        # A product offer saved in the real cart also counts when buying that product now.
        if coupon and coupon.product_id and coupon.product_id == item.product_id:
            self.coupon, self.coupon_id = coupon, coupon.pk

    @property
    def discount_amount(self):
        return self.coupon.discount_for([self.item]) if self.coupon else 0

    @property
    def item_count(self):
        return 1

    @property
    def subtotal(self):
        return self.item.total_price

    @property
    def parcel_charge_total(self):
        return self.item.parcel_charge_total

    @property
    def total(self):
        return max(self.subtotal - self.discount_amount + self.parcel_charge_total, 0)


# ─── HOME ────────────────────────────────────────────────────────────────────
RECENTLY_VIEWED_KEY = 'recently_viewed'
RECENTLY_VIEWED_MAX = 12


def _rated(qs):
    """Annotate a product queryset with the approved-review rating used by the card."""
    return qs.annotate(
        avg_rating=Avg('reviews__rating', filter=Q(reviews__status=Review.STATUS_APPROVED)),
        rating_count=Count('reviews', filter=Q(reviews__status=Review.STATUS_APPROVED)),
    )


def _recently_viewed(request, exclude_pk=None, limit=8):
    """Products this visitor opened recently (stored in the session), newest first."""
    ids = [i for i in request.session.get(RECENTLY_VIEWED_KEY, []) if i != exclude_pk][:limit]
    if not ids:
        return []
    found = {p.pk: p for p in _rated(Product.objects.filter(pk__in=ids, is_active=True))}
    return [found[i] for i in ids if i in found]


def _deal_products(limit=12):
    """Active products sold below their M.R.P., biggest discount first."""
    qs = Product.objects.filter(is_active=True, compare_price__isnull=False, compare_price__gt=F('base_price'))
    qs = qs.annotate(_disc=ExpressionWrapper(
        (F('compare_price') - F('base_price')) / F('compare_price'),
        output_field=DecimalField(max_digits=10, decimal_places=4)))
    return _rated(qs).order_by('-_disc', '-created_at')[:limit]


def _todays_deals(limit=12):
    """Staff-picked deals (Manage → Product Rows), in their order; a picked
    product only shows while it really is a deal. Nothing picked = automatic."""
    if HomeProductPick.objects.filter(list_name=HomeProductPick.LIST_DEALS).exists():
        return [p for p in _picked_products(HomeProductPick.LIST_DEALS, 40) if p.is_deal][:limit]
    return _deal_products(limit)


def _picked_products(list_name, limit):
    if list_name == HomeProductPick.LIST_MORE:
        HomeProductPick.sync_more()   # new products join the row automatically
    ids = list(HomeProductPick.objects.filter(list_name=list_name, product__is_active=True, hidden=False)
               .values_list('product_id', flat=True)[:limit])
    if not ids:
        return []
    found = {p.pk: p for p in _rated(Product.objects.filter(pk__in=ids)).prefetch_related('images')}
    return [found[i] for i in ids if i in found]


def _deal_sections():
    from django.utils import timezone
    now = timezone.now()
    sections = (DealSection.objects.filter(is_active=True)
                .filter(Q(ends_at__isnull=True) | Q(ends_at__gt=now))
                .prefetch_related('items__product__images'))
    out = []
    for sec in sections:
        sec.live_items = [it for it in sec.items.all() if it.product.is_active]
        if sec.live_items:
            out.append(sec)
    return out


def _hero_slides():
    """Active hero slides ready for the template (skips slides whose product is gone/hidden
    and that have no custom link)."""
    out = []
    for sl in HeroSlide.objects.filter(is_active=True).select_related('product').prefetch_related('product__images'):
        if sl.product_id and not (sl.product and sl.product.is_active) and not sl.link:
            continue
        avg, count = sl.rating() if sl.show_rating else (None, 0)
        sl.r_avg, sl.r_count = avg, count
        out.append(sl)
    return out


def _price_tiles_more(tiles):
    """Where the arrow beside the "All under ₹…" title goes: the staff-set link,
    else the product list up to the highest tile price."""
    ss = StoreSettings.objects.first()
    if ss and ss.price_tiles_link:
        return ss.price_tiles_link
    prices = [t.max_price for t in tiles if t.max_price is not None]
    url = reverse('store:products')
    return f'{url}?max_price={max(prices).normalize():f}' if prices else url


def home(request):
    banners = Banner.objects.filter(is_active=True).order_by('display_order')
    featured_products = Product.objects.filter(is_active=True, is_featured=True)[:8]
    categories = Category.objects.filter(is_active=True).prefetch_related('images').distinct()
    all_products = Product.objects.filter(is_active=True).annotate(
        avg_rating=Avg('reviews__rating', filter=Q(reviews__status=Review.STATUS_APPROVED)),
        rating_count=Count('reviews', filter=Q(reviews__status=Review.STATUS_APPROVED)),
    )[:12]
    best_reviews = Review.objects.filter(
        status=Review.STATUS_APPROVED, featured_on_home=True
    ).select_related('product').order_by('-created_at')[:8]
    # Store-wide aggregate rating shown in the "Loved by our customers" header
    approved_reviews = Review.objects.filter(status=Review.STATUS_APPROVED)
    reviews_summary = approved_reviews.aggregate(avg=Avg('rating'), total=Count('id'))
    # Flatten all banner images into a single swipeable list
    banner_slides = []
    for b in banners:
        for img in b.all_images:
            banner_slides.append({
                'url': img.url if hasattr(img, 'url') else str(img),
                'link': b.effective_link,
                'cta_text': b.cta_text or 'Shop Now',
            })
    price_tiles = list(HomeTile.objects.filter(is_active=True, section=HomeTile.SECTION_PRICE))
    context = {
        'banners': banners,
        'banner_slides': banner_slides,
        'featured_products': featured_products,
        'categories': categories,
        'all_products': all_products,
        'best_reviews': best_reviews,
        'reviews_avg': round(reviews_summary['avg'] or 0, 2),
        'reviews_total': reviews_summary['total'] or 0,
        'hero_slides': _hero_slides(),
        'suggested_products': _picked_products(HomeProductPick.LIST_SUGGESTED, 12),
        'deal_sections': _deal_sections(),
        'more_products': _picked_products(HomeProductPick.LIST_MORE, 24),
        'deal_products': _todays_deals(),
        'price_tiles': price_tiles,
        'price_tiles_more': _price_tiles_more(price_tiles),
    }
    return render(request, 'store/home.html', context)


# ─── PRODUCTS ────────────────────────────────────────────────────────────────
SORT_CHOICES = [
    ('popular', 'Popularity'), ('newest', 'Newest First'), ('price_low', 'Price — Low to High'),
    ('price_high', 'Price — High to Low'), ('discount', 'Discount — High to Low'), ('rating', 'Customer Rating'),
]
PRICE_RANGES = [(None, 299, 'Under ₹299'), (300, 499, '₹300 – ₹499'), (500, 999, '₹500 – ₹999'),
                (1000, 1999, '₹1,000 – ₹1,999'), (2000, None, '₹2,000 and above')]
RATING_CHOICES = [(4, '4★ & above'), (3, '3★ & above')]
DISCOUNT_CHOICES = [(50, '50% or more'), (30, '30% or more'), (20, '20% or more'), (10, '10% or more')]


def products(request):
    qs = Product.objects.filter(is_active=True).prefetch_related('images')
    cat_slugs = [c for c in request.GET.getlist('category') if c][:20]
    category_slug = cat_slugs[0] if len(cat_slugs) == 1 else ''
    search = request.GET.get('q', '')
    # "SORT BY" default is staff-configurable from the manage portal
    # (Settings → Products page default sort) — customers can still change
    # it, but the dropdown opens on whatever the staff picked.
    try:
        store_settings = StoreSettings.objects.first()
        default_sort = store_settings.default_sort if store_settings else 'newest'
    except Exception:
        # DB not migrated yet for the default_sort column, or no row exists —
        # never let this take the whole products page down.
        default_sort = 'newest'
    sort = request.GET.get('sort') or default_sort
    bestseller = request.GET.get('bestseller')

    if bestseller:
        qs = qs.filter(is_bestseller=True)
    if search:
        qs = qs.filter(Q(name__icontains=search) | Q(category__name__icontains=search) | Q(search_keywords__icontains=search)
                       | Q(model_name__icontains=search))

    def _price(name):
        try:
            v = Decimal(request.GET.get(name, '').strip())
            return min(v, Decimal('99999999')) if v.is_finite() and v >= 0 else None
        except (InvalidOperation, ValueError):
            return None
    min_price, max_price = _price('min_price'), _price('max_price')
    if min_price is not None:
        qs = qs.filter(base_price__gte=min_price)
    if max_price is not None:
        qs = qs.filter(base_price__lte=max_price)
    deals = request.GET.get('deals') == '1'
    if deals:
        qs = qs.filter(compare_price__isnull=False, compare_price__gt=F('base_price'))
    in_stock = request.GET.get('in_stock') == '1'
    if in_stock:
        qs = qs.filter(Q(track_inventory=False) | Q(stock__gt=0))

    def _int(name, allowed):
        try:
            v = int(request.GET.get(name, ''))
            return v if v in allowed else None
        except ValueError:
            return None
    min_rating = _int('rating', {r for r, _ in RATING_CHOICES})
    min_discount = _int('discount', {d for d, _ in DISCOUNT_CHOICES})

    # Star rating + review count, used by the product card badge on every listing
    qs = qs.annotate(
        avg_rating=Avg('reviews__rating', filter=Q(reviews__status=Review.STATUS_APPROVED)),
        rating_count=Count('reviews', filter=Q(reviews__status=Review.STATUS_APPROVED)),
        _disc=ExpressionWrapper(
            (F('compare_price') - F('base_price')) * 100 / F('compare_price'),
            output_field=DecimalField(max_digits=10, decimal_places=2)),
    )
    if min_rating:
        qs = qs.filter(avg_rating__gte=min_rating)
    if min_discount:
        qs = qs.filter(compare_price__gt=F('base_price'), _disc__gte=min_discount)

    # Category counts for the filter panel, from everything else that's filtered
    cat_counts = dict(qs.order_by().values_list('category__slug').annotate(n=Count('id', distinct=True)))
    if cat_slugs:
        qs = qs.filter(category__slug__in=cat_slugs)

    if request.GET.get('_count') == '1':
        return JsonResponse({'count': qs.count()})

    if sort == 'discount':
        qs = qs.order_by(F('_disc').desc(nulls_last=True), '-created_at')
    elif sort == 'rating':
        qs = qs.order_by(F('avg_rating').desc(nulls_last=True), '-rating_count')
    elif sort == 'price_low':
        qs = qs.order_by('base_price')
    elif sort == 'price_high':
        qs = qs.order_by('-base_price')
    elif sort == 'popular':
        qs = qs.order_by('-rating_count', '-avg_rating')
    else:
        qs = qs.order_by('-created_at')

    categories = list(Category.objects.filter(is_active=True))
    for c in categories:
        c.filter_count = cat_counts.get(c.slug, 0)

    # Chips for each filter in use, each with a link that removes just that one
    def _without(*keys, value=None):
        q = request.GET.copy()
        for k in keys:
            if value is not None and k == 'category':
                q.setlist('category', [v for v in q.getlist('category') if v != value])
            else:
                q.pop(k, None)
        q.pop('_count', None)
        s = q.urlencode()
        return '?' + s if s else request.path
    applied = []
    names = {c.slug: c.name for c in categories}
    for s in cat_slugs:
        applied.append({'label': names.get(s, s), 'url': _without('category', value=s)})
    if min_price is not None or max_price is not None:
        if min_price is not None and max_price is not None:
            lbl = f'₹{min_price:,.0f} – ₹{max_price:,.0f}'
        elif max_price is not None:
            lbl = f'Under ₹{max_price:,.0f}'
        else:
            lbl = f'₹{min_price:,.0f} and above'
        applied.append({'label': lbl, 'url': _without('min_price', 'max_price')})
    if min_rating:
        applied.append({'label': f'{min_rating}★ & above', 'url': _without('rating')})
    if min_discount:
        applied.append({'label': f'{min_discount}% off or more', 'url': _without('discount')})
    if deals:
        applied.append({'label': 'Deals', 'url': _without('deals')})
    if in_stock:
        applied.append({'label': 'In stock only', 'url': _without('in_stock')})

    context = {
        'products': qs,
        'categories': categories,
        'selected_category': category_slug,
        'selected_categories': cat_slugs,
        'sort_choices': SORT_CHOICES,
        'price_ranges': PRICE_RANGES,
        'rating_choices': RATING_CHOICES,
        'discount_choices': DISCOUNT_CHOICES,
        'min_rating': min_rating,
        'min_discount': min_discount,
        'in_stock': in_stock,
        'applied_filters': applied,
        'filter_count': len(applied),
        'search': search,
        'sort': sort,
        'bestseller_filter': bool(bestseller),
        'min_price': min_price,
        'max_price': max_price,
        'deals_filter': deals,
    }
    return render(request, 'store/products.html', context)


def product_detail(request, slug):
    product = get_object_or_404(Product, slug=slug, is_active=True)
    review_qs = product.reviews.filter(status=Review.STATUS_APPROVED)
    avg_rating = review_qs.aggregate(avg=Avg('rating'))['avg'] or 0
    rating_counts = {i: review_qs.filter(rating=i).count() for i in range(1, 6)}
    review_total = sum(rating_counts.values())
    # "5 star ▬▬▬ 73%" rows, highest first
    rating_rows = [
        {'star': i, 'count': rating_counts[i],
         'pct': round(rating_counts[i] * 100 / review_total) if review_total else 0}
        for i in range(5, 0, -1)
    ]
    reviews = list(review_qs.annotate(helpful_n=Count('helpful_votes')))
    # "Verified Purchase" only for reviewers whose own delivered order has this product
    buyer_ids = set(OrderItem.objects.filter(
        product=product, order__status__in=REVIEWABLE_ORDER_STATUSES, order__user__isnull=False,
    ).values_list('order__user_id', flat=True))
    helped_ids = set()
    if request.user.is_authenticated:
        helped_ids = set(ReviewHelpful.objects.filter(
            user=request.user, review__product=product).values_list('review_id', flat=True))
    photo_reviews = []
    for r in reviews:
        r.verified = bool(r.user_id and r.user_id in buyer_ids)
        r.voted = r.pk in helped_ids
        r.photo_idx = None
        if r.photo:
            r.photo_idx = len(photo_reviews)
            photo_reviews.append(r)
    related = Product.objects.filter(category=product.category, is_active=True).exclude(pk=product.pk).annotate(
        r_avg=Avg('reviews__rating', filter=Q(reviews__status=Review.STATUS_APPROVED)),
        r_count=Count('reviews', filter=Q(reviews__status=Review.STATUS_APPROVED)),
    )[:4]
    context = {
        'product': product,
        'reviews': reviews,
        'review_total': review_total,
        'avg_rating': avg_rating,
        'rating_counts': rating_counts,
        'rating_rows': rating_rows,
        'photo_reviews': photo_reviews,
        'related': related,
        'images': product.images.all(),
        'can_review': _can_review(request.user, product),
        'already_reviewed': _already_reviewed(request.user, product),
        'recently_viewed': _recently_viewed(request, exclude_pk=product.pk, limit=8),
    }
    # Remember this product for "Keep shopping for" (session only, no tracking cookies)
    viewed = [i for i in request.session.get(RECENTLY_VIEWED_KEY, []) if i != product.pk]
    request.session[RECENTLY_VIEWED_KEY] = [product.pk] + viewed[:RECENTLY_VIEWED_MAX - 1]
    return render(request, 'store/product_detail.html', context)


# ─── REVIEWS ─────────────────────────────────────────────────────────────────

@require_POST
def review_helpful(request, pk):
    """Toggle "Helpful" on an approved review. One vote per signed-in shopper."""
    review = get_object_or_404(Review, pk=pk, status=Review.STATUS_APPROVED)
    if not request.user.is_authenticated:
        nxt = reverse('store:product_detail', args=[review.product.slug]) if review.product else '/'
        return JsonResponse({'success': False, 'need_login': True,
                             'redirect': f"{reverse('store:login')}?next={quote_plus(nxt)}"}, status=401)
    if review.user_id == request.user.id:
        return JsonResponse({'success': False, 'message': "You can't mark your own review as helpful."}, status=400)
    vote, created = ReviewHelpful.objects.get_or_create(review=review, user=request.user)
    if not created:
        vote.delete()
    return JsonResponse({'success': True, 'voted': created,
                         'count': ReviewHelpful.objects.filter(review=review).count()})

# A customer can review a product once their order has been delivered.
REVIEWABLE_ORDER_STATUSES = ("delivered",)


def _reviewable_products(user):
    """Products from this customer's delivered orders that they have not
    reviewed yet — only real buyers can review."""
    if not user.is_authenticated:
        return Product.objects.none()
    bought = OrderItem.objects.filter(
        order__user=user, order__status__in=REVIEWABLE_ORDER_STATUSES, product__isnull=False
    ).values_list('product_id', flat=True)
    reviewed = Review.objects.filter(user=user, product__isnull=False).values_list('product_id', flat=True)
    return Product.objects.filter(pk__in=list(bought)).exclude(pk__in=list(reviewed))


def _can_review(user, product):
    return _reviewable_products(user).filter(pk=product.pk).exists()


def _already_reviewed(user, product):
    return user.is_authenticated and Review.objects.filter(user=user, product=product).exists()


def reviews_page(request):
    reviews = Review.objects.filter(status=Review.STATUS_APPROVED).order_by('-created_at')
    sort = request.GET.get('sort', 'newest')
    if sort == 'highest':
        reviews = reviews.order_by('-rating', '-created_at')
    elif sort == 'lowest':
        reviews = reviews.order_by('rating', '-created_at')
    avg_rating = reviews.aggregate(avg=Avg('rating'))['avg'] or 0
    rating_counts = {i: reviews.filter(rating=i).count() for i in range(1, 6)}
    total = reviews.count()
    context = {
        'reviews': reviews,
        'avg_rating': avg_rating,
        'rating_counts': rating_counts,
        'total_reviews': total,
        'sort': sort,
    }
    return render(request, 'store/reviews.html', context)


@login_required
def write_review(request):
    """Only customers who RECEIVED a product can review it (one review per
    product). Reached from My Orders → order → "Write a review"."""
    products = _reviewable_products(request.user)
    if not products.exists():
        done = Review.objects.filter(user=request.user, product__isnull=False).exists()
        messages.info(request, 'You have reviewed everything you received. Thank you!' if done else 'You can review a product once it has been delivered.')
        return redirect('store:my_orders')

    def _render(form):
        return render(request, 'store/write_review.html', {'form': form, 'products': products})

    if request.method == 'POST':
        form = ReviewForm(request.POST, request.FILES)
        if form.is_valid():
            try:
                product_id_int = int(request.POST.get('product', '').strip())
            except (ValueError, TypeError):
                product_id_int = 0
            if not products.filter(pk=product_id_int).exists():
                messages.error(request, 'Please choose a product from your orders.')
                return _render(form)

            rating = form.cleaned_data.get('rating')
            if not isinstance(rating, int) or not (1 <= rating <= 5):
                messages.error(request, 'Rating must be between 1 and 5 stars.')
                return _render(form)

            if len(form.cleaned_data.get('body', '')) > 2000:
                messages.error(request, 'Review text must be 2000 characters or fewer.')
                return _render(form)

            review = form.save(commit=False)
            review.user = request.user
            review.status = Review.STATUS_PENDING
            review.product_id = product_id_int
            try:
                review.save()
            except Exception as e:
                logger.exception('Review save failed (product=%s, has_photo=%s)', product_id_int, bool(request.FILES.get('photo')))
                messages.error(
                    request,
                    "We couldn't publish your review just now — this usually "
                    "means the photo upload failed. Please try again, or "
                    "submit without a photo."
                )
                return _render(form)
            messages.success(request, 'Thanks for your feedback! Your review will appear once our team has reviewed it.')
            return redirect('store:my_orders')
        return _render(form)

    initial = {'reviewer_name': request.user.get_full_name() or ''}
    if request.GET.get('rating') in ('1', '2', '3', '4', '5'):
        initial['rating'] = request.GET['rating']      # a star tapped in the review email
    return _render(ReviewForm(initial=initial))


# ─── ABOUT ───────────────────────────────────────────────────────────────────
def about(request):
    content = AboutPageContent.objects.first()
    if not content:
        content = AboutPageContent()
    return render(request, 'store/about.html', {'content': content})


# ─── HELP ────────────────────────────────────────────────────────────────────
HELP_TOPICS = ['Where is my order', 'Damaged or wrong item', 'Return or refund', 'Payment problem', 'Cancel an order', 'A product question', 'Something else']


def help_support(request):
    user = request.user
    orders = list(Order.confirmed_for(user).order_by('-created_at')[:10]) if user.is_authenticated else []
    picked = request.POST.get('order', request.GET.get('order', ''))
    picked = picked if any(o.order_id == picked for o in orders) else ''       # only their own orders
    if request.method == 'POST':
        form = EnquiryForm(request.POST, request.FILES)
        if form.is_valid():
            if not _rate_limit(request, 'help_message', 10, 600):
                messages.error(request, 'Too many messages. Please try again in a few minutes.')
            else:
                if picked:
                    form.instance.subject = f'{form.cleaned_data["subject"][:160]} (order #{picked})'
                if not _sent_just_now(form):
                    form.save()
                messages.success(request, "Your message has been sent. We'll reply within 24 hours.")
                return redirect('store:help')
    else:
        initial = {}
        if user.is_authenticated:
            profile = getattr(user, 'profile', None)
            initial = {'full_name': user.get_full_name(), 'email': user.email, 'phone': normalize_phone(profile.phone) if profile else ''}
        form = EnquiryForm(initial=initial)
    return render(request, 'store/help.html', {
        'form': form, 'faqs': HelpFAQ.objects.filter(is_active=True), 'topics': HELP_TOPICS, 'orders': orders, 'picked_order': picked})


def _sent_just_now(form, kind=None):
    """The same message from the same phone in the last 10 minutes: a second tap or a page reload,
    so it is not saved twice."""
    d = form.cleaned_data
    qs = Enquiry.objects.filter(phone=d.get('phone', ''), message=d.get('message', ''),
                                created_at__gte=timezone.now() - timedelta(minutes=10))
    if kind:
        qs = qs.filter(enquiry_type=kind)
    return qs.exists()


# ─── CUSTOMIZATION ENQUIRY ───────────────────────────────────────────────────
def custom_enquiry(request):
    """Public form: ask for a customised version of a product (or a custom idea)."""
    if request.method == 'POST':
        form = CustomEnquiryForm(request.POST, request.FILES)
        # Only a VALID submission uses up the allowance, so typos / validation errors
        # never lock a customer out.
        if form.is_valid():
            if not _rate_limit(request, 'custom_enquiry', 10, 600):
                messages.error(request, 'Too many requests. Please try again in a few minutes.')
            else:
                if not _sent_just_now(form, Enquiry.TYPE_CUSTOMIZATION):
                    form.save()
                messages.success(request, "Thanks! Your customization request has been sent. We'll contact you within 24 hours.")
                return redirect('store:custom_enquiry')
    else:
        initial = {}
        pid = request.GET.get('product', '')
        if pid.isdecimal() and len(pid) < 12:
            initial['product'] = int(pid)   # preselects it in the multi-product picker
        if request.user.is_authenticated:
            initial['full_name'] = request.user.get_full_name()
            initial['email'] = request.user.email
            try:
                initial['phone'] = request.user.profile.phone
            except Exception:
                pass
        form = CustomEnquiryForm(initial=initial)
    if form.is_bound:
        selected = [str(v) for v in request.POST.getlist('products') or request.POST.getlist('product') if v]
    else:
        selected = [str(form.initial['product'])] if form.initial.get('product') else []
    return render(request, 'store/custom_enquiry.html', {'form': form, 'selected_products': selected})


# ─── CART ────────────────────────────────────────────────────────────────────
def _deal_notice(request, result):
    """Tell the shopper when a deal's extra discount was added to or taken off their cart."""
    if result['applied']:
        messages.success(request, 'Extra deal discount applied to: ' + ', '.join(result['applied']) + '.')
    if result['repriced']:
        messages.info(request, 'The price has changed for: ' + ', '.join(result['repriced']) + '.')
    if result['removed']:
        messages.info(request, 'The deal has ended for: ' + ', '.join(result['removed']) + '. Price updated.')


def cart(request):
    cart = get_or_create_cart(request)
    _deal_notice(request, refresh_cart_deals(cart.items.select_related('product')))
    store_s = StoreSettings.objects.first()
    context = {
        'cart': cart,
        'cart_items': cart.items.select_related(
            'product', 'selected_packaging'
        ).prefetch_related('product__images').all(),
        'store_settings': store_s,
    }
    in_cart = list(context['cart_items'].values_list('product_id', flat=True))
    context['recommended'] = _rated(
        Product.objects.filter(is_active=True).exclude(pk__in=in_cart).exclude(track_inventory=True, stock__lte=0)
    ).order_by('-is_bestseller', '-is_featured', '-created_at')[:12]
    context['recently_viewed'] = [p for p in _recently_viewed(request, limit=12) if p.pk not in in_cart]
    return render(request, 'store/cart.html', context)


# ─── CATEGORIES / ACCOUNT HUB ────────────────────────────────────────────────
def categories_page(request):
    cats = Category.objects.filter(is_active=True).annotate(
        product_total=Count('products', filter=Q(products__is_active=True))
    ).prefetch_related('images')
    return render(request, 'store/categories.html', {'all_categories': cats})


@login_required
def account(request):
    user = request.user
    orders = Order.confirmed_for(user).order_by('-created_at')
    recent_orders = [order_history.describe(o) for o in orders.prefetch_related('items__product__images', 'status_logs')[:4]]
    buy_again_ids = []
    for pid in OrderItem.objects.filter(order__user=user, order__status='delivered', product__isnull=False) \
            .order_by('-order__created_at').values_list('product_id', flat=True):
        if pid not in buy_again_ids:
            buy_again_ids.append(pid)
        if len(buy_again_ids) >= 8:
            break
    found = {p.pk: p for p in _rated(Product.objects.filter(pk__in=buy_again_ids, is_active=True))}
    buy_again = [found[i] for i in buy_again_ids if i in found]
    wishlist = [f.product for f in Favorite.objects.filter(user=user, product__is_active=True)
                .select_related('product').order_by('-id')[:6]]
    context = {
        'recent_orders': recent_orders,
        'orders_total': orders.count(),
        'buy_again': buy_again,
        'wishlist_preview': wishlist,
        'recently_viewed': _recently_viewed(request),
        'default_address': SavedAddress.objects.filter(user=user).first(),
        'address_total': SavedAddress.objects.filter(user=user).count(),
    }
    return render(request, 'store/account.html', context)


def cart_drawer_refresh(request):
    """Re-renders just the mini-cart drawer's inner content. Used after Add
    to Cart so the drawer can be opened with fresh data via AJAX instead of
    reloading the whole page (a full reload was racing with — and silently
    breaking — the drawer if the customer tapped the cart icon right after)."""
    refresh_cart_deals(get_or_create_cart(request).items.select_related('product'))
    return render(request, 'store/_cart_drawer_content.html', {})


@require_POST
def add_to_cart(request, product_id):
    # Handle auth manually so AJAX gets JSON not a redirect
    if not request.user.is_authenticated:
        # Come back to the product: the "add" address itself can't be opened
        slug = Product.objects.filter(pk=product_id, is_active=True).values_list('slug', flat=True).first()
        back = reverse('store:product_detail', args=[slug]) if slug else reverse('store:products')
        if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
            return JsonResponse({'success': False, 'need_login': True, 'redirect': f'/accounts/login/?next={quote_plus(back)}'}, status=401)
        return redirect(f'/accounts/login/?next={quote_plus(back)}')

    # Rate limit: 30 add-to-cart actions per minute per user
    if not _rate_limit(request, 'add_cart', 30, 60):
        if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
            return JsonResponse({'success': False, 'error': 'rate_limited', 'message': 'Too many requests. Please slow down.'}, status=429)
        messages.error(request, 'Too many requests. Please wait a moment.')
        return redirect('store:products')

    # Validate product_id is a positive integer
    try:
        product_id = int(product_id)
        if product_id <= 0:
            raise ValueError()
    except (ValueError, TypeError):
        return JsonResponse({'success': False, 'message': 'Invalid product.'}, status=400)

    product = get_object_or_404(Product, pk=product_id, is_active=True)

    # Out of stock check
    if not product.is_in_stock:
        if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
            return JsonResponse({'success': False, 'error': 'out_of_stock', 'message': 'This product is currently out of stock.'})
        messages.error(request, 'Sorry, this product is currently out of stock.')
        return redirect('store:product_detail', slug=product.slug)

    cart = get_or_create_cart(request)
    is_ajax = request.headers.get('X-Requested-With') == 'XMLHttpRequest'
    buy_now = request.POST.get('buy_now') == '1'
    try:
        quantity = max(1, int(request.POST.get('quantity', 1) or 1))
    except (ValueError, TypeError):
        quantity = 1

    def _reject(error, msg):
        if is_ajax:
            return JsonResponse({'success': False, 'error': error, 'message': msg})
        messages.warning(request, msg)
        return redirect('store:product_detail', slug=product.slug)

    # 'Buy Now' is its own purchase: it never merges with what's already in
    # the cart, so only this product's quantity counts toward the limits.
    existing_qty = 0 if buy_now else sum(
        item.quantity for item in cart.items.filter(product=product)
    )

    # Per-order limit set by the admin when the product was added (e.g. 10).
    order_limit = product.max_order_quantity or (0 if product.track_inventory else product.max_per_order)
    if order_limit and existing_qty + quantity > order_limit:
        left = max(order_limit - existing_qty, 0)
        if left <= 0:
            return _reject('limit_reached', f'You can order a maximum of {order_limit} of this product, and you already have {existing_qty} in your cart.')
        return _reject('limit_reached', f'You can order a maximum of {order_limit} of this product. You can add {left} more.')

    # Enforce stock limit — reject instead of silently capping. Skipped
    # entirely for products with inventory tracking turned off.
    if product.track_inventory:
        available = product.available_stock - existing_qty
        if available <= 0:
            return _reject('out_of_stock', f'Only {product.stock} in stock and you already have {existing_qty} in your cart.')
        if quantity > available:
            return _reject('insufficient_stock', f'Only {available} more available (you have {existing_qty} in cart, stock is {product.stock}).')

    # Older non-JSON customization types: both require an uploaded photo.
    if product.customization_type in ('miniature', 'photo') and not request.FILES.get('custom_photo'):
        message = 'Please upload a photo to continue.' if product.customization_type == 'photo' else 'Please upload a reference photo to continue.'
        if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
            return JsonResponse({'success': False, 'message': message}, status=400)
        messages.error(request, message)
        return redirect('store:product_detail', slug=product.slug)

    # Read builder config from PRODUCT DB (not POST — customer form has no hidden builder input)
    builder_config = product.customization_data or {}

    # ── Server-side enforcement of required customization fields ───────────
    # The storefront JS already blocks/highlights missing required fields, but
    # that is client-side only. Re-validate here so a request that skips the
    # JS (disabled JS, direct POST, etc.) can never add an incomplete
    # customization to the cart.
    if builder_config and isinstance(builder_config, dict):
        sections = builder_config.get('sections', {})
        section_order = builder_config.get('section_order', list(sections.keys()))
        missing = []
        missing_photos = []
        letter_problems = []

        for key in section_order:
            sec = sections.get(key, {})
            if not isinstance(sec, dict) or not sec.get('enabled'):
                continue

            if key == 'photo':
                for i, slot in enumerate(sec.get('slots', [])):
                    if slot.get('required') and not request.FILES.get(f'custom_photo_{i}'):
                        missing_photos.append(slot.get('label') or f'Photo {i + 1}')

            elif key == 'text_fields':
                for i, field in enumerate(sec.get('fields', [])):
                    if field.get('required') and not request.POST.get(f'custom_field_{i}', '').strip():
                        missing.append(field.get('label') or f'Field {i + 1}')

            elif key == 'select_model':
                # Only the choices the page shows: a setup with only blank rows shows no choice, so asks for none.
                options = [o.lower() for o in model_options(sec)]
                picked = ' '.join(request.POST.get('custom_model', '').split()).lower()
                if options and picked not in options:
                    missing.append(sec.get('title') or 'Model selection')

            elif key == 'text_colours':
                for i, slot in enumerate(sec.get('slots', [])):
                    options = [str(col.get('name') or '').strip() for col in slot.get('colours', []) if str(col.get('name') or '').strip()]
                    picked = request.POST.get(f'custom_tc_{i}', '').strip()
                    if options and picked not in options:
                        missing.append(slot.get('title') or f'Text Colour {i + 1}')

            elif key == 'personalisation':
                if request.POST.get('personalisation', 'no') == 'yes':
                    if not request.POST.get('pers_line_0', '').strip():
                        missing.append((sec.get('title') or 'Personalisation') + ' text')

            elif key == 'letters':
                lines, typed = letter_lines(sec), 0
                for ln in lines:
                    text = ' '.join(request.POST.get(f'custom_letters_{ln["index"]}', '').split())
                    n = letters_count(text)
                    typed += n
                    if not n:
                        if ln['required']:
                            missing.append(ln['label'])
                    elif sec.get('letters_only', True) and not letters_only_ok(text):
                        letter_problems.append(f'{ln["label"]}: please use only letters and numbers')
                    elif n < ln['min']:
                        letter_problems.append(f'{ln["label"]}: please type at least {ln["min"]} letters')
                    elif n > ln['max']:
                        letter_problems.append(f'{ln["label"]}: please type {ln["max"]} letters or fewer')
                if lines and not typed and sec.get('charge') == 'only' and not any(l['required'] for l in lines):
                    missing.append(sec.get('title') or 'Your letters')

        if missing_photos:
            message = 'Please upload the photo: ' + ', '.join(missing_photos)
            if missing:
                message += '. Also complete: ' + ', '.join(missing)
            missing = missing_photos + missing
        elif missing:
            message = 'Please complete: ' + ', '.join(missing)
        if letter_problems and not missing:
            message = '. '.join(p[0].upper() + p[1:] for p in letter_problems) + '.'
            missing = letter_problems
        if missing:
            if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
                return JsonResponse({'success': False, 'message': message, 'missing_fields': missing}, status=400)
            messages.error(request, message)
            return redirect('store:product_detail', slug=product.slug)

    # Build clean human-readable choices from customer's submitted values
    customer_choices = {}

    def _choice(label, value):
        """Keep every answer, even when two fields were given the same name."""
        key, n = label, 2
        while key in customer_choices:
            key, n = f'{label} ({n})', n + 1
        customer_choices[key] = value

    builder_size_extra = 0
    letter_texts = None          # what was typed in each box of a Letters step
    builder_size_total = None   # staff-fixed TOTAL price of the chosen size (overrides base + extra)
    if builder_config and isinstance(builder_config, dict):
        sections = builder_config.get('sections', {})
        section_order = builder_config.get('section_order', list(sections.keys()))

        for key in section_order:
            sec = sections.get(key, {})
            if not isinstance(sec, dict) or not sec.get('enabled'):
                continue

            if key == 'text_fields':
                for i, field in enumerate(sec.get('fields', [])):
                    val = request.POST.get(f'custom_field_{i}', '').strip()
                    if val:
                        _choice(field.get('label') or f'Field {i+1}', val)

            elif key == 'colour_combos':
                val = request.POST.get('custom_colour_combo', '').strip()
                if val:
                    _choice(sec.get('title') or 'Colour', val)

            elif key == 'text_colours':
                for i, slot in enumerate(sec.get('slots', [])):
                    val = request.POST.get(f'custom_tc_{i}', '').strip()
                    if val:
                        _choice(slot.get('title') or f'Text Colour {i+1}', val)

            elif key == 'size_options':
                val = request.POST.get('custom_size', '').strip()
                _valid_sizes = [sz.get('label') for sz in sec.get('sizes', []) if sz.get('label')]
                if _valid_sizes and val not in _valid_sizes:
                    _msg = 'Please select a size.'
                    if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
                        return JsonResponse({'success': False, 'message': _msg}, status=400)
                    messages.error(request, _msg)
                    return redirect('store:product_detail', slug=product.slug)
                if val:
                    _choice(sec.get('title') or 'Size', val)
                    # This is the JSON-builder size selector (distinct from the
                    # older separate ProductSize model below) — its extra price
                    # lives inline in the builder JSON, keyed by label.
                    for sz in sec.get('sizes', []):
                        if sz.get('label') == val:
                            try:
                                from decimal import Decimal, InvalidOperation
                                _total = Decimal(str(sz.get('price') or 0))
                                if _total > 0:
                                    builder_size_total = _total
                                else:
                                    # Older products only store an "extra" amount on top of base price.
                                    builder_size_extra = Decimal(str(sz.get('extra_price') or 0))
                            except (TypeError, ValueError, InvalidOperation):
                                builder_size_extra = 0
                            break

            elif key == 'pack_options':
                val = request.POST.get('custom_pack', '').strip()
                if val:
                    _choice('Pack Size', val)

            elif key == 'select_model':
                val = ' '.join(request.POST.get('custom_model', '').split())
                if val and val.lower() in [o.lower() for o in model_options(sec)]:
                    _choice(sec.get('title') or 'Model', val)

            elif key == 'letters':
                letter_texts = []
                for ln in letter_lines(sec):
                    text = ' '.join(request.POST.get(f'custom_letters_{ln["index"]}', '').split())[:ln['max'] * 3]
                    letter_texts += [''] * (ln['index'] - len(letter_texts)) + [text]
                    if text:
                        n = letters_count(text)
                        _choice(ln['label'], f'{text} ({n} letter{"" if n == 1 else "s"})')

            elif key == 'suggestion_box':
                val = request.POST.get('custom_suggestion', '').strip()
                if val:
                    _choice(sec.get('title') or 'Special Instructions', val)

            elif key == 'photo':
                # NOTE: actual file saving + the single choices entry for each photo
                # happens later in the saved_photos block below (using request.FILES).
                # Do NOT write anything here — doing so previously caused each photo
                # to appear twice in the invoice under two different label formats.
                pass

            elif key == 'personalisation':
                pers = request.POST.get('personalisation', 'no')
                if pers == 'yes':
                    pers_type = request.POST.get('pers_type', 'text')
                    if pers_type != 'logo':
                        lines = []
                        for i in range(sec.get('max_lines', 3)):
                            line = request.POST.get(f'pers_line_{i}', '').strip()
                            if line:
                                lines.append(line)
                        if lines:
                            _choice(sec.get('title') or 'Personalisation', ' | '.join(lines))
                        font = request.POST.get('pers_font', '').strip()
                        if font:
                            _choice('Font', font)
                        font_size = request.POST.get('pers_size', '').strip()
                        if font_size:
                            _choice('Font Size', font_size)
                    # Logo file itself is handled by the saved_photos block below
                    # (matches 'pers_logo' in request.FILES) — not duplicated here.

    # Typed answers have no reason to be longer than this
    customization_data = {'choices': {k: v[:1000] for k, v in customer_choices.items()}}
    if letter_texts is not None:
        customization_data['letters'] = letter_texts   # kept so the cart can work the price out again

    unit_price = builder_size_total if builder_size_total is not None else product.base_price + builder_size_extra
    size_label = request.POST.get('selected_size', '') if product.sizes.exists() else ''
    if size_label:
        size_opt = product.sizes.filter(label=size_label).first()
        if size_opt is None:
            return _reject('bad_size', 'That size is not available. Please choose another one.')
        unit_price += size_opt.extra_price
    unit_price = letters_price(builder_config, letter_texts, unit_price)

    if len(request.FILES) > MAX_PHOTOS:
        msg = f'Please upload {MAX_PHOTOS} photos or fewer.'
        if is_ajax:
            return JsonResponse({'success': False, 'message': msg}, status=400)
        return _reject('too_many_photos', msg)

    if buy_now:
        # Only one 'Buy Now' purchase at a time — drop any earlier unfinished one.
        CartItem.all_items.filter(cart=cart, buy_now=True).delete()
    cart_item = CartItem.objects.create(
        cart=cart,
        product=product,
        quantity=quantity,
        unit_price=unit_price,
        customization_data=customization_data,
        selected_size=size_label,
        parcel_charge=product.parcel_charge_price if product.show_parcel_charge else 0,
        buy_now=buy_now,
    )
    # Extra % off from a live deal block (Manage → Deal Sections)
    if refresh_item_deal(cart_item):
        unit_price = cart_item.unit_price

    # Save any uploaded customization photos/logo files to disk.
    # These become OrderItemImage records at checkout (the single source of truth
    # for displaying uploaded files on the invoice) — they are NOT duplicated into
    # the 'choices' text dict.
    from django.core.files.storage import default_storage
    import os as _os

    # Build a map of form field name → human-readable label, using the admin's
    # configured labels wherever available (falls back to a sensible default).
    field_labels = {}
    if builder_config and isinstance(builder_config, dict):
        sections = builder_config.get('sections', {})
        photo_sec = sections.get('photo', {})
        if photo_sec.get('enabled'):
            for i, slot in enumerate(photo_sec.get('slots', [])):
                field_labels[f'custom_photo_{i}'] = slot.get('label') or f'Photo {i+1}'
        pers_sec = sections.get('personalisation', {})
        if pers_sec.get('enabled'):
            field_labels['pers_logo'] = (pers_sec.get('title') or 'Personalisation') + ' Logo'
    field_labels.setdefault('custom_logo', 'Logo')

    saved_photos = {}
    for file_key, upload_file in request.FILES.items():
        if file_key.startswith('custom_photo') or file_key in ('custom_logo', 'pers_logo'):
            valid, err = _validate_uploaded_image(upload_file)
            if not valid:
                cart_item.delete()
                if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
                    return JsonResponse({'success': False, 'message': err}, status=400)
                messages.error(request, err)
                return redirect('store:product_detail', slug=product.slug)
            try:
                # Sanitize the filename: strip any path components and non-
                # alphanumeric characters so it can't be used for path
                # traversal or to overwrite unrelated files.
                base_name = os.path.basename(upload_file.name).replace(' ', '_')
                safe_name = ''.join(c for c in base_name if c.isalnum() or c in ('.', '_', '-')) or 'photo'
                file_path = default_storage.save(
                    f'cart_custom/item_{cart_item.pk}/{file_key}_{safe_name}',
                    upload_file
                )
                label = field_labels.get(file_key) or file_key.replace('custom_photo_', 'Photo ').replace('_', ' ').title()
                saved_photos[file_key] = {
                    'path': file_path,
                    'url': default_storage.url(file_path),
                    'name': upload_file.name,
                    'label': label,
                }
            except Exception:
                pass
    if saved_photos:
        customization_data['uploaded_photos'] = saved_photos
        cart_item.customization_data = customization_data
        cart_item.save()
    elif customization_data:
        cart_item.customization_data = customization_data
        cart_item.save()

    if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
        return JsonResponse({
            'success': True,
            'cart_count': cart.item_count,
            'item_id': cart_item.pk,
            'quantity': cart_item.quantity,
            'checkout_url': (reverse('store:checkout') + f'?buy_now={cart_item.pk}') if buy_now else reverse('store:checkout'),
            'product_name': product.name,
            'product_price': float(unit_price),
            'cart_subtotal': float(cart.subtotal),
            'cart_parcel_charge': float(cart.parcel_charge_total),
            'cart_total': float(cart.total),
            'image_url': product.main_image.image.url if product.main_image else '',
        })
    messages.success(request, f'✅ {product.name} added to cart!')
    return redirect('store:product_detail', slug=product.slug)


@require_POST
def update_cart(request, item_id):
    cart = get_or_create_cart(request)
    action = request.POST.get('action')
    item = CartItem.objects.filter(pk=item_id, cart=cart).first()
    if item is None:
        # Already removed (double tap, stale drawer, another tab). Treat as
        # success and return the real cart so the page re-syncs instead of
        # failing silently with a 404.
        if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
            cart.refresh_from_db()
            return JsonResponse({
                'success': True, 'already_removed': True, 'quantity': 0, 'item_total': 0,
                'cart_subtotal': float(cart.subtotal),
                'cart_parcel_charge': float(cart.parcel_charge_total),
                'cart_total': float(cart.total), 'cart_count': cart.item_count,
            })
        return redirect('store:cart')
    removed = False
    limit_msg = ''
    if action == 'increase':
        cap = item.product.max_per_order
        if item.quantity + 1 > cap:
            limit_msg = (f'Only {cap} allowed per order for this product.' if cap else 'This product is out of stock.')
        else:
            item.quantity += 1
            item.save()
    elif action == 'decrease':
        if item.quantity > 1:
            item.quantity -= 1
            item.save()
        else:
            item.delete()      # "−" on quantity 1 removes the line
            removed = True
    elif action == 'remove':
        item.delete()
        removed = True
    if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
        cart.refresh_from_db()
        return JsonResponse({
            'success': True,
            'removed': removed,
            'quantity': 0 if removed else item.quantity,
            'item_total': 0 if removed else float(item.total_price),
            'cart_subtotal': float(cart.subtotal),
            'cart_parcel_charge': float(cart.parcel_charge_total),
            'cart_total': float(cart.total),
            'cart_count': cart.item_count,
            'limit_message': limit_msg,
        })
    if limit_msg:
        messages.warning(request, limit_msg)
    return redirect('store:cart')


@require_POST
def apply_coupon(request):
    cart = get_or_create_cart(request)
    code = request.POST.get('coupon_code', '').strip().upper()[:50]
    # Secret codes must not be found by trying one after another
    who = request.user.pk if request.user.is_authenticated else client_ip(request)
    if tries('coupon', who) >= 10 or tries('coupon', client_ip(request)) >= 40:
        return JsonResponse({'success': False, 'message': 'Too many wrong codes. Please try again in 15 minutes.'})
    try:
        coupon = Coupon.objects.select_related('product').get(code=code)
        valid, msg = coupon.is_valid()
        if valid and coupon.used_by(request.user):
            return JsonResponse({'success': False, 'message': 'You have already used this code. It works once for each customer.'})
        if valid and coupon.product_id and not coupon.base_for(list(cart.items.all())):
            cart.coupon = coupon
            cart.save()
            return JsonResponse({'success': True, 'message': f'Code saved. It takes money off “{coupon.product.name}” — add it to your cart.',
                                 'code': coupon.code, 'discount': 0, 'discount_amount': 0,
                                 'subtotal': float(cart.subtotal), 'total': float(cart.total)})
        if valid:
            if coupon.base_for(list(cart.items.all())) >= coupon.min_order_value:
                cart.coupon = coupon
                cart.save()
                discount = cart.discount_amount
                display_code = '🔒 Secret' if coupon.is_secret else coupon.code
                return JsonResponse({
                    'success': True,
                    'message': f'🎉 Coupon applied! You save ₹{discount:,.2f}'.replace('.00', ''),
                    'code': display_code,
                    'discount': float(discount),
                    'discount_amount': float(discount),
                    'subtotal': float(cart.subtotal),
                    'total': float(cart.total),
                })
            else:
                return JsonResponse({'success': False, 'message': f'Min order ₹{coupon.min_order_value:.0f} required'})
        else:
            return JsonResponse({'success': False, 'message': msg})
    except Coupon.DoesNotExist:
        add_try(900, 'coupon', who)
        add_try(900, 'coupon', client_ip(request))
        return JsonResponse({'success': False, 'message': 'Invalid coupon code'})


@require_POST
def remove_coupon(request):
    cart = get_or_create_cart(request)
    cart.coupon = None
    cart.save()
    return JsonResponse({
        'success': True,
        'subtotal': float(cart.subtotal),
        'total': float(cart.total),
    })


@require_POST
def save_notes(request):
    cart = get_or_create_cart(request)
    cart.notes = request.POST.get('notes', '')[:2000]
    cart.save()
    return JsonResponse({'success': True})


@require_POST
def toggle_gift_wrap(request):
    cart = get_or_create_cart(request)
    cart.gift_wrap = not cart.gift_wrap
    cart.save()
    return JsonResponse({'success': True, 'gift_wrap': cart.gift_wrap, 'total': float(cart.total), 'gift_wrap_price': float(cart.gift_wrap_price)})


# ─── SAVED ADDRESS VIEWS ─────────────────────────────────────────────────────
def _safe_next_url(request, url):
    """Return `url` only if it is a safe, same-site redirect target, else ''.
    (Was referenced by add_address/edit_address but never defined -> NameError -> HTTP 500
    right after the address was saved.)"""
    from django.utils.http import url_has_allowed_host_and_scheme
    url = (url or '').strip()
    if url and url_has_allowed_host_and_scheme(
            url, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        return url
    return ''


def _address_fields_from_post(request):
    """Read, trim and validate address fields. Returns (data, error_message)."""
    g = lambda k: (request.POST.get(k) or '').strip()
    data = {
        'full_name': g('full_name')[:120],
        'phone': normalize_phone(g('phone')),
        'alternate_phone': normalize_phone(g('alternate_phone')),
        'address_line1': g('address_line1')[:250],
        'address_line2': g('address_line2')[:250],
        'landmark': g('landmark')[:200],
        'city': g('city')[:100],
        'state': g('state')[:100],
        'pincode': ''.join(ch for ch in g('pincode') if ch.isdecimal())[:10],
        'is_default': request.POST.get('is_default') == 'on',
    }
    if not data['full_name']:
        return data, 'Please enter the full name.'
    if len(data['phone']) != 10:
        return data, 'Please enter a valid 10-digit phone number.'
    if not data['address_line1']:
        return data, 'Please enter the house / flat / building details.'
    if not data['city'] or not data['state']:
        return data, 'Please enter the city and state.'
    if len(data['pincode']) != 6:
        return data, 'Please enter a valid 6-digit pincode.'
    return data, ''
def _account_counts(user):
    """The numbers in the account side menu."""
    return {
        'order_count': Order.confirmed_for(user).count(),
        'address_count': user.saved_addresses.count(),
        'wishlist_count': Favorite.objects.filter(user=user, product__is_active=True).count(),
    }


@login_required
def manage_addresses(request):
    """List all saved delivery addresses for the logged-in user."""
    addresses = request.user.saved_addresses.order_by('-is_default', '-pk')
    return render(request, 'store/addresses.html', {
        'addresses': addresses,
        **_account_counts(request.user),
    })


@login_required
def add_address(request):
    """Add a new saved delivery address."""
    if request.method == 'POST':
        data, error = _address_fields_from_post(request)
        if error:
            messages.error(request, error)
            return redirect(request.get_full_path())
        addr = SavedAddress(user=request.user, **data)
        addr.save()
        next_url = _safe_next_url(request, request.POST.get('next') or request.GET.get('next') or '')
        messages.success(request, 'Address saved!')
        if next_url:
            return redirect(next_url)
        return redirect('store:manage_addresses')

    try:
        initial_phone = request.user.profile.phone
    except Exception:
        initial_phone = ''

    return render(request, 'store/address_form.html', {
        'action': 'add',
        'initial_name': request.user.get_full_name(),
        'initial_phone': initial_phone,
        'initial_email': request.user.email,
        'indian_states': INDIAN_STATES,
        'next': request.GET.get('next', ''),
    })


@login_required
def edit_address(request, address_id):
    """Edit an existing saved address."""
    address = get_object_or_404(SavedAddress, id=address_id, user=request.user)
    if request.method == 'POST':
        data, error = _address_fields_from_post(request)
        if error:
            messages.error(request, error)
            return redirect(request.get_full_path())
        for k, v in data.items():
            setattr(address, k, v)
        address.save()
        next_url = _safe_next_url(request, request.POST.get('next') or request.GET.get('next') or '')
        messages.success(request, 'Address updated!')
        if next_url:
            return redirect(next_url)
        return redirect('store:manage_addresses')

    return render(request, 'store/address_form.html', {
        'action': 'edit',
        'address': address,
        'indian_states': INDIAN_STATES,
        'next': request.GET.get('next', ''),
    })


@login_required
def delete_address(request, address_id):
    """Delete a saved address (POST only)."""
    address = get_object_or_404(SavedAddress, id=address_id, user=request.user)
    if request.method == 'POST':
        address.delete()
        return JsonResponse({'success': True})
    return redirect('store:manage_addresses')


@login_required
@require_POST
def set_default_address(request, address_id):
    """Mark a saved address as default."""
    address = get_object_or_404(SavedAddress, id=address_id, user=request.user)
    address.is_default = True
    address.save()
    return JsonResponse({'success': True})


def pincode_lookup(request, pincode):
    """Look up Indian city/state from a 6-digit pincode via the free postal API."""
    import urllib.request as _req
    import json as _json
    nothing = {'success': False, 'city': '', 'state': ''}
    if not (pincode.isascii() and pincode.isdecimal() and len(pincode) == 6):
        return JsonResponse(nothing)
    found = cache.get(f'pincode:{pincode}')
    if found:
        return JsonResponse(found)
    if not _rate_limit(request, 'pincode', 30, 60):
        return JsonResponse(nothing, status=429)
    try:
        url = f'https://api.postalpincode.in/pincode/{pincode}'
        with _req.urlopen(url, timeout=4) as resp:
            data = _json.loads(resp.read())
        if data and data[0].get('Status') == 'Success':
            offices = data[0].get('PostOffice', [])
            if offices:
                po = offices[0]
                found = {
                    'success': True,
                    'city': po.get('District') or po.get('Block') or '',
                    'state': po.get('State', ''),
                    'district': po.get('District', ''),
                }
                cache.set(f'pincode:{pincode}', found, 86400)
                return JsonResponse(found)
    except Exception:
        pass
    return JsonResponse(nothing)


# ─── CHECKOUT ────────────────────────────────────────────────────────────────
@login_required
def checkout(request):
    # Release anything this customer left unpaid earlier (closed tab, etc.)
    # so stock and their cart are back before we look at the cart.
    expire_stale_unpaid_orders(request=request, user=request.user)
    real_cart = get_or_create_cart(request)
    # 'Buy Now': check out ONLY that one product, leaving the cart untouched.
    buy_now_id = (request.GET.get('buy_now') or request.POST.get('buy_now') or '').strip()
    buy_now_item = None
    if buy_now_id:
        try:
            buy_now_item = CartItem.all_items.select_related('product').get(
                pk=int(buy_now_id), cart=real_cart, buy_now=True)
        except (ValueError, CartItem.DoesNotExist):
            messages.warning(request, 'That purchase is no longer available. Please choose the product again.')
            return redirect('store:products')
        prices = refresh_cart_deals([buy_now_item])
        cart = BuyNowCart(buy_now_item, real_cart.coupon)
    else:
        cart = real_cart
        if cart.item_count == 0:
            messages.warning(request, 'Your cart is empty.')
            return redirect('store:cart')
        prices = refresh_cart_deals(cart.items.select_related('product'))
    _deal_notice(request, prices)
    # Where "Add / Edit address" should come back to — keeps the Buy Now item (never the cart).
    checkout_return_url = reverse('store:checkout') + (f'?buy_now={buy_now_item.pk}' if buy_now_item else '')
    store_s = StoreSettings.objects.first()
    saved_addresses = request.user.saved_addresses.all()

    if request.method == 'POST':
        # Nobody is charged more than the total they were looking at.
        if prices['dearer']:
            messages.warning(request, 'The total has changed. Please check it and place your order again.')
            return redirect(checkout_return_url)
        # Never create an order we cannot collect payment for.
        if not (settings.RAZORPAY_KEY_ID and settings.RAZORPAY_KEY_SECRET):
            messages.error(request, 'Online payment is temporarily unavailable, so your order was not placed. Please try again shortly or contact support.')
            return redirect('store:checkout')
        # ── Option A: customer picked a saved address ──
        selected_id = request.POST.get('selected_address_id', '').strip()
        if selected_id:
            try:
                addr = SavedAddress.objects.get(id=int(selected_id), user=request.user)
                combined = addr.address_line1
                if addr.address_line2:
                    combined += ', ' + addr.address_line2
                if addr.landmark:
                    combined += ', Near ' + addr.landmark
                # Every order needs an email: updates, the invoice and the review link go there.
                email_field = CheckoutForm.base_fields['email']
                email = request.POST.get('email', request.user.email or '').strip()
                try:
                    email = email_field.clean(email)
                except ValidationError as e:
                    return render(request, 'store/checkout.html', {
                        'cart': cart, 'form': CheckoutForm(), 'store_settings': store_s,
                        'buy_now_id': buy_now_item.pk if buy_now_item else '', 'checkout_next': checkout_return_url,
                        'saved_addresses': saved_addresses, 'indian_states': INDIAN_STATES, 'picked': selected_id,
                        'order_email': email, 'email_error': e.messages[0],
                    })
                cleaned = {
                    'full_name': addr.full_name,
                    'phone': addr.phone,
                    'alternate_phone': addr.alternate_phone,
                    'email': email,
                    'address': combined,
                    'city': addr.city,
                    'state': addr.state,
                    'pincode': addr.pincode,
                }
            except (ValueError, OverflowError, SavedAddress.DoesNotExist):
                messages.error(request, 'Selected address not found. Please try again.')
                return redirect(checkout_return_url)
        else:
            # ── Option B: customer filled in the address form ──
            form = CheckoutForm(request.POST)
            if not form.is_valid():
                context = {
                    'cart': cart, 'form': form, 'store_settings': store_s,
                    'buy_now_id': buy_now_item.pk if buy_now_item else '',
                    'checkout_next': checkout_return_url,
                    'saved_addresses': saved_addresses, 'indian_states': INDIAN_STATES,
                    'payment_configured': bool(settings.RAZORPAY_KEY_ID and settings.RAZORPAY_KEY_SECRET),
                }
                return render(request, 'store/checkout.html', context)
            cleaned = form.cleaned_data
        # Unpaid orders hold stock for a while, so one account can't make them endlessly
        if not _rate_limit(request, 'place_order', 10, 600):
            messages.error(request, 'You have started many orders in a short time. Please wait a few minutes and try again.')
            return redirect('store:cart')
        if not selected_id:
            # Optionally save this address for future
            if request.POST.get('save_address') == 'on':
                SavedAddress.objects.create(
                    user=request.user,
                    full_name=cleaned['full_name'],
                    phone=cleaned['phone'],
                    alternate_phone=cleaned.get('alternate_phone', ''),
                    address_line1=cleaned['address_line1'],
                    address_line2=cleaned.get('address_line2', ''),
                    landmark=cleaned.get('landmark', ''),
                    city=cleaned['city'],
                    state=cleaned['state'],
                    pincode=cleaned['pincode'],
                    is_default=not saved_addresses.exists(),
                )

        # ── Create order ─────────────────────────────────────────────────────
        from django.db import transaction
        from django.db.models import F
        class _CheckoutError(Exception):
            pass
        try:
            with transaction.atomic():
                # Lock the product rows so two simultaneous checkouts can't both
                # pass the stock check and oversell.
                cart_items = list(cart.items.select_related('product'))
                locked = {p.pk: p for p in Product.objects.select_for_update().filter(pk__in=[i.product_id for i in cart_items])}
                short = []
                for it in cart_items:
                    lp = locked.get(it.product_id)
                    if lp is None or not lp.is_active:
                        raise _CheckoutError(f'"{it.product.name}" is no longer sold. Please remove it to continue.')
                    if it.quantity > 99 and not lp.track_inventory and not lp.max_order_quantity:
                        raise _CheckoutError(f'You can order a maximum of 99 of "{lp.name}".')
                    if lp.track_inventory and it.quantity > lp.stock:
                        short.append((lp.name, lp.stock))
                    elif lp.max_order_quantity and it.quantity > lp.max_order_quantity:
                        raise _CheckoutError(f'You can order a maximum of {lp.max_order_quantity} of \"{lp.name}\".')
                if short:
                    raise _CheckoutError('\n'.join(
                        (f'"{n}" just went out of stock.' if a <= 0 else f'Only {a} left of "{n}".') for n, a in short))
                if cart.coupon_id:
                    locked_coupon = Coupon.objects.select_for_update().get(pk=cart.coupon_id)
                    ok, why = locked_coupon.is_valid()
                    base = locked_coupon.base_for(cart.items.all())
                    if ok and locked_coupon.used_by(request.user):
                        ok, why = False, 'you have already used it'
                    if not ok or (base and base < locked_coupon.min_order_value):
                        raise _CheckoutError('Your coupon is no longer valid (%s). Please review your cart.' % why)
                    cart.coupon = locked_coupon
                # A product offer with that product not in this order is not used, so it is kept.
                used_coupon = cart.coupon if cart.coupon_id and cart.discount_amount else None
                if cart.total < 1:
                    raise _CheckoutError('This order comes to ₹0, so it can\'t be paid for online. Please contact us and we will arrange it.')
                order = Order.objects.create(
                    user=request.user,
                    full_name=cleaned['full_name'],
                    phone=cleaned['phone'],
                    alternate_phone=cleaned.get('alternate_phone', ''),
                    email=cleaned.get('email') or request.user.email or '',
                    address=cleaned['address'],
                    city=cleaned['city'],
                    state=cleaned['state'],
                    pincode=cleaned['pincode'],
                    payment_method='online',
                    status='awaiting_payment',
                    payment_status='pending',
                    is_buy_now=bool(buy_now_item),
                    subtotal=cart.subtotal,
                    discount_amount=cart.discount_amount,
                    gift_wrap=cart.gift_wrap,
                    gift_wrap_price=cart.gift_wrap_price if cart.gift_wrap else 0,
                    parcel_charge_total=cart.parcel_charge_total,
                    total=cart.total,
                    coupon_code=used_coupon.code if used_coupon else '',
                    notes=cart.notes,
                )
                for item in cart.items.all():
                    cust_data = dict(item.customization_data or {})
                    if hasattr(item, 'selected_size') and item.selected_size:
                        cust_data['selected_size'] = item.selected_size
                    order_item = OrderItem.objects.create(
                        order=order, product=item.product,
                        product_name=item.product.name,
                        quantity=item.quantity, unit_price=item.unit_price,
                        parcel_charge=item.parcel_charge,
                        deal_title=(item.deal_section.title[:80] if item.deal_percent and item.deal_section else ''),
                        deal_percent=item.deal_percent if item.deal_section_id else 0,
                        deal_saving=item.deal_saving if item.deal_section_id else 0,
                        customization_data=cust_data,
                    )
                    if item.product.track_inventory:
                        Product.objects.filter(pk=item.product_id).update(stock=F('stock') - item.quantity)
                    from django.core.files.storage import default_storage
                    from django.core.files.base import File
                    import os as _os
                    uploaded_photos = item.customization_data.get('uploaded_photos', {})
                    for slot_key, photo_info in uploaded_photos.items():
                        file_path = photo_info.get('path', '')
                        if file_path and default_storage.exists(file_path):
                            try:
                                with default_storage.open(file_path, 'rb') as f:
                                    fname = _os.path.basename(file_path)
                                    OrderItemImage.objects.create(
                                        order_item=order_item,
                                        image=File(f, name=fname),
                                        slot_label=photo_info.get('label') or slot_key,
                                    )
                            except Exception:
                                pass
                if used_coupon:
                    Coupon.objects.filter(pk=used_coupon.pk).update(used_count=F('used_count') + 1)
                if buy_now_item:
                    buy_now_item.delete()      # the real cart stays as it was, less the offer it used
                    if used_coupon:
                        Cart.objects.filter(pk=real_cart.pk, coupon=used_coupon).update(coupon=None)
                else:
                    cart.items.all().delete()
                    if used_coupon or not (cart.coupon and cart.coupon.product_id):
                        cart.coupon = None
                    cart.gift_wrap = False
                    cart.notes = ''
                    cart.save()

        except _CheckoutError as e:
            for m in str(e).split('\n'):
                messages.error(request, m)
            if buy_now_item:
                if not Product.objects.filter(pk=buy_now_item.product_id, is_active=True).exists():
                    return redirect('store:products')
                return redirect('store:product_detail', slug=buy_now_item.product.slug)
            return redirect('store:cart')
        return redirect('store:payment', order_id=order.order_id)

    # ── GET ──────────────────────────────────────────────────────────────────
    last = Order.objects.filter(user=request.user).exclude(email='').first() if not request.user.email else None
    initial = {'full_name': request.user.get_full_name(), 'email': request.user.email or (last.email if last else '')}
    try:
        initial['phone'] = request.user.profile.phone
    except Exception:
        pass
    form = CheckoutForm(initial=initial)
    context = {
        'order_email': initial['email'],
        'cart': cart,
        'form': form,
        'buy_now_id': buy_now_item.pk if buy_now_item else '',
        'checkout_next': checkout_return_url,
        'store_settings': store_s,
        'saved_addresses': saved_addresses,
        'indian_states': INDIAN_STATES,
        'payment_configured': bool(settings.RAZORPAY_KEY_ID and settings.RAZORPAY_KEY_SECRET),
    }
    return render(request, 'store/checkout.html', context)


# ─── UNPAID ORDER HANDLING ───────────────────────────────────────────────────
# An order only counts as "placed" once payment is verified. Anything else
# (customer closes the tab, network drops, payment fails, card declined…) is
# cancelled automatically, stock + coupon are given back, and the items return
# to the customer's cart. Nothing is ever left sitting in "Awaiting Payment".
UNPAID_ORDER_TTL_MINUTES = 20


def _restore_order_to_cart(order, cart, only_if_empty=False):
    """Put an unpaid order's items back into the cart, keeping size and
    customisation, and merging only into an identical line."""
    if order.is_buy_now:
        return   # a 'Buy Now' purchase never came from the cart, so it never goes back into it
    if only_if_empty and cart.items.exists():
        return
    for item in order.items.select_related('product').all():
        if item.product is None:
            continue
        cust = dict(item.customization_data or {})
        size = cust.pop('selected_size', '') or ''
        existing = None
        for ci in CartItem.objects.filter(cart=cart, product=item.product, selected_size=size):
            if (ci.customization_data or {}) == cust:
                existing = ci
                break
        if existing:
            existing.quantity += item.quantity
            existing.save(update_fields=['quantity'])
        else:
            CartItem.objects.create(
                cart=cart,
                product=item.product,
                quantity=item.quantity,
                unit_price=item.unit_price + (item.deal_saving or 0),
                customization_data=cust,
                selected_size=size,
                parcel_charge=item.parcel_charge,
            )


def _remember_failed_try(order, payments):
    """Keep Razorpay's newest failed attempt, to say why the payment stopped."""
    failed = [p for p in payments if p.get('status') == 'failed']
    order._failed_try = max(failed, key=lambda p: p.get('created_at') or 0) if failed else None


PAY_STOP_FIELDS = ['pay_stop', 'pay_stop_at', 'pay_stop_note', 'pay_stop_method']


def _set_pay_stop(o, reason, failed_try):
    """Save why no money came. What Razorpay says wins over how the customer left the page."""
    if o.pay_stop == 'setup' and not o.razorpay_order_id:
        reason = 'setup'             # the payment window could never open
    o.pay_stop, o.pay_stop_at, o.pay_stop_note, o.pay_stop_method = reason, timezone.now(), '', ''
    if failed_try:
        by_customer = 'cancel' in str(failed_try.get('error_reason') or '').lower()
        o.pay_stop = 'closed' if by_customer else 'failed'
        o.pay_stop_note = '' if by_customer else str(failed_try.get('error_description') or '')[:250]
        o.pay_stop_method = str(failed_try.get('method') or '')[:20]


def _cancel_unpaid_order(order, cart=None, only_if_cart_empty=False, reason='closed'):
    """Cancel an order that was never paid, and save why. Safe to call more than once."""
    from django.db import transaction
    from django.db.models import F
    with transaction.atomic():
        o = Order.objects.select_for_update().get(pk=order.pk)
        if o.is_confirmed or o.status == 'cancelled':
            return False
        o.payment_status = 'failed'
        o.status = 'cancelled'
        _set_pay_stop(o, reason, getattr(order, '_failed_try', None))
        o.save(update_fields=['payment_status', 'status', 'updated_at', *PAY_STOP_FIELDS])
        o.restore_stock()
        if o.coupon_code:
            Coupon.objects.filter(code=o.coupon_code, used_count__gt=0).update(used_count=F('used_count') - 1)
    if cart is not None:
        _restore_order_to_cart(o, cart, only_if_empty=only_if_cart_empty)
    return True


def _mark_order_paid(order, payment_id='', signature='', request=None):
    """Finalize a verified payment. Idempotent. Returns True if it changed."""
    from django.db import transaction
    from django.db.models import F
    with transaction.atomic():
        o = Order.objects.select_for_update().get(pk=order.pk)
        if o.is_confirmed:
            return False
        was_cancelled = (o.status == 'cancelled')
        o.payment_status = 'paid'
        o.status = 'pending'          # officially placed — visible in manage portal
        if payment_id:
            o.razorpay_payment_id = payment_id
        if signature:
            o.razorpay_signature = signature
        o.pay_stop, o.pay_stop_at, o.pay_stop_note, o.pay_stop_method = '', None, '', ''
        o.save(update_fields=['payment_status', 'status', 'razorpay_payment_id', 'razorpay_signature', 'updated_at', *PAY_STOP_FIELDS])
        if was_cancelled:
            # Paid after we had already released the stock (very late payment) — take it again.
            for it in o.items.select_related('product').all():
                if it.product_id and it.product.track_inventory:
                    Product.objects.filter(pk=it.product_id).update(stock=F('stock') - it.quantity)
            if o.coupon_code:
                Coupon.objects.filter(code=o.coupon_code).update(used_count=F('used_count') + 1)
    try:
        from .emails import send_order_confirmation_email
        send_order_confirmation_email(o, request=request)
    except Exception:
        logger.exception('Order confirmation email failed for order %s', o.order_id)
    return True


def _razorpay_paid_payment(order, client=None):
    """Ask Razorpay whether this order was really paid.
    Returns (known, payment): known=False means Razorpay could not be reached, so
    nobody should assume 'unpaid'. payment is the captured/authorized payment or None."""
    if not (settings.RAZORPAY_KEY_ID and settings.RAZORPAY_KEY_SECRET and order.razorpay_order_id):
        return True, None            # never reached Razorpay → nothing was paid
    try:
        if client is None:
            import razorpay
            client = razorpay.Client(auth=(settings.RAZORPAY_KEY_ID, settings.RAZORPAY_KEY_SECRET))
        pays = client.order.payments(order.razorpay_order_id).get('items', [])
    except Exception:
        logger.exception('Could not check Razorpay for order %s', order.order_id)
        return False, None
    _remember_failed_try(order, pays)
    ok = next((p for p in pays if p.get('status') in ('captured', 'authorized')), None)
    return True, ok


def _confirm_if_paid(order, request=None, client=None):
    """True  → Razorpay says it was paid (the order is now confirmed).
       False → not paid.   None → could not check (do NOT cancel in that case)."""
    known, pay = _razorpay_paid_payment(order, client)
    if not known:
        return None
    if pay:
        _mark_order_paid(order, payment_id=pay.get('id', ''), request=request)
        return True
    return False


def _heal_recent_orders(request, limit=5):
    """Safety net: the customer's recent unpaid/cancelled orders that Razorpay actually
    received money for (browser closed, UPI app switch, ...) are confirmed here."""
    cutoff = timezone.now() - timedelta(days=3)
    qs = (Order.objects.filter(user=request.user, payment_status__in=['pending', 'failed'],
                               created_at__gte=cutoff)
          .exclude(razorpay_order_id='').order_by('-created_at')[:limit])
    for order in qs:
        if not cache.add(f'rzp_heal:{order.pk}', 1, timeout=300):
            continue                 # checked in the last 5 minutes
        try:
            _confirm_if_paid(order, request=request)
        except Exception:
            logger.exception('Healing order %s failed', order.order_id)


def expire_stale_unpaid_orders(request=None, user=None, minutes=UNPAID_ORDER_TTL_MINUTES):
    """Cancel unpaid orders older than `minutes`. Before cancelling, ask Razorpay
    whether the customer actually paid (e.g. paid, then closed the browser before
    we heard back) — if so the order is confirmed instead. If Razorpay can't be
    reached the order is left alone and re-checked next time, so a paid order is
    never cancelled by mistake."""
    cutoff = timezone.now() - timedelta(minutes=minutes)
    qs = Order.objects.filter(status='awaiting_payment', payment_status='pending', created_at__lt=cutoff)
    if user is not None:
        qs = qs.filter(user=user)
    keys_ok = bool(settings.RAZORPAY_KEY_ID and settings.RAZORPAY_KEY_SECRET)
    client = None
    done = 0
    for order in list(qs[:50]):
        try:
            if keys_ok and order.razorpay_order_id:
                try:
                    import razorpay
                    if client is None:
                        client = razorpay.Client(auth=(settings.RAZORPAY_KEY_ID, settings.RAZORPAY_KEY_SECRET))
                    pays = client.order.payments(order.razorpay_order_id).get('items', [])
                    _remember_failed_try(order, pays)
                    ok = next((p for p in pays if p.get('status') in ('captured', 'authorized')), None)
                except Exception:
                    logger.exception('Could not check Razorpay for order %s; will retry later', order.order_id)
                    continue
                if ok:
                    _mark_order_paid(order, payment_id=ok.get('id', ''), request=request)
                    done += 1
                    continue
            cart = None
            if request is not None and request.user.is_authenticated and order.user_id == request.user.pk:
                cart = get_or_create_cart(request)
            if _cancel_unpaid_order(order, cart=cart, only_if_cart_empty=True, reason='timeout'):
                done += 1
        except Exception:
            logger.exception('Failed to expire unpaid order %s', order.order_id)
    return done


@login_required
def payment_page(request, order_id):
    """Creates a Razorpay Order for this store Order and renders the Razorpay
    Checkout widget. GET only — the order itself was already created (as
    'pending') by checkout(); this step is purely about collecting payment."""
    order = get_object_or_404(Order, order_id=order_id, user=request.user)

    if order.is_confirmed:
        return redirect('store:order_placed', order_id=order.order_id)

    if order.status == 'cancelled':
        return redirect(reverse('store:payment_failed', args=[order.order_id]) + '?reason=expired')

    if not (settings.RAZORPAY_KEY_ID and settings.RAZORPAY_KEY_SECRET):
        # Can't take payment, so don't leave a dead order behind — cancel it
        # and hand the items back to the cart.
        _cancel_unpaid_order(order, cart=get_or_create_cart(request), reason='setup')
        return render(request, 'store/payment.html', {
            'order': order,
            'razorpay_key_id': '',
            'payment_not_configured': True,
        })

    # Reuse the existing Razorpay order if we already created one for this
    # order (e.g. customer refreshed the payment page) instead of creating
    # duplicates on every reload.
    if not order.razorpay_order_id:
        try:
            import razorpay
            client = razorpay.Client(auth=(settings.RAZORPAY_KEY_ID, settings.RAZORPAY_KEY_SECRET))
            amount_paise = int(round(float(order.total) * 100))
            rp_order = client.order.create({
                'amount': amount_paise,
                'currency': 'INR',
                'receipt': order.order_id,
                'notes': {'order_id': order.order_id},
            })
            order.razorpay_order_id = rp_order['id']
            order.pay_stop = ''
            order.save(update_fields=['razorpay_order_id', 'pay_stop'])
        except Exception as e:
            logger.exception('Razorpay order creation failed (order_id=%s)', order.order_id)
            Order.objects.filter(pk=order.pk, payment_status='pending').update(pay_stop='setup')     # remembered if they give up
            messages.error(request, 'Could not start the payment right now. Please try again in a moment.')
            return render(request, 'store/payment.html', {
                'order': order,
                'razorpay_key_id': '',
            })

    return render(request, 'store/payment.html', {
        'order': order,
        'razorpay_key_id': settings.RAZORPAY_KEY_ID,
        'amount_paise': int(round(float(order.total) * 100)),
        'callback_url': request.build_absolute_uri(reverse('store:payment_callback', args=[order.order_id])),
    })


@require_POST
@login_required
def payment_verify(request, order_id):
    """Verifies the Razorpay payment signature and finalizes the order."""
    order = get_object_or_404(Order, order_id=order_id, user=request.user)

    if not (settings.RAZORPAY_KEY_ID and settings.RAZORPAY_KEY_SECRET):
        return JsonResponse({'success': False, 'message': 'Online payment is not configured.'}, status=400)

    # Rate limit: 10 verify attempts per minute per user
    if not _rate_limit(request, 'pay_verify', 10, 60):
        logger.warning('Payment verify rate limit exceeded for user %s order %s', request.user.pk, order_id)
        return JsonResponse({'success': False, 'message': 'Too many requests. Please wait before retrying.'}, status=429)

    # Input validation — all three fields must be non-empty strings
    razorpay_payment_id = request.POST.get('razorpay_payment_id', '').strip()
    razorpay_order_id   = request.POST.get('razorpay_order_id', '').strip()
    razorpay_signature  = request.POST.get('razorpay_signature', '').strip()

    if not (razorpay_payment_id and razorpay_order_id and razorpay_signature and razorpay_signature.isascii()):
        logger.warning('Payment verify called with missing fields for order %s', order_id)
        return JsonResponse({'success': False, 'message': 'Invalid payment data received.'}, status=400)

    # Validate that the razorpay_order_id matches what we stored
    # The payment page always creates the Razorpay order first, so an order
    # with no stored ID can never legitimately be verified (otherwise a valid
    # payment from some other, cheaper order could be replayed onto this one).
    if not order.razorpay_order_id or order.razorpay_order_id != razorpay_order_id:
        logger.warning('razorpay_order_id mismatch for order %s', order_id)
        return JsonResponse({'success': False, 'message': 'Payment order ID mismatch.'}, status=400)

    import razorpay
    client = razorpay.Client(auth=(settings.RAZORPAY_KEY_ID, settings.RAZORPAY_KEY_SECRET))

    try:
        client.utility.verify_payment_signature({
            'razorpay_order_id': razorpay_order_id,
            'razorpay_payment_id': razorpay_payment_id,
            'razorpay_signature': razorpay_signature,
        })
        valid = True
    except razorpay.errors.SignatureVerificationError:
        valid = False
    except Exception as e:
        logger.exception('Unexpected error during payment signature verification for order %s', order_id)
        return JsonResponse({'success': False, 'message': 'Verification error. Please contact support.'}, status=500)

    if valid:
        _mark_order_paid(order, payment_id=razorpay_payment_id, signature=razorpay_signature, request=request)
        return JsonResponse({'success': True, 'redirect': reverse('store:order_placed', args=[order.order_id])})

    logger.warning('Payment signature verification failed for order %s payment %s', order_id, razorpay_payment_id)
    return JsonResponse({'success': False, 'message': 'Payment verification failed. Please try again.'}, status=400)


@csrf_exempt
@require_POST
def payment_callback(request, order_id):
    """Razorpay posts the payment result here when the customer pays in redirect mode
    (used on phones, where the page is often unloaded while a UPI app is open).
    The browser's login cookie is not sent on this cross-site POST, so nothing is
    trusted except the signed payload: the signature must verify."""
    pid = request.POST.get('razorpay_payment_id', '').strip()
    oid = request.POST.get('razorpay_order_id', '').strip()
    sig = request.POST.get('razorpay_signature', '').strip()
    order = Order.objects.filter(order_id=order_id).first()

    if order and pid and oid and sig and order.razorpay_order_id == oid \
            and settings.RAZORPAY_KEY_ID and settings.RAZORPAY_KEY_SECRET:
        try:
            import razorpay
            razorpay.Client(auth=(settings.RAZORPAY_KEY_ID, settings.RAZORPAY_KEY_SECRET)) \
                .utility.verify_payment_signature({
                    'razorpay_order_id': oid, 'razorpay_payment_id': pid, 'razorpay_signature': sig})
            _mark_order_paid(order, payment_id=pid, signature=sig)
            return redirect('store:order_placed', order_id=order.order_id)
        except Exception:
            logger.warning('Callback signature check failed for order %s', order_id)
    # No valid signature (declined / cancelled). The failed page asks Razorpay
    # before it cancels anything, so a real payment is never lost. The answer is the
    # same for an order number that does not exist, so nobody can look for real ones.
    return redirect(reverse('store:payment_failed', args=[order_id]) + '?reason=failed')


def _cross_site(request):
    return request.headers.get('Sec-Fetch-Site', '') == 'cross-site'


def cancel_payment(request, order_id):
    """Customer closed the payment window — restore the cart and say it was not paid."""
    if _cross_site(request):
        return redirect('store:home')
    if not request.user.is_authenticated:
        return redirect('store:home')

    try:
        order = Order.objects.get(order_id=order_id, user=request.user)
    except Order.DoesNotExist:
        return redirect('store:home')

    if not order.is_confirmed:
        # The window can close right after a successful payment (UPI app switch, slow
        # network...). Ask Razorpay first so a paid order is never thrown away.
        paid = _confirm_if_paid(order, request=request)
        if paid:
            return redirect('store:order_placed', order_id=order.order_id)
        if paid is None:
            request.session['pay_check'] = order.order_id
            return redirect('store:my_orders')
        _cancel_unpaid_order(order, cart=get_or_create_cart(request))
        return redirect(reverse('store:payment_failed', args=[order.order_id]) + '?reason=cancelled')

    return redirect('store:order_placed', order_id=order.order_id)


def payment_failed(request, order_id):
    """Hard payment failure (card declined, bank error).
    Restores stock + cart items, then renders the failure page.
    No @login_required for same reason as cancel_payment.
    """
    if _cross_site(request):
        return redirect('store:cart')
    if not request.user.is_authenticated:
        return redirect('store:cart')

    try:
        order = Order.objects.get(order_id=order_id, user=request.user)
    except Order.DoesNotExist:
        return redirect('store:cart')

    reason = request.GET.get('reason', 'failed')

    if order.is_confirmed:
        return redirect('store:order_placed', order_id=order.order_id)
    paid = _confirm_if_paid(order, request=request)
    if paid:
        return redirect('store:order_placed', order_id=order.order_id)
    if paid is None:
        # Razorpay unreachable: leave the order alone; it is re-checked later.
        reason = 'checking'
        request.session['pay_check'] = order.order_id
    else:
        _cancel_unpaid_order(order, cart=get_or_create_cart(request))

    return render(request, 'store/payment_failed.html', {
        'order': order,
        'items': order.items.select_related('product'),
        'reason': reason,
        'checking': paid is None,
    })


def _unpaid_redirect(order):
    """Where an order that was never paid belongs: an unpaid order has no order page,
    success page or invoice."""
    if order.status == 'awaiting_payment':
        return redirect('store:payment', order_id=order.order_id)
    return redirect('store:payment_failed', order_id=order.order_id)


@login_required
def order_placed(request, order_id):
    order = get_object_or_404(Order, order_id=order_id, user=request.user)
    if not order.is_confirmed:
        return _unpaid_redirect(order)
    return render(request, 'store/order_placed.html', {'order': order})




# ─── MY ORDERS ───────────────────────────────────────────────────────────────
@login_required
def my_orders(request):
    expire_stale_unpaid_orders(request=request, user=request.user)
    _heal_recent_orders(request)
    checking = _payment_being_checked(request)
    # Only orders whose payment is confirmed. Failed payments are not orders.
    return render(request, 'store/my_orders.html', {**order_history.listing(request.user, request.GET), 'checking': checking})


def _payment_being_checked(request):
    """The payment we could not check with Razorpay earlier, while it is still unknown."""
    oid = request.session.get('pay_check')
    if not oid:
        return None
    order = Order.objects.filter(order_id=oid, user=request.user).first()
    if order and not order.is_confirmed and cache.add(f'rzp_check:{order.pk}', 1, timeout=20):
        if _confirm_if_paid(order, request=request) is False:
            _cancel_unpaid_order(order, cart=get_or_create_cart(request), only_if_cart_empty=True)
        order.refresh_from_db()
    if order and not order.is_confirmed and order.status != 'cancelled':
        return order
    request.session.pop('pay_check', None)
    if order and not order.is_confirmed:
        messages.error(request, f'Your payment of ₹{order.total} did not go through, so no order was placed.')
    return None


def _normalize_order_item_customization(item):
    """
    Turns an OrderItem's raw customization_data (which may contain a nested
    'choices' dict, an 'uploaded_photos' dict, etc.) into a clean, flat list
    of {'label','icon','value','kind'} entries safe to render in any template
    without dumping raw Python dict/repr text onto the page.

    Used by both the order detail page and the customer invoice so the two
    pages always show identical, correctly-formatted customization info.
    """
    import json as _json

    BLOCKED_SUBSTRINGS = ('password', 'pwd', 'token', 'csrf', 'session',
                           'secret', 'email', 'username', 'login', 'signup',
                           'account', 'user_id', 'auth', 'cookie')

    raw = {}
    if hasattr(item, 'customization_data') and item.customization_data:
        r = item.customization_data
        raw = _json.loads(r) if isinstance(r, str) else (r or {})
    if 'choices' in raw and isinstance(raw.get('choices'), dict):
        raw = raw['choices']

    choices = []
    handled = set()

    def _add(label, icon, value, kind='text'):
        if value and str(value).strip():
            choices.append({'label': label, 'icon': icon,
                            'value': str(value).strip(), 'kind': kind})

    TEXT_KEYS  = ['text', 'personalisation', 'Personalisation', 'custom_text', 'Text', 'message', 'Message']
    FONT_KEYS  = ['Font', 'font', 'custom_font']
    COLOR_KEYS = ['Color', 'color', 'colour', 'Colour', 'custom_color']
    SIZE_KEYS  = ['Size', 'size']
    NOTE_KEYS  = ['instructions', 'notes', 'special_instructions', 'suggestion', 'Notes', 'note']

    for key in TEXT_KEYS:
        if key in raw and raw[key] and key not in handled:
            _add('Text', '📝', raw[key], 'text'); handled.add(key); break
    for key in FONT_KEYS:
        if key in raw and raw[key] and key not in handled:
            _add('Font', '🔤', raw[key], 'font'); handled.add(key); break
    for key in COLOR_KEYS:
        if key in raw and raw[key] and key not in handled:
            _add('Colour', '🎨', raw[key], 'color'); handled.add(key); break
    for key in SIZE_KEYS:
        if key in raw and raw[key] and key not in handled:
            _add('Size', '📐', raw[key], 'text'); handled.add(key); break
    for key in NOTE_KEYS:
        if key in raw and raw[key] and key not in handled:
            _add('Notes', '📋', raw[key], 'text'); handled.add(key); break

    # All remaining entries — photo/image/logo keys intentionally skipped here;
    # uploaded files are represented once, via OrderItemImage, never as text.
    for key, val in raw.items():
        if not val or key in handled:
            continue
        lk = key.lower()
        if 'photo' in lk or 'image' in lk or 'pic' in lk or 'logo' in lk:
            continue
        if any(b in lk for b in BLOCKED_SUBSTRINGS):
            continue
        choices.append({'label': key, 'icon': '•', 'value': str(val), 'kind': 'text'})
        handled.add(key)

    order_images = list(item.images.all()) if hasattr(item, 'images') else []
    return choices, order_images


@login_required
def order_detail(request, order_id):
    order = get_object_or_404(Order, order_id=order_id, user=request.user)
    if not order.is_confirmed:
        return _unpaid_redirect(order)
    order_history.describe(order)

    items_data = []
    for item in order.items.all():
        choices, order_images = _normalize_order_item_customization(item)
        can_rev = bool(order.status in REVIEWABLE_ORDER_STATUSES and item.product_id and _can_review(request.user, item.product))
        reviewed = bool(item.product_id and Review.objects.filter(user=request.user, product_id=item.product_id).exists())
        items_data.append({'item': item, 'choices': choices, 'order_images': order_images,
                           'can_review': can_rev, 'reviewed': reviewed})

    return render(request, 'store/order_detail.html', {
        'order': order,
        'items_data': items_data,
    })


@login_required
def customer_invoice(request, order_id, download=False):
    """The customer's own invoice. The download address opens it with the Save as PDF box."""
    from . import invoice
    order = get_object_or_404(Order, order_id=order_id, user=request.user)
    if not order.is_confirmed:
        return _unpaid_redirect(order)
    settings_row = StoreSettings.objects.first() or StoreSettings()
    return render(request, 'invoice/invoice.html', {
        'order': order, 'store_settings': settings_row, 'inv': invoice.build(order, settings_row), 'print_now': download})


def download_invoice(request, order_id):
    return customer_invoice(request, order_id, download=True)


# ─── AUTH ────────────────────────────────────────────────────────────────────
def register(request):
    if request.user.is_authenticated:
        return redirect('store:home')
    if request.method == 'POST':
        form = CustomerRegistrationForm(request.POST)
        agreed_terms = 'agree_terms' in request.POST
        if form.is_valid() and not agreed_terms:
            messages.error(request, 'Please agree to the Terms & Conditions to create an account.')
        elif form.is_valid() and tries('register', client_ip(request)) >= 10:
            messages.error(request, 'Too many accounts were created from this connection. Please try again later.')
        elif form.is_valid():
            add_try(3600, 'register', client_ip(request))
            data = form.cleaned_data
            names = data['full_name'].split(' ', 1)
            # Email address is the login (username) and is required.
            email = data['email'].strip().lower()
            user = User.objects.create_user(
                username=email,
                email=email,
                password=data['password'],
                first_name=names[0][:150],
                last_name=names[1][:150] if len(names) > 1 else '',
            )
            # The post_save signal on User already created a blank UserProfile;
            # just fill in the phone number they gave us.
            UserProfile.objects.update_or_create(user=user, defaults={'phone': data['phone']})
            user = authenticate(request, username=email, password=data['password'])
            login(request, user)
            messages.success(request, f"Welcome to CraftX3D, {user.first_name}!")
            return redirect('store:home')
    else:
        form = CustomerRegistrationForm()
    return render(request, 'store/register.html', {'form': form})


def _find_users_by_identifier(identifier):
    """Login id is the account's email address. A 10-digit phone number is still
    accepted quietly so accounts created during the phone-login period keep
    working. Returns candidate User objects."""
    identifier = (identifier or '').strip()
    if '@' in identifier:
        return list(User.objects.filter(email__iexact=identifier, is_active=True)[:5])
    phone = normalize_phone(identifier)
    if len(phone) != 10:
        return []
    ids = set(User.objects.filter(username=phone, is_active=True).values_list('pk', flat=True))
    ids |= set(UserProfile.objects.filter(phone__endswith=phone, user__is_active=True).values_list('user_id', flat=True))
    return list(User.objects.filter(pk__in=ids)[:5])


def _safe_next(request, default='store:home'):
    from django.utils.http import url_has_allowed_host_and_scheme
    nxt = request.GET.get('next') or request.POST.get('next') or ''
    if nxt and url_has_allowed_host_and_scheme(nxt, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        return nxt
    return default


def login_view(request):
    if request.user.is_authenticated:
        return redirect('store:home')
    if request.method == 'POST':
        identifier = (request.POST.get('email') or request.POST.get('phone') or '').strip()
        password = request.POST.get('password', '')

        limit = SignInLimit(request, 'shop', identifier, per_person=8, per_address=30)
        if limit.blocked():
            messages.error(request, 'Too many failed attempts. Please try again in 15 minutes.')
            return render(request, 'store/login.html')

        user = None
        for candidate in _find_users_by_identifier(identifier):
            user = authenticate(request, username=candidate.username, password=password)
            if user:
                break
        if user:
            limit.right()
            login(request, user)
            return redirect(_safe_next(request))
        else:
            limit.wrong()
            messages.error(request, 'Invalid email or password.')
    return render(request, 'store/login.html')


def logout_view(request):
    if not _cross_site(request):        # a link or picture on another site can't sign you out
        logout(request)
    return redirect('store:home')


def forgot_password(request):
    if request.method == 'POST':
        email = request.POST.get('email', '').strip()

        if tries('forgot', email) >= 5 or tries('forgot-ip', client_ip(request)) >= 15:
            messages.error(request, 'Too many requests. Please try again in 15 minutes.')
            return render(request, 'store/forgot_password.html')
        add_try(900, 'forgot', email)
        add_try(900, 'forgot-ip', client_ip(request))

        # Always show the same message regardless of whether the account exists
        # — this prevents anyone from using this form to discover who has one.
        if email:
            user = next((u for u in _find_users_by_identifier(email) if u.email), None)
            if user:
                from django.contrib.auth.tokens import default_token_generator
                from django.utils.http import urlsafe_base64_encode
                from django.utils.encoding import force_bytes
                from .emails import send_password_reset_email

                uidb64 = urlsafe_base64_encode(force_bytes(user.pk))
                token = default_token_generator.make_token(user)
                reset_url = request.build_absolute_uri(
                    reverse('store:reset_password_confirm', args=[uidb64, token])
                )
                send_password_reset_email(user, reset_url)

        messages.success(request, "If an account exists with that email address, we've sent a password reset link.")
        return redirect('store:login')

    return render(request, 'store/forgot_password.html')


def reset_password_confirm(request, uidb64, token):
    from django.contrib.auth.tokens import default_token_generator
    from django.utils.http import urlsafe_base64_decode
    from django.utils.encoding import force_str

    try:
        uid = force_str(urlsafe_base64_decode(uidb64))
        user = User.objects.get(pk=uid)
    except (TypeError, ValueError, OverflowError, User.DoesNotExist):
        user = None

    token_valid = user is not None and default_token_generator.check_token(user, token)

    if not token_valid:
        return render(request, 'store/reset_password_confirm.html', {'token_valid': False})

    if request.method == 'POST':
        password = request.POST.get('password', '')
        confirm_password = request.POST.get('confirm_password', '')
        try:
            validate_password(password, user)
        except ValidationError as e:
            messages.error(request, ' '.join(e.messages))
            return render(request, 'store/reset_password_confirm.html', {'token_valid': True})
        if password != confirm_password:
            messages.error(request, 'Passwords do not match.')
            return render(request, 'store/reset_password_confirm.html', {'token_valid': True})

        user.set_password(password)
        user.save()
        if user.email:      # opening the link proves the email is theirs (see adapters.py)
            prove_email(user)
        messages.success(request, 'Your password has been reset. You can now sign in.')
        return redirect('store:login')

    return render(request, 'store/reset_password_confirm.html', {'token_valid': True})


def terms_page(request):
    from .models import TermsCondition
    terms = TermsCondition.objects.filter(is_active=True)
    return render(request, 'store/terms.html', {'terms': terms})


def privacy_page(request):
    from .models import PrivacyPolicy
    terms = PrivacyPolicy.objects.filter(is_active=True)
    return render(request, 'store/privacy.html', {'terms': terms})


def refund_page(request):
    from .models import RefundPolicy
    terms = RefundPolicy.objects.filter(is_active=True)
    return render(request, 'store/refund.html', {'terms': terms})


def shipping_page(request):
    from .models import ShippingPolicy
    terms = ShippingPolicy.objects.filter(is_active=True)
    return render(request, 'store/shipping.html', {'terms': terms})


def custom_order_policy_page(request):
    from .models import CustomOrderPolicy
    terms = CustomOrderPolicy.objects.filter(is_active=True)
    return render(request, 'store/custom_order_policy.html', {'terms': terms})


def product_disclaimer_page(request):
    from .models import ProductDisclaimer
    terms = ProductDisclaimer.objects.filter(is_active=True)
    return render(request, 'store/product_disclaimer.html', {'terms': terms})


def contact_page(request):
    from .models import ContactInfo
    info = ContactInfo.objects.first()
    return render(request, 'store/contact.html', {'info': info})


@login_required
def profile(request):
    user = request.user
    profile_obj, _ = UserProfile.objects.get_or_create(user=user)
    vals = {'full_name': user.get_full_name(), 'email': user.email, 'phone': normalize_phone(profile_obj.phone),
            'city': profile_obj.city, 'offers': not profile_obj.no_offers}
    errors = {}
    if request.method == 'POST':
        vals.update({k: request.POST[k].strip() for k in ('full_name', 'phone', 'city') if k in request.POST})
        phone = normalize_phone(vals['phone'])
        if not vals['full_name']:
            errors['full_name'] = 'Enter your name.'
        if phone != normalize_phone(profile_obj.phone):
            if len(phone) != 10 or phone[0] not in '6789':
                errors['phone'] = 'Enter a valid 10-digit mobile number.'
            elif (UserProfile.objects.filter(phone__endswith=phone).exclude(user=user).exists()
                    or User.objects.filter(username=phone).exclude(pk=user.pk).exists()):
                errors['phone'] = 'That mobile number is already used by another account.'
        if not user.email and 'email' in request.POST:      # accounts from before email was required
            vals['email'] = request.POST['email'].strip().lower()
            try:
                CheckoutForm.base_fields['email'].clean(vals['email'])
                if User.objects.filter(Q(email__iexact=vals['email']) | Q(username__iexact=vals['email'])).exclude(pk=user.pk).exists():
                    errors['email'] = 'That email is already used by another account.'
            except ValidationError as e:
                errors['email'] = e.messages[0]
        if 'has_offers' in request.POST:
            vals['offers'] = 'offers' in request.POST
        if not errors:
            first, _, rest = vals['full_name'].partition(' ')
            user.first_name, user.last_name, user.email = first[:150], rest.strip()[:150], vals['email']
            user.save(update_fields=['first_name', 'last_name', 'email'])
            profile_obj.phone, profile_obj.city, profile_obj.no_offers = phone, vals['city'][:100], not vals['offers']
            profile_obj.save()
            messages.success(request, 'Your profile has been updated.')
            return redirect('store:profile')

    expire_stale_unpaid_orders(request=request, user=user)
    orders = Order.confirmed_for(user)
    context = {
        'profile': profile_obj, 'vals': vals, 'errors': errors,
        **_account_counts(user),
        'address': user.saved_addresses.order_by('-is_default', '-pk').first(),
        'recent_orders': [order_history.describe(o) for o in orders.order_by('-created_at').prefetch_related('items__product', 'status_logs')[:3]],
    }
    return render(request, 'store/profile.html', context)


@login_required
@require_POST
def toggle_favorite(request, product_id):
    favorite = Favorite.objects.filter(user=request.user, product_id=product_id).first()
    if favorite:
        favorite.delete()
        is_favorited = False
    else:
        product = get_object_or_404(Product, pk=product_id, is_active=True)
        Favorite.objects.get_or_create(user=request.user, product=product)
        is_favorited = True

    favorite_count = Favorite.objects.filter(user=request.user).count()

    if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
        return JsonResponse({'success': True, 'is_favorited': is_favorited, 'favorite_count': favorite_count})
    return redirect(_safe_next_url(request, request.META.get('HTTP_REFERER')) or 'store:home')


@login_required
def my_favorites(request):
    favorites_qs = Favorite.objects.filter(user=request.user).select_related('product').prefetch_related('product__images')
    products = [f.product for f in favorites_qs if f.product and f.product.is_active]
    return render(request, 'store/my_favorites.html', {'products': products})


# ─── RAZORPAY WEBHOOK ────────────────────────────────────────────────────────
from django.views.decorators.csrf import csrf_exempt


@csrf_exempt
@require_POST
def razorpay_webhook(request):
    """Server-to-server payment confirmation, so a customer who pays and then
    closes the browser still gets their order confirmed. Configure in the
    Razorpay dashboard: URL https://<domain>/razorpay/webhook/, events
    payment.captured + order.paid, and set RAZORPAY_WEBHOOK_SECRET."""
    secret = getattr(settings, 'RAZORPAY_WEBHOOK_SECRET', '')
    if not secret:
        return JsonResponse({'ok': False}, status=503)
    sig = request.headers.get('X-Razorpay-Signature', '')
    try:
        body = request.body.decode('utf-8')
        import razorpay
        razorpay.Client(auth=(settings.RAZORPAY_KEY_ID, settings.RAZORPAY_KEY_SECRET)) \
            .utility.verify_webhook_signature(body, sig, secret)
    except Exception:
        return JsonResponse({'ok': False}, status=400)
    try:
        payload = json.loads(body)
        event = payload.get('event', '')
        if event in ('payment.captured', 'order.paid'):
            ent = payload.get('payload', {})
            pay = (ent.get('payment') or {}).get('entity', {})
            rp_order_id = pay.get('order_id') or (ent.get('order') or {}).get('entity', {}).get('id', '')
            order = Order.objects.filter(razorpay_order_id=rp_order_id).first() if rp_order_id else None
            if order and int(pay.get('amount', 0)) == int(round(float(order.total) * 100)):
                _mark_order_paid(order, payment_id=pay.get('id', ''))
    except Exception:
        logger.exception('Razorpay webhook processing failed')
    return JsonResponse({'ok': True})
