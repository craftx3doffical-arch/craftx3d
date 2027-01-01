import unicodedata
from decimal import Decimal, InvalidOperation

from django.db import models
from django.core.validators import MinValueValidator, MaxValueValidator
from django.contrib.auth.models import User
from django.utils.text import slugify
from django.utils import timezone
import uuid


def video_storage():
    """Cloudinary keeps videos apart from images: its default storage refuses them."""
    from django.conf import settings
    from django.core.files.storage import default_storage
    if getattr(settings, 'USE_CLOUDINARY', False):
        from cloudinary_storage.storage import VideoMediaCloudinaryStorage
        return VideoMediaCloudinaryStorage()
    return default_storage


class UserProfile(models.Model):
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='profile')
    phone = models.CharField(max_length=20, blank=True)
    is_blocked = models.BooleanField(default=False)
    no_offers = models.BooleanField(default=False, help_text='Asked to stop getting offer emails.')
    city = models.CharField(max_length=100, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.user.get_full_name() or self.user.username}"


class Category(models.Model):
    name = models.CharField(max_length=100)
    slug = models.SlugField(max_length=255, unique=True, blank=True)
    description = models.TextField(blank=True)
    display_order = models.IntegerField(default=0)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['display_order', 'name']
        verbose_name_plural = 'Categories'

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = slugify(self.name)[:250]
        super().save(*args, **kwargs)

    def __str__(self):
        return self.name


class CategoryImage(models.Model):
    category = models.ForeignKey(Category, on_delete=models.CASCADE, related_name='images')
    image = models.ImageField(upload_to='categories/')
    display_order = models.IntegerField(default=0)

    class Meta:
        ordering = ['display_order']


class PackagingType(models.Model):
    name = models.CharField(max_length=100)
    description = models.TextField(blank=True)
    price = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    image = models.ImageField(upload_to='packaging/', blank=True, null=True)
    is_active = models.BooleanField(default=True)
    display_order = models.IntegerField(default=0)

    class Meta:
        ordering = ['display_order']

    def __str__(self):
        return self.name


class ColorOption(models.Model):
    name = models.CharField(max_length=100)
    hex_code = models.CharField(max_length=7, default='#000000')
    is_active = models.BooleanField(default=True)

    def __str__(self):
        return self.name


CUSTOMIZATION_TYPE_CHOICES = [
    ('none', 'None — Normal Product'),
    ('photo', '📸 Photography Accessories'),
    ('miniature', '🧍 3D Miniatures'),
    ('field', '🧩 Field Customization'),
]


MODEL_NAME_LABELS = ('model name', 'model', 'model number', 'model no', 'model no.')


def model_name_of(spec_groups):
    """The value of the first "Model Name" row in the specifications, or ''."""
    for g in spec_groups if isinstance(spec_groups, list) else []:
        for row in (g.get('rows') or []) if isinstance(g, dict) else []:
            if isinstance(row, dict) and ' '.join(str(row.get('label', '')).split()).lower() in MODEL_NAME_LABELS:
                value = ' '.join(str(row.get('value', '')).split())
                if value:
                    return value[:200]
    return ''


def model_options(section):
    """The choices of a "Select the Model" setup that a customer can see: blank and repeated rows
    are left out, the same way the product page leaves them out."""
    out, seen = [], set()
    for o in (section.get('options') if isinstance(section, dict) else None) or []:
        text = ' '.join(str(o).split()) if isinstance(o, (str, int, float)) else ''
        if text and text.lower() not in seen:
            seen.add(text.lower())
            out.append(text)
    return out


# ─── "Letters" step: the customer types letters and pays a price for each one ────
LETTERS_MAX = 100        # most letters one box can ask for


def _letter_money(v):
    try:
        d = Decimal(str(v if v not in (None, '') else 0))
    except InvalidOperation:
        return Decimal(0)
    return d.quantize(Decimal('0.01')) if d.is_finite() and 0 <= d <= Decimal('99999') else Decimal(0)


def _letter_whole(v, default):
    try:
        return max(0, min(LETTERS_MAX, int(float(v))))
    except (TypeError, ValueError, OverflowError):
        return default


def letter_lines(section):
    """The letter boxes of a Letters step, with safe numbers: label, price for each letter,
    fewest and most letters, required, placeholder. Empty when the step is off."""
    if not isinstance(section, dict) or not section.get('enabled'):
        return []
    out = []
    for i, ln in enumerate(section.get('lines') or []):
        if not isinstance(ln, dict):
            continue
        most = _letter_whole(ln.get('max_letters'), 10) or 10
        least = min(_letter_whole(ln.get('min_letters'), 0), most)
        required = bool(ln.get('required'))
        out.append({
            'index': i,
            'label': ' '.join(str(ln.get('label') or '').split()) or f'Letters {i + 1}',
            'price': _letter_money(ln.get('price_per_letter')),
            'min': max(least, 1) if required else least,
            'max': most,
            'required': required,
            'placeholder': str(ln.get('placeholder') or ''),
        })
    return out


def letters_count(text):
    """Letters that are charged: everything except spaces. Vowel signs and accents
    (Tamil "ு", Hindi "ि", "é") belong to the letter before them, so they are not counted."""
    return sum(1 for ch in str(text or '') if not ch.isspace() and not unicodedata.category(ch).startswith('M'))


def letters_only_ok(text):
    """True when the text has only letters (any language, with their vowel signs), numbers and spaces."""
    return all(ch.isspace() or unicodedata.category(ch)[0] in 'LMN' for ch in str(text or ''))


def letters_charge(section, texts):
    """('add' or 'only', total ₹ for the letters typed) — `texts` is one string per box.
    'only' means the letters are the whole price; it falls back to 'add' when that would be ₹0."""
    total = Decimal(0)
    for ln in letter_lines(section):
        text = texts[ln['index']] if ln['index'] < len(texts) else ''
        total += ln['price'] * letters_count(text)
    mode = 'only' if isinstance(section, dict) and section.get('charge') == 'only' and total > 0 else 'add'
    return mode, total


def letters_price(cfg, texts, price):
    """`price` with the letters charge put on: added to it, or in place of it."""
    sec = ((cfg or {}).get('sections') or {}).get('letters') if isinstance(cfg, dict) else None
    if not isinstance(texts, list) or not letter_lines(sec):
        return price
    mode, cost = letters_charge(sec, [str(t) for t in texts])
    return cost if mode == 'only' else price + cost


class Product(models.Model):
    name = models.CharField(max_length=200)
    slug = models.SlugField(max_length=255, unique=True, blank=True)
    category = models.ForeignKey(Category, on_delete=models.SET_NULL, null=True, related_name='products')
    base_price = models.DecimalField(max_digits=10, decimal_places=2)
    compare_price = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True, help_text='MRP / strikethrough price')

    video = models.FileField(upload_to='product_videos/', storage=video_storage, blank=True, null=True, help_text='Optional short product video — plays in the gallery when tapped')

    # Parcel / packaging charge — a flat per-unit fee shown separately from
    # the product price (Amazon-style "+ ₹X packaging"), added into the
    # cart/order total as its own line rather than folded into the price.
    # "Mega Festival Deal" red badge + Amazon-style price block (on/off per product)
    show_mega_deal = models.BooleanField(default=False, help_text='Show the red deal badge and "-X% price / M.R.P." block on the product page')
    mega_deal_label = models.CharField(max_length=60, default='Mega Festival Deal', blank=True, help_text='Text on the red badge')

    # Sale countdown ("Sale ends in 05:46:08") — a real, fixed end time set by staff.
    show_sale_timer = models.BooleanField(default=False, help_text='Show a sale countdown on the product page until the end time')
    sale_timer_label = models.CharField(max_length=60, default='Sale ends in:', blank=True)
    sale_timer_ends_at = models.DateTimeField(null=True, blank=True, help_text='When the sale ends. The countdown hides itself after this time.')
    show_sale_stock = models.BooleanField(default=False, help_text='Show "Only N left at this price!" using the real stock count')
    sale_stock_text = models.CharField(max_length=120, default='Only {n} left at this price!', blank=True, help_text='Use {n} where the stock number should appear')

    show_parcel_charge = models.BooleanField(default=False, help_text='Charge a separate parcel/packaging fee for this product')
    parcel_charge_title = models.CharField(max_length=100, default='Parcel & Packaging Fee', blank=True, help_text='Label shown next to the fee, e.g. "Parcel & Packaging Fee"')
    parcel_charge_price = models.DecimalField(max_digits=8, decimal_places=2, default=0, blank=True, help_text='Flat fee per unit, e.g. 100.00')
    parcel_charge_free_label = models.CharField(max_length=100, default='Free Parcel & Packaging', blank=True, help_text='Badge text shown on the product page when the fee is off')

    customization_type = models.CharField(max_length=20, choices=CUSTOMIZATION_TYPE_CHOICES, default='none')
    description = models.TextField(blank=True)
    description_title = models.CharField(max_length=100, default='Product Description', blank=True)
    materials = models.TextField(blank=True)
    materials_title = models.CharField(max_length=100, default='Materials & Specifications', blank=True)
    dimensions = models.TextField(blank=True)
    production_info = models.TextField(blank=True)
    production_info_title = models.CharField(max_length=100, default='Production & Shipping', blank=True)

    # Extra custom info sections (title + content), same style as
    # Description/Materials/Production — shown only when both filled in.
    # Each can optionally include a photo (e.g. "How it's made" steps).
    extra_title_1 = models.CharField(max_length=100, blank=True)
    extra_content_1 = models.TextField(blank=True)
    extra_image_1 = models.ImageField(upload_to='product_extra/', blank=True, null=True)
    extra_title_2 = models.CharField(max_length=100, blank=True)
    extra_content_2 = models.TextField(blank=True)
    extra_image_2 = models.ImageField(upload_to='product_extra/', blank=True, null=True)
    extra_title_3 = models.CharField(max_length=100, blank=True)
    extra_content_3 = models.TextField(blank=True)
    extra_image_3 = models.ImageField(upload_to='product_extra/', blank=True, null=True)
    extra_title_4 = models.CharField(max_length=100, blank=True)
    extra_content_4 = models.TextField(blank=True)
    extra_image_4 = models.ImageField(upload_to='product_extra/', blank=True, null=True)
    extra_title_5 = models.CharField(max_length=100, blank=True)
    extra_content_5 = models.TextField(blank=True)
    extra_image_5 = models.ImageField(upload_to='product_extra/', blank=True, null=True)

    # Delivery settings
    show_standard_delivery = models.BooleanField(default=True)
    standard_delivery_title = models.CharField(max_length=100, default='Standard Delivery', blank=True)
    standard_delivery_days = models.IntegerField(default=7)
    show_express_delivery = models.BooleanField(default=True)
    express_delivery_title = models.CharField(max_length=100, default='Express Delivery', blank=True)
    express_delivery_days = models.IntegerField(default=3)
    show_production_time = models.BooleanField(default=False, help_text='Show a separate Production Time card on the product page')
    production_time_title = models.CharField(max_length=100, default='Production Time', blank=True)
    production_time_days = models.IntegerField(default=2)
    show_free_delivery = models.BooleanField(default=False)
    free_delivery_above = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    show_cod = models.BooleanField(default=False)
    cod_price = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    show_delivery_estimate = models.BooleanField(default=False, help_text='Show "Order today — estimated delivery: [date range]" on the product page')

    # Feature tick list (e.g. "3D-printed to order", "Eco-friendly material")
    show_feature_ticks = models.BooleanField(default=False)
    feature_tick_1 = models.CharField(max_length=150, blank=True, default='3D-printed to order in premium PLA')
    feature_tick_2 = models.CharField(max_length=150, blank=True, default='Eco-friendly, plant-based material')
    feature_tick_3 = models.CharField(max_length=150, blank=True, default='Designed & handcrafted in India')

    # Short intro paragraph shown directly on the page (separate from the
    # full Description accordion tab)
    show_short_description = models.BooleanField(default=False)
    short_description = models.TextField(blank=True, help_text='A short intro paragraph shown directly on the page, above the accordion tabs')

    # Trust badges row (Free shipping / COD / Returns / Material, etc.) —
    # leave any text field blank to hide that one slot.
    show_trust_badges = models.BooleanField(default=False)
    trust_badge_1 = models.CharField(max_length=100, blank=True, default='Free shipping PAN India')
    trust_badge_2 = models.CharField(max_length=100, blank=True, default='Cash on Delivery')
    trust_badge_3 = models.CharField(max_length=100, blank=True, default='Easy 7-day returns')
    trust_badge_4 = models.CharField(max_length=100, blank=True, default='')

    # Materials/specs details table
    show_materials_table = models.BooleanField(default=False)
    materials_table_rows = models.JSONField(default=list, blank=True, help_text='List of {label, value} rows, freely add/edit/delete from the product form')

    # "About Our Craft" callout block
    show_about_craft = models.BooleanField(default=False)
    about_craft_title = models.CharField(max_length=100, blank=True, default='About Our Craft')
    about_craft_text = models.TextField(blank=True)
    
    # Stock
    stock = models.IntegerField(default=100)
    track_inventory = models.BooleanField(default=True, help_text='Turn off for made-to-order items with no fixed stock count — always shown as available.')
    low_stock_threshold = models.IntegerField(default=10)
    search_keywords = models.CharField(max_length=300, blank=True, help_text='Extra words customers may search for, separated by commas. Not shown on the page.')
    estimated_weight_g = models.PositiveIntegerField(null=True, blank=True, help_text='Finished piece in grams. Shown as "Estimated weight: about 120 g". Empty hides it.')
    max_order_quantity = models.PositiveIntegerField(default=10, help_text='Most units one customer can order at a time (per order / in the cart). 0 = no limit.')
    
    # Flags
    is_active = models.BooleanField(default=True)
    is_featured = models.BooleanField(default=False)
    is_bestseller = models.BooleanField(default=False, help_text='Shows in the "Bestsellers" nav link/page')
    photo_upload_enabled = models.BooleanField(default=False)
    
    # Customization JSON data (stores all complex customization fields)
    customization_data = models.JSONField(default=dict, blank=True)
    
    # Section order for customization display
    section_order = models.JSONField(default=list, blank=True)
    
    # Packaging
    available_packaging = models.ManyToManyField(PackagingType, blank=True)

    # ── Product page info blocks (Manage → Products → Edit). Each has its own
    #    title and a Live / Hidden switch. ───────────────────────────────────
    show_highlights = models.BooleanField(default=False)
    highlights_title = models.CharField(max_length=100, default='Product highlights', blank=True)
    highlights_subtitle = models.CharField(max_length=150, default='Key product attributes and feature details', blank=True)
    highlights = models.JSONField(default=list, blank=True, help_text='List of {icon, text}')

    all_details_title = models.CharField(max_length=100, default='All details', blank=True)
    show_showcase = models.BooleanField(default=False)
    showcase_title = models.CharField(max_length=60, default='Showcase', blank=True)
    show_specs = models.BooleanField(default=False)
    specs_title = models.CharField(max_length=60, default='Specifications', blank=True)
    spec_groups = models.JSONField(default=list, blank=True, help_text='List of {title, rows: [{label, value}]}')
    model_name = models.CharField(max_length=200, blank=True, db_index=True, editable=False,
                                  help_text='Copied from the "Model Name" row of the specifications when saved, for search.')
    show_manufacturer = models.BooleanField(default=False)
    manufacturer_title = models.CharField(max_length=60, default='Manufacturer info', blank=True)
    manufacturer_rows = models.JSONField(default=list, blank=True, help_text='List of {label, value}')

    show_know = models.BooleanField(default=False)
    know_title = models.CharField(max_length=100, default='Know before you buy', blank=True)
    know_points = models.JSONField(default=list, blank=True, help_text='List of {title, text}')
    know_note = models.CharField(max_length=150, blank=True, default='', help_text='Small line under the points')

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']

    def save(self, *args, **kwargs):
        if not self.slug:
            base_slug = slugify(self.name)[:240] or 'product'
            slug = base_slug
            counter = 1
            while Product.objects.filter(slug=slug).exclude(pk=self.pk).exists():
                slug = f"{base_slug}-{counter}"
                counter += 1
            self.slug = slug
        self.model_name = model_name_of(self.spec_groups)
        fields = kwargs.get('update_fields')
        if fields is not None and 'spec_groups' in fields and 'model_name' not in fields:
            kwargs['update_fields'] = list(fields) + ['model_name']
        super().save(*args, **kwargs)

    def __str__(self):
        return self.name

    @property
    def weight_text(self):
        """'120 g' or '1.25 kg', for the product page; '' when no weight is set."""
        g = self.estimated_weight_g
        if not g:
            return ''
        return f'{g:,} g' if g < 1000 else (f'{g / 1000:.2f}'.rstrip('0').rstrip('.') + ' kg')

    @property
    def extra_off(self):
        """The live deal block giving this product an extra % off, or None."""
        from .deals import extra_off_for
        return extra_off_for(self.pk)

    @property
    def deal_price(self):
        """Selling price after a live deal's extra % off, or None."""
        d = self.extra_off
        if not d:
            return None
        from .deals import apply_extra_off
        return apply_extra_off(self.base_price, d['percent'])

    @property
    def is_deal(self):
        """Priced below M.R.P. now, or has a live deal block's extra % off."""
        return bool((self.compare_price and self.compare_price > self.base_price) or self.extra_off)

    @property
    def discount_percent(self):
        if self.compare_price and self.compare_price > self.base_price:
            return round(((self.compare_price - self.base_price) / self.compare_price) * 100)
        return 0

    @property
    def is_new(self):
        """True for products added in the last 30 days — drives the '✦ New' chip."""
        from django.utils import timezone
        from datetime import timedelta
        return self.created_at >= timezone.now() - timedelta(days=30)

    # ── Product page info blocks ────────────────────────────────────────────
    @property
    def live_highlights(self):
        return [h for h in (self.highlights or []) if h.get('text')] if self.show_highlights else []

    @property
    def live_know_points(self):
        return [k for k in (self.know_points or []) if k.get('title') or k.get('text')] if self.show_know else []

    @property
    def detail_tabs(self):
        """The tabs under "All details" that are live and have something in them."""
        tabs = []
        if self.show_showcase:
            items = list(self.showcase.all())
            if items:
                tabs.append({'key': 'showcase', 'title': self.showcase_title or 'Showcase', 'items': items})
        if self.show_specs:
            groups = [g for g in (self.spec_groups or []) if g.get('rows')]
            if groups:
                tabs.append({'key': 'specs', 'title': self.specs_title or 'Specifications', 'groups': groups})
        if self.show_manufacturer and self.manufacturer_rows:
            tabs.append({'key': 'maker', 'title': self.manufacturer_title or 'Manufacturer info', 'rows': self.manufacturer_rows})
        return tabs

    @property
    def extra_info_sections(self):
        """Returns the extra custom info sections that have both a title and
        content filled in, as a list of {'title', 'content', 'image'} dicts."""
        sections = []
        for i in range(1, 6):
            title = getattr(self, f'extra_title_{i}', '').strip()
            content = getattr(self, f'extra_content_{i}', '').strip()
            image = getattr(self, f'extra_image_{i}', None)
            if title and content:
                sections.append({'title': title, 'content': content, 'image': image})
        return sections

    @property
    def delivery_estimate_dates(self):
        """(start_date, end_date) for 'Order today — estimated delivery: ...',
        computed from this product's express/standard delivery day settings."""
        from datetime import timedelta
        from django.utils import timezone
        today = timezone.localdate()
        low = self.express_delivery_days if self.show_express_delivery else self.standard_delivery_days
        high = self.standard_delivery_days
        if high < low:
            low, high = high, low
        return today + timedelta(days=low), today + timedelta(days=high)

    @property
    def sale_timer_active(self):
        from django.utils import timezone
        return bool(self.show_sale_timer and self.sale_timer_ends_at and self.sale_timer_ends_at > timezone.now())

    @property
    def sale_stock_message(self):
        if not (self.show_sale_stock and self.track_inventory and self.stock > 0):
            return ''
        text = (self.sale_stock_text or 'Only {n} left at this price!')
        return text.replace('{n}', str(self.stock))

    @property
    def video_src(self):
        """Address to play. Cloudinary names have no ending; asking for .mp4 makes it
        convert formats some phones can't play (such as iPhone .mov)."""
        url = self.video.url if self.video else ''
        if '/video/upload/' in url and '.' not in url.rsplit('/', 1)[-1]:
            url += '.mp4'
        return url

    @property
    def is_in_stock(self):
        """True if this product can be ordered right now. Products with
        inventory tracking turned off are always considered in stock —
        useful for made-to-order items with no fixed stock count."""
        if not self.track_inventory:
            return True
        return self.stock > 0

    @property
    def available_stock(self):
        """Effective stock count for quantity limits. A very high number
        when tracking is off, so quantity selectors/limits don't
        artificially cap made-to-order items."""
        if not self.track_inventory:
            return 999999
        return self.stock

    @property
    def max_per_order(self):
        """Most units a single customer may order at once: the admin's
        per-order limit, further capped by the real stock when tracked."""
        limit = self.max_order_quantity or 0
        if self.track_inventory:
            limit = min(limit, self.stock) if limit else self.stock
        return max(limit, 0) if (limit or self.track_inventory) else 99

    @property
    def main_image(self):
        img = self.images.filter(is_main=True).first()
        if not img:
            img = self.images.first()
        return img


class ProductImage(models.Model):
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name='images')
    image = models.ImageField(upload_to='products/')
    is_main = models.BooleanField(default=False)
    display_order = models.IntegerField(default=0)

    class Meta:
        ordering = ['-is_main', 'display_order']


HIGHLIGHT_ICONS = [
    ('star', 'Star'), ('check-circle', 'Tick'), ('leaf', 'Eco / plant'), ('ruler', 'Size'), ('layers', 'Material'),
    ('palette', 'Colour'), ('sun', 'Light'), ('plug', 'Power'), ('droplet', 'Water'), ('shield', 'Strong / safe'),
    ('feather', 'Lightweight'), ('gift', 'Gift'), ('home', 'Home'), ('tool', 'Made / tools'), ('box', 'In the box'),
    ('truck', 'Delivery'), ('clock', 'Time'), ('heart', 'Care'), ('sparkle', 'Special'), ('award', 'Quality'),
]


class ProductShowcase(models.Model):
    """A big photo with a heading, shown in the product page's "All details → Showcase" tab."""
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name='showcase')
    image = models.ImageField(upload_to='product_showcase/')
    title = models.CharField(max_length=120, blank=True)
    subtitle = models.CharField(max_length=200, blank=True)
    display_order = models.IntegerField(default=0)

    class Meta:
        ordering = ['display_order', 'pk']

    def __str__(self):
        return self.title or f'Showcase photo {self.pk}'


class ProductFAQ(models.Model):
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name='faqs')
    question = models.CharField(max_length=300)
    answer = models.TextField()
    display_order = models.IntegerField(default=0)

    class Meta:
        ordering = ['display_order']


class SizeOption(models.Model):
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name='sizes')
    label = models.CharField(max_length=50)
    extra_price = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    display_order = models.IntegerField(default=0)

    class Meta:
        ordering = ['display_order']


class PackSizeOption(models.Model):
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name='pack_sizes')
    label = models.CharField(max_length=100)
    price = models.DecimalField(max_digits=10, decimal_places=2)
    min_qty = models.IntegerField(default=1)
    display_order = models.IntegerField(default=0)

    class Meta:
        ordering = ['display_order']


class Favorite(models.Model):
    """A customer's saved/wishlisted product — the heart icon on product
    cards and the product detail page."""
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='favorites')
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name='favorited_by')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('user', 'product')
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.user} ♥ {self.product}"


class Review(models.Model):
    STATUS_PENDING = 'pending'
    STATUS_APPROVED = 'approved'
    STATUS_REJECTED = 'rejected'
    STATUS_CHOICES = [
        (STATUS_PENDING, 'Pending'),
        (STATUS_APPROVED, 'Approved'),
        (STATUS_REJECTED, 'Rejected'),
    ]

    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name='reviews', null=True, blank=True)
    user = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='reviews')
    reviewer_name = models.CharField(max_length=100)
    rating = models.IntegerField(choices=[(i, i) for i in range(1, 6)])
    title = models.CharField(max_length=200)
    body = models.TextField()
    photo = models.ImageField(upload_to='reviews/', blank=True, null=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_PENDING)
    staff_reply = models.TextField(blank=True)
    featured_on_home = models.BooleanField(default=False, help_text='Hand-picked by staff to show in the "What Customers Say" section on the home page.')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.reviewer_name} - {self.rating}★"


class ReviewHelpful(models.Model):
    """One shopper marking one review as helpful ("7 people found this helpful")."""
    review = models.ForeignKey(Review, on_delete=models.CASCADE, related_name='helpful_votes')
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='helpful_votes')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['review', 'user'], name='one_helpful_vote_per_user')]

    def __str__(self):
        return f"{self.user} found review {self.review_id} helpful"


class Coupon(models.Model):
    DISCOUNT_PERCENT = 'percent'
    DISCOUNT_FLAT = 'flat'
    DISCOUNT_TYPE_CHOICES = [
        (DISCOUNT_PERCENT, 'Percentage (%)'),
        (DISCOUNT_FLAT, 'Flat Amount (₹)'),
    ]

    code = models.CharField(max_length=50, unique=True)
    discount_type = models.CharField(max_length=10, choices=DISCOUNT_TYPE_CHOICES)
    discount_value = models.DecimalField(max_digits=10, decimal_places=2)
    min_order_value = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    max_uses = models.IntegerField(default=0)
    used_count = models.IntegerField(default=0)
    valid_from = models.DateTimeField(null=True, blank=True)
    valid_until = models.DateTimeField(null=True, blank=True)
    is_active = models.BooleanField(default=True)
    is_secret = models.BooleanField(
        default=False,
        help_text='Secret coupons work when typed but never appear in any public listing or suggestion UI.',
    )
    description = models.TextField(blank=True)
    # A boost offer: the discount counts only on this product's lines.
    product = models.ForeignKey('Product', on_delete=models.CASCADE, null=True, blank=True, related_name='offer_coupons')
    once_per_customer = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.code

    def base_for(self, items):
        """The part of the cart this coupon counts on: one product's lines, or all of it."""
        return sum((i.total_price for i in items if not self.product_id or i.product_id == self.product_id), Decimal('0'))

    def discount_for(self, items):
        """What this coupon takes off these cart lines now (0 when it does not apply)."""
        base = self.base_for(items)
        if base <= 0 or not self.is_valid()[0] or base < self.min_order_value:
            return Decimal('0')
        return min(Decimal(self.get_discount_amount(base)), base).quantize(Decimal('0.01'))

    def used_by(self, user):
        """True when this is a once-per-customer code and this customer has paid with it."""
        if not self.once_per_customer or not user or not user.pk:
            return False
        return Order.objects.filter(user=user, coupon_code=self.code, payment_status='paid').exclude(status='cancelled').exists()

    def price_after(self, price):
        """One item's price after this coupon (for showing the offer)."""
        price = Decimal(price)
        return max(price - min(Decimal(self.get_discount_amount(price)), price), Decimal('0')).quantize(Decimal('0.01'))

    def is_valid(self):
        from django.utils import timezone
        now = timezone.now()
        if not self.is_active:
            return False, "Coupon is not active"
        if self.valid_from and now < self.valid_from:
            return False, "Coupon is not yet valid"
        if self.valid_until and now > self.valid_until:
            return False, "Coupon has expired"
        if self.max_uses > 0 and self.used_count >= self.max_uses:
            return False, "Coupon usage limit reached"
        return True, "Valid"

    def get_discount_amount(self, subtotal):
        if self.discount_type == self.DISCOUNT_PERCENT:
            return (subtotal * self.discount_value) / 100
        return min(self.discount_value, subtotal)



INDIAN_STATES = [
    'Andhra Pradesh','Arunachal Pradesh','Assam','Bihar','Chhattisgarh','Goa',
    'Gujarat','Haryana','Himachal Pradesh','Jharkhand','Karnataka','Kerala',
    'Madhya Pradesh','Maharashtra','Manipur','Meghalaya','Mizoram','Nagaland',
    'Odisha','Punjab','Rajasthan','Sikkim','Tamil Nadu','Telangana','Tripura',
    'Uttar Pradesh','Uttarakhand','West Bengal',
    'Andaman and Nicobar Islands','Chandigarh',
    'Dadra and Nagar Haveli and Daman and Diu','Delhi',
    'Jammu and Kashmir','Ladakh','Lakshadweep','Puducherry',
]


class SavedAddress(models.Model):
    """Customer's saved delivery address — supports multiple addresses per user."""
    user          = models.ForeignKey(User, on_delete=models.CASCADE, related_name='saved_addresses')
    full_name     = models.CharField(max_length=120)
    phone         = models.CharField(max_length=15)
    alternate_phone = models.CharField(max_length=15, blank=True)
    address_line1 = models.CharField(max_length=250, verbose_name='Flat / House no. / Building')
    address_line2 = models.CharField(max_length=250, blank=True, verbose_name='Area / Street / Village')
    landmark      = models.CharField(max_length=200, blank=True)
    city          = models.CharField(max_length=100)
    state         = models.CharField(max_length=100)
    pincode       = models.CharField(max_length=10)
    is_default    = models.BooleanField(default=False)
    created_at    = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-is_default', '-created_at']

    def __str__(self):
        return f'{self.full_name} — {self.city} {self.pincode}'

    def save(self, *args, **kwargs):
        if self.is_default:
            SavedAddress.objects.filter(user=self.user, is_default=True).exclude(pk=self.pk).update(is_default=False)
        super().save(*args, **kwargs)

    @property
    def combined_address(self):
        parts = [self.address_line1]
        if self.address_line2:
            parts.append(self.address_line2)
        if self.landmark:
            parts.append(f'Near {self.landmark}')
        return ', '.join(parts)

class Cart(models.Model):
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='cart', null=True, blank=True)
    session_key = models.CharField(max_length=40, null=True, blank=True)
    coupon = models.ForeignKey(Coupon, on_delete=models.SET_NULL, null=True, blank=True)
    gift_wrap = models.BooleanField(default=False)
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"Cart - {self.user or self.session_key}"

    @property
    def subtotal(self):
        return sum(item.total_price for item in self.items.all())

    @property
    def parcel_charge_total(self):
        """Sum of every item's parcel/packaging fee — shown as its own
        line in the cart/checkout/invoice, same pattern as gift wrap."""
        return sum(item.parcel_charge_total for item in self.items.all())

    @property
    def gift_wrap_price(self):
        try:
            settings = StoreSettings.objects.first()
            if settings and self.gift_wrap:
                return settings.gift_wrap_price
        except:
            pass
        return 99

    @property
    def discount_amount(self):
        if self.coupon:
            return self.coupon.discount_for(list(self.items.all()))
        return 0

    @property
    def coupon_waits(self):
        """A product offer whose product is not in the cart yet."""
        return bool(self.coupon and self.coupon.product_id and not self.coupon.base_for(list(self.items.all())))

    @property
    def total(self):
        t = self.subtotal - self.discount_amount + self.parcel_charge_total
        if self.gift_wrap:
            t += self.gift_wrap_price
        return max(t, 0)

    @property
    def total_savings(self):
        """What the customer saves on M.R.P. plus the coupon."""
        off_mrp = sum((i.mrp - i.unit_price) * i.quantity for i in self.items.all() if i.mrp)
        return off_mrp + self.discount_amount

    @property
    def item_count(self):
        return self.items.count()


class CartItemManager(models.Manager):
    """Default manager: hides 'Buy Now' items so they never show up in the
    cart, the cart badge or the cart drawer. Use CartItem.all_items to reach them."""
    def get_queryset(self):
        return super().get_queryset().filter(buy_now=False)


class CartItem(models.Model):
    # A 'Buy Now' purchase lives here too (so photos/customization reuse the
    # normal add flow) but is flagged and kept out of the real cart.
    buy_now = models.BooleanField(default=False)
    objects = CartItemManager()
    all_items = models.Manager()
    cart = models.ForeignKey(Cart, on_delete=models.CASCADE, related_name='items')
    product = models.ForeignKey(Product, on_delete=models.CASCADE)
    quantity = models.IntegerField(default=1)
    customization_data = models.JSONField(default=dict, blank=True)
    unit_price = models.DecimalField(max_digits=10, decimal_places=2)
    selected_size = models.CharField(max_length=50, blank=True)
    selected_pack = models.CharField(max_length=100, blank=True)
    selected_packaging = models.ForeignKey(PackagingType, on_delete=models.SET_NULL, null=True, blank=True)
    # Snapshot of the product's parcel/packaging fee at the time it was added
    # to the cart, so a later price change in the manage portal doesn't
    # silently change what's sitting in someone's cart.
    parcel_charge = models.DecimalField(max_digits=8, decimal_places=2, default=0)
    # Extra % off from a live deal block. unit_price already has it taken off;
    # deal_saving is the per-unit amount, so it can be put back if the deal ends.
    deal_section = models.ForeignKey('DealSection', on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    deal_percent = models.PositiveSmallIntegerField(default=0)
    deal_saving = models.DecimalField(max_digits=10, decimal_places=2, default=0)

    def __str__(self):
        return f"{self.product.name} x{self.quantity}"

    @property
    def price_before_deal(self):
        return self.unit_price + self.deal_saving

    @property
    def mrp(self):
        """M.R.P. to strike through, or None when it isn't above the price paid.
        A size with its own fixed price uses its own M.R.P. (same as the product page)."""
        mrp = self.product.compare_price
        cfg = self.product.customization_data
        sec = (cfg.get('sections') or {}).get('size_options') if isinstance(cfg, dict) else None
        if isinstance(sec, dict) and sec.get('enabled'):
            picked = ((self.customization_data or {}).get('choices') or {}).get(sec.get('title') or 'Size')
            for sz in sec.get('sizes') or []:
                if picked and sz.get('label') == picked:
                    try:
                        if Decimal(str(sz.get('price') or 0)) > 0:
                            mrp = Decimal(str(sz.get('compare_price') or 0))
                    except InvalidOperation:
                        mrp = None
                    break
        texts = (self.customization_data or {}).get('letters')
        letters = (cfg.get('sections') or {}).get('letters') if isinstance(cfg, dict) else None
        if isinstance(texts, list) and letter_lines(letters):
            mode, cost = letters_charge(letters, [str(t) for t in texts])
            if mode == 'only':
                return None          # letters are the whole price: there is no M.R.P. to compare
            if mrp:
                mrp += cost          # same as the product page
        return mrp if mrp and mrp > self.unit_price else None

    @property
    def off_percent(self):
        return round((self.mrp - self.unit_price) / self.mrp * 100) if self.mrp else 0

    @property
    def total_price(self):
        packaging_price = self.selected_packaging.price if self.selected_packaging else 0
        return (self.unit_price + packaging_price) * self.quantity

    @property
    def parcel_charge_total(self):
        return self.parcel_charge * self.quantity


ORDER_STATUS_CHOICES = [
    ('awaiting_payment', 'Awaiting Payment'),
    ('pending', 'Pending'),
    ('printing', 'Printing'),
    ('shipped', 'Shipped'),
    ('delivered', 'Delivered'),
    ('cancelled', 'Cancelled'),
]

PAYMENT_METHOD_CHOICES = [
    ('online', 'Online Payment'),
]


class Order(models.Model):
    order_id = models.CharField(max_length=20, unique=True, blank=True)
    user = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='orders')
    
    # Contact
    full_name = models.CharField(max_length=200)
    phone = models.CharField(max_length=20)
    alternate_phone = models.CharField(max_length=20, blank=True)
    email = models.EmailField()
    
    # Address
    address = models.TextField()
    city = models.CharField(max_length=100)
    state = models.CharField(max_length=100)
    pincode = models.CharField(max_length=10)
    
    # Order details
    status = models.CharField(max_length=20, choices=ORDER_STATUS_CHOICES, default='awaiting_payment')
    payment_method = models.CharField(max_length=20, choices=PAYMENT_METHOD_CHOICES, default='online')

    # Online payment (Razorpay) tracking
    PAYMENT_STATUS_CHOICES = [
        ('pending', 'Pending'),
        ('paid', 'Paid'),
        ('failed', 'Failed'),
        ('refunded', 'Refunded'),
    ]
    payment_status = models.CharField(max_length=20, choices=PAYMENT_STATUS_CHOICES, default='pending')
    # Why the money never came, saved when an unpaid order is cancelled (empty for older ones)
    PAY_STOP_CHOICES = [
        ('closed', 'Cancelled by customer'),
        ('failed', 'Payment failed'),
        ('timeout', 'Left without paying'),
        ('setup', 'Payment could not start'),
    ]
    pay_stop = models.CharField(max_length=10, choices=PAY_STOP_CHOICES, blank=True)
    pay_stop_at = models.DateTimeField(null=True, blank=True)
    pay_stop_note = models.CharField(max_length=250, blank=True)       # the bank's own words, from Razorpay
    pay_stop_method = models.CharField(max_length=20, blank=True)      # upi, card, netbanking...
    is_buy_now = models.BooleanField(default=False)   # placed via 'Buy Now' (not from the cart)
    razorpay_order_id = models.CharField(max_length=100, blank=True)
    razorpay_payment_id = models.CharField(max_length=100, blank=True)
    razorpay_signature = models.CharField(max_length=255, blank=True)
    
    # Pricing
    subtotal = models.DecimalField(max_digits=10, decimal_places=2)
    discount_amount = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    gift_wrap = models.BooleanField(default=False)
    gift_wrap_price = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    parcel_charge_total = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    total = models.DecimalField(max_digits=10, decimal_places=2)
    
    # Coupon
    coupon_code = models.CharField(max_length=50, blank=True)
    
    # Notes
    notes = models.TextField(blank=True)
    staff_note = models.TextField(blank=True)
    
    # Tracking
    tracking_number = models.CharField(max_length=100, blank=True)
    courier = models.CharField(max_length=100, blank=True)
    
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    delivered_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']

    # The money arrived (a refund means it arrived first).
    CONFIRMED_PAYMENTS = ('paid', 'refunded')

    @property
    def is_confirmed(self):
        return self.payment_status in self.CONFIRMED_PAYMENTS

    @property
    def pay_stop_label(self):
        return self.get_pay_stop_display() if self.pay_stop else 'Not paid'

    @property
    def pay_stop_text(self):
        """One sentence on why the payment stopped."""
        how = {'upi': ' by UPI', 'card': ' by card', 'netbanking': ' by net banking', 'wallet': ' by wallet', 'emi': ' by EMI'}.get(self.pay_stop_method, '')
        return {'closed': f'The customer started to pay{how}, then cancelled.' if how else 'The customer closed the payment window before paying.',
                'failed': f'The customer tried to pay{how}, but the payment did not go through.',
                'timeout': 'The customer left the payment page and did not finish in time.',
                'setup': 'Your store could not start the payment. Check your Razorpay connection.',
                }.get(self.pay_stop, 'This was saved before reasons were recorded.')

    @classmethod
    def confirmed_for(cls, user):
        """The customer's real orders: only those whose payment is confirmed."""
        return cls.objects.filter(user=user, payment_status__in=cls.CONFIRMED_PAYMENTS)

    def save(self, *args, **kwargs):
        if not self.order_id:
            import secrets
            while True:
                candidate = f"CX{secrets.randbelow(90000000) + 10000000}"
                if not Order.objects.filter(order_id=candidate).exists():
                    self.order_id = candidate
                    break
        super().save(*args, **kwargs)

    def restore_stock(self):
        """Add each ordered item's quantity back to product stock. Used when
        an order is cancelled or when online payment fails/expires, so stock
        reserved at order-creation time isn't lost. Skipped for products with
        inventory tracking off, since their stock was never decremented."""
        from django.db.models import F
        for item in self.items.all():
            if item.product_id and item.product.track_inventory:
                Product.objects.filter(pk=item.product_id).update(stock=F('stock') + item.quantity)

    def take_stock(self):
        """Take the items out of stock again (an order re-opened after a cancel)."""
        from django.db.models import F
        for item in self.items.all():
            if item.product_id and item.product.track_inventory:
                Product.objects.filter(pk=item.product_id).update(stock=F('stock') - item.quantity)

    def timeline(self):
        """When each stage happened: [{status, label, at, by, note}], oldest first.
        Orders from before the history existed get 'Order placed' (and 'Delivered')
        from their own dates."""
        logs = list(self.status_logs.all())
        rows = [{'status': 'placed', 'label': 'Order placed' if self.is_confirmed else 'Checkout started', 'at': self.created_at, 'by': '', 'note': ''}]
        for l in logs:
            rows.append({'status': l.status, 'label': l.get_status_display(), 'at': l.changed_at, 'by': l.changed_by, 'note': l.note})
        if self.status == 'delivered' and self.delivered_at and not any(r['status'] == 'delivered' for r in rows):
            rows.append({'status': 'delivered', 'label': 'Delivered', 'at': self.delivered_at, 'by': '', 'note': ''})
        return rows

    def stage_times(self):
        """Latest time the order reached each status: {'pending': dt, 'printing': dt, ...}."""
        out = {'placed': self.created_at}
        for r in self.timeline():
            out[r['status']] = r['at']
        return out

    def __str__(self):
        return f"Order #{self.order_id}"


class OrderStatusLog(models.Model):
    """One row each time Seller Hub moves an order to a new status."""
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name='status_logs')
    status = models.CharField(max_length=20, choices=ORDER_STATUS_CHOICES)
    changed_at = models.DateTimeField(auto_now_add=True)
    changed_by = models.CharField(max_length=200, blank=True)
    note = models.CharField(max_length=300, blank=True)

    class Meta:
        ordering = ['changed_at', 'id']

    def __str__(self):
        return f"{self.order.order_id} → {self.status}"


class OrderItem(models.Model):
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name='items')
    product = models.ForeignKey(Product, on_delete=models.SET_NULL, null=True)
    product_name = models.CharField(max_length=200)
    quantity = models.IntegerField(default=1)
    unit_price = models.DecimalField(max_digits=10, decimal_places=2)
    # Snapshot of the per-unit parcel/packaging fee at order time — shown
    # as its own line on invoices, same as unit_price is snapshotted.
    parcel_charge = models.DecimalField(max_digits=8, decimal_places=2, default=0)
    # Snapshot of a deal block's extra % off (unit_price already includes it).
    deal_title = models.CharField(max_length=80, blank=True)
    deal_percent = models.PositiveSmallIntegerField(default=0)
    deal_saving = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    customization_data = models.JSONField(default=dict, blank=True)
    
    # For uploaded images in customization
    uploaded_images = models.JSONField(default=list, blank=True)
    
    @property
    def total_price(self):
        return self.unit_price * self.quantity

    @property
    def parcel_charge_total(self):
        return self.parcel_charge * self.quantity


class OrderItemImage(models.Model):
    order_item = models.ForeignKey(OrderItem, on_delete=models.CASCADE, related_name='images')
    image = models.ImageField(upload_to='order_items/')
    slot_label = models.CharField(max_length=100, blank=True)
    uploaded_at = models.DateTimeField(auto_now_add=True)


class HelpFAQ(models.Model):
    question = models.CharField(max_length=300)
    answer = models.TextField()
    display_order = models.IntegerField(default=0)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['display_order']

    def __str__(self):
        return self.question


class TermsCondition(models.Model):
    """A single editable Terms & Conditions section, shown to customers at
    signup and on the /terms page, and managed from the staff portal."""
    title = models.CharField(max_length=300)
    content = models.TextField()
    display_order = models.IntegerField(default=0)
    is_active = models.BooleanField(default=True)
    updated_at = models.DateTimeField(auto_now=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['display_order', 'id']

    def __str__(self):
        return self.title


class PrivacyPolicy(models.Model):
    """A single editable Privacy Policy section, shown on the /privacy page
    and managed from the staff portal. Separate table from TermsCondition."""
    title = models.CharField(max_length=300)
    content = models.TextField()
    display_order = models.IntegerField(default=0)
    is_active = models.BooleanField(default=True)
    updated_at = models.DateTimeField(auto_now=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['display_order', 'id']
        verbose_name_plural = 'Privacy Policy Sections'

    def __str__(self):
        return self.title


class RefundPolicy(models.Model):
    """A single editable Refund Policy section, shown on the /refund-policy
    page and managed from the staff portal. Separate table from the others."""
    title = models.CharField(max_length=300)
    content = models.TextField()
    display_order = models.IntegerField(default=0)
    is_active = models.BooleanField(default=True)
    updated_at = models.DateTimeField(auto_now=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['display_order', 'id']
        verbose_name_plural = 'Refund Policy Sections'

    def __str__(self):
        return self.title


class ShippingPolicy(models.Model):
    """A single editable Shipping Policy section, shown on the
    /shipping-policy page and managed from the staff portal."""
    title = models.CharField(max_length=300)
    content = models.TextField()
    display_order = models.IntegerField(default=0)
    is_active = models.BooleanField(default=True)
    updated_at = models.DateTimeField(auto_now=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['display_order', 'id']
        verbose_name_plural = 'Shipping Policy Sections'


class CustomOrderPolicy(models.Model):
    """A single editable Custom Order Policy section, shown on the
    /custom-order-policy page and managed from the staff portal."""
    title = models.CharField(max_length=300)
    content = models.TextField()
    display_order = models.IntegerField(default=0)
    is_active = models.BooleanField(default=True)
    updated_at = models.DateTimeField(auto_now=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['display_order', 'id']
        verbose_name_plural = 'Custom Order Policy Sections'


class ProductDisclaimer(models.Model):
    """A single editable Product Disclaimer section, shown on the
    /product-disclaimer page and managed from the staff portal."""
    title = models.CharField(max_length=300)
    content = models.TextField()
    display_order = models.IntegerField(default=0)
    is_active = models.BooleanField(default=True)
    updated_at = models.DateTimeField(auto_now=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['display_order', 'id']
        verbose_name_plural = 'Product Disclaimer Sections'

    def __str__(self):
        return self.title


class ContactInfo(models.Model):
    """Contact details shown on the /contact page and in the footer.
    Singleton-style, like StoreSettings — one row holds the current info."""
    email = models.EmailField(default='supportcraftx3dstudio@gmail.com')
    phone = models.CharField(max_length=20, blank=True)
    whatsapp_number = models.CharField(max_length=20, blank=True, help_text='Digits only with country code, e.g. 919500295991')
    address_line = models.TextField(blank=True)
    business_hours = models.CharField(max_length=200, default='Mon\u2013Sat, 9 AM \u2013 7 PM')
    map_embed_url = models.URLField(blank=True, help_text='Optional Google Maps embed URL')
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name_plural = 'Contact Info'

    def __str__(self):
        return 'Contact Info'


class Enquiry(models.Model):
    STATUS_NEW = 'new'
    STATUS_IN_PROGRESS = 'in_progress'
    STATUS_RESOLVED = 'resolved'
    STATUS_CHOICES = [
        (STATUS_NEW, '🔴 New'),
        (STATUS_IN_PROGRESS, '🟡 In Progress'),
        (STATUS_RESOLVED, '🟢 Resolved'),
    ]

    full_name = models.CharField(max_length=200)
    phone = models.CharField(max_length=20)
    email = models.EmailField()
    subject = models.CharField(max_length=200)
    message = models.TextField()
    image = models.ImageField(upload_to='enquiries/', blank=True, null=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_NEW)

    # General help messages vs. product customization requests (shown on a
    # separate page in the staff portal).
    TYPE_GENERAL = 'general'
    TYPE_CUSTOMIZATION = 'customization'
    TYPE_CHOICES = [(TYPE_GENERAL, 'General'), (TYPE_CUSTOMIZATION, 'Customization')]
    enquiry_type = models.CharField(max_length=20, choices=TYPE_CHOICES, default=TYPE_GENERAL, db_index=True)
    product = models.ForeignKey('Product', on_delete=models.SET_NULL, null=True, blank=True, related_name='enquiries')
    # A customization request can now cover several products at once. `product`
    # above stays as the first pick (and holds the product on older requests).
    products = models.ManyToManyField('Product', blank=True, related_name='multi_enquiries')
    quantity = models.PositiveIntegerField(null=True, blank=True)
    budget = models.CharField(max_length=100, blank=True)
    staff_note = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        verbose_name_plural = 'Enquiries'

    def __str__(self):
        return f"{self.full_name} - {self.subject}"

    @property
    def all_products(self):
        """Every product on this request (falls back to the old single product)."""
        items = list(self.products.all())
        if not items and self.product_id:
            items = [self.product]
        return items

    @property
    def product_names(self):
        return ', '.join(p.name for p in self.all_products)


class Banner(models.Model):
    title = models.CharField(max_length=200, blank=True)   # internal label, not shown to visitors
    cta_text = models.CharField(max_length=100, default='Shop Now')
    cta_url = models.CharField(max_length=200, default='/products/')  # product URL set via product picker
    subtitle = models.CharField(max_length=300, blank=True)
    promo_code = models.CharField(max_length=50, blank=True)
    offer_text = models.CharField(max_length=200, blank=True)
    display_order = models.IntegerField(default=0)
    is_active = models.BooleanField(default=True)
    image1 = models.ImageField(upload_to='banners/', blank=True, null=True)
    image2 = models.ImageField(upload_to='banners/', blank=True, null=True)
    image3 = models.ImageField(upload_to='banners/', blank=True, null=True)
    image4 = models.ImageField(upload_to='banners/', blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['display_order']

    def __str__(self):
        return self.title

    @property
    def all_images(self):
        """Images for this banner in order — BannerImage gallery, then legacy fields."""
        images = list(self.gallery_images.all())
        if images:
            return [img.image for img in images]
        legacy = [self.image1, self.image2, self.image3, self.image4]
        return [img for img in legacy if img]

    @property
    def effective_link(self):
        """URL to navigate to when banner is clicked — cta_url (set via product picker or manually)."""
        return self.cta_url or '/products/'


class BannerImage(models.Model):
    banner = models.ForeignKey(Banner, on_delete=models.CASCADE, related_name='gallery_images')
    image = models.ImageField(upload_to='banners/')
    display_order = models.IntegerField(default=0)

    class Meta:
        ordering = ['display_order']


class AboutPageContent(models.Model):
    hero_heading = models.CharField(max_length=200, default='We Are CraftiX 3D')
    hero_subheading = models.CharField(max_length=300, default='A creative 3D printing brand born from passion, innovation, and the belief that every idea deserves its own shape.')
    story_title = models.CharField(max_length=200, default='Our Story')
    story_content = models.TextField(default='CraftX3D was started by four young minds with a shared passion for innovation, customization, and turning bold ideas into reality.')
    mission_statement = models.TextField(default='Where imagination meets precision. Every piece crafted with care, creativity, and cutting-edge 3D printing technology.')
    team_section_title = models.CharField(max_length=200, default='The Team Behind CraftX3D')
    team_subtitle = models.CharField(max_length=300, default='Four young minds. One shared vision.')
    team_quote = models.TextField(default='We started CraftX3D because we believed the world needed more personalized, creative products — things that truly reflect who you are. — The CraftX3D Team')
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return "About Page Content"


class StoreSettings(models.Model):
    store_name = models.CharField(max_length=200, default='CraftX3D')

    # ── Branding ─────────────────────────────────────────────────────────
    logo = models.ImageField(upload_to='branding/', blank=True, null=True, help_text='Shown in the navbar, footer, and staff portal. Leave blank to use the text wordmark.')
    footer_logo = models.ImageField(upload_to='branding/', blank=True, null=True, help_text='Light/white version of the logo for the dark footer. Falls back to the built-in light wordmark if blank.')

    # ── Announcement bar ─────────────────────────────────────────────────
    announcement_bar_enabled = models.BooleanField(default=False)
    announcement_bar_text = models.CharField(max_length=255, blank=True, default='', help_text='e.g. "Flat 15% off on all prepaid orders"')
    announcement_bg_color = models.CharField(max_length=7, default='#1C1C1E')
    announcement_text_color = models.CharField(max_length=7, default='#FFFFFF')

    # ── Social ───────────────────────────────────────────────────────────
    instagram_url = models.URLField(blank=True, help_text='Full profile URL, e.g. https://instagram.com/craftx3d')

    # ── Products page default sort ──────────────────────────────────────
    SORT_NEWEST = 'newest'
    SORT_BEST_SELLING = 'popular'
    SORT_PRICE_LOW = 'price_low'
    SORT_PRICE_HIGH = 'price_high'
    DEFAULT_SORT_CHOICES = [
        (SORT_NEWEST, 'Newest First'),
        (SORT_BEST_SELLING, 'Best Selling'),
        (SORT_PRICE_LOW, 'Price: Low to High'),
        (SORT_PRICE_HIGH, 'Price: High to Low'),
    ]
    default_sort = models.CharField(
        max_length=20, choices=DEFAULT_SORT_CHOICES, default=SORT_NEWEST,
        help_text='Sort order shown on /products/ when a customer hasn\'t picked one — the "Sort by" dropdown opens on this option.',
    )

    cod_available = models.BooleanField(default=True)
    free_delivery_above = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    free_gift_above = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    gift_wrap_enabled = models.BooleanField(default=True)
    gift_wrap_price = models.DecimalField(max_digits=10, decimal_places=2, default=99)
    standard_delivery_days = models.IntegerField(default=7)
    express_delivery_days = models.IntegerField(default=3)
    prepaid_cod_extra = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    new_order_alerts = models.BooleanField(default=True)
    review_notifications = models.BooleanField(default=True)
    low_stock_alerts = models.BooleanField(default=True)

    # ── Invoice / Company details ───────────────────────────────────────────
    invoice_enabled = models.BooleanField(default=True)
    company_legal_name = models.CharField(max_length=200, blank=True)
    company_address = models.TextField(blank=True)
    company_phone = models.CharField(max_length=30, blank=True)
    company_email = models.EmailField(blank=True)
    gst_number = models.CharField(max_length=30, blank=True)
    show_gst_on_invoice = models.BooleanField(default=False)
    gst_rate = models.DecimalField(max_digits=5, decimal_places=2, default=18)      # already inside the prices
    hsn_code = models.CharField(max_length=8, blank=True)
    invoice_footer_note = models.CharField(max_length=255, blank=True, default='Thank you for shopping with us!')

    # ── Home page / app-style sections ─────────────────────────────────────
    show_deals_section = models.BooleanField(default=True, help_text='Show a row of discounted products (price below M.R.P.) on the home page.')
    deals_title = models.CharField(max_length=80, default="Today's Deals", blank=True)
    deals_subtitle = models.CharField(max_length=120, default='Priced below M.R.P.', blank=True)
    deals_link = models.CharField(max_length=300, blank=True,
                                  help_text='Where "See all deals" goes. Blank = all products priced below M.R.P.')
    show_price_tiles = models.BooleanField(default=True, help_text='Show the "Shop by Price" tiles on the home page.')
    price_tiles_title = models.CharField(max_length=80, default='Shop by Price', blank=True)
    price_tiles_link = models.CharField(max_length=300, blank=True,
                                        help_text='Optional. Where the arrow next to the price tiles title goes.')
    show_promo_tiles = models.BooleanField(default=True, help_text='Show promo tiles (image cards) on the home page.')
    show_recently_viewed = models.BooleanField(default=True, help_text='Show "Keep shopping for" (recently viewed products).')
    show_bottom_nav = models.BooleanField(default=True, help_text='Show the app-style bottom navigation bar on phones.')
    show_deliver_to = models.BooleanField(default=True, help_text="Show the 'Deliver to' strip with the customer's default address.")
    show_still_looking = models.BooleanField(default=True, help_text='"Still looking for these?" — built from each visitor\'s own searches and viewed products.')
    still_looking_title = models.CharField(max_length=80, default='Still looking for these?', blank=True)
    show_suggested = models.BooleanField(default=True, help_text='"Suggested For You" row — products picked in Manage → Home Products.')
    suggested_title = models.CharField(max_length=80, default='Suggested For You', blank=True)
    show_more_products = models.BooleanField(default=True, help_text='"More Products For You" grid near the bottom of the home page.')
    more_products_title = models.CharField(max_length=80, default='More Products For You', blank=True)

    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return "Store Settings"



class HomeTile(models.Model):
    """Staff-managed tiles on the home page: "Shop by Price" bands and promo cards."""
    SECTION_PRICE = 'price'
    SECTION_PROMO = 'promo'
    SECTION_CHOICES = [
        (SECTION_PRICE, 'Shop by Price tile'),
        (SECTION_PROMO, 'Promo tile'),
    ]
    section = models.CharField(max_length=10, choices=SECTION_CHOICES, default=SECTION_PRICE)
    title = models.CharField(max_length=80, help_text='e.g. "Under ₹499" or "Gifts for Her"')
    subtitle = models.CharField(max_length=120, blank=True)
    max_price = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True,
                                    help_text='Price tiles: show products at or below this price.')
    link = models.CharField(max_length=300, blank=True,
                            help_text='Optional. Where the tile goes, e.g. /products/?category=3. Overrides max price.')
    image = models.ImageField(upload_to='home_tiles/', blank=True, null=True)
    bg_color = models.CharField(max_length=20, blank=True, default='#FFF3E8')
    text_color = models.CharField(max_length=20, blank=True, default='#FFE11B',
                                  help_text='Price tiles: colour of the big "₹499" on the auto-drawn art.')
    display_order = models.PositiveIntegerField(default=0)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['section', 'display_order', 'id']

    @property
    def price_text(self):
        """'₹499' from max_price, for the auto-drawn price art."""
        if self.max_price is None:
            return ''
        return f'₹{self.max_price.normalize():f}'

    @property
    def caption(self):
        return self.subtitle or self.title

    def __str__(self):
        return f'{self.get_section_display()}: {self.title}'

    @property
    def url(self):
        if self.link:
            return self.link
        if self.max_price is not None:
            from django.urls import reverse
            return f"{reverse('store:products')}?max_price={self.max_price.normalize():f}"
        from django.urls import reverse
        return reverse('store:products')


class HeroSlide(models.Model):
    """Big product cards in the home page slider (rating, name, "From ₹…", M.R.P.,
    spec line, button, product photo). Linked to a product: tapping the slide
    opens it, and name / price / photo come from the product unless overridden."""
    TEXT_LIGHT = 'light'
    TEXT_DARK = 'dark'
    TEXT_CHOICES = [(TEXT_LIGHT, 'Light text (for dark backgrounds)'), (TEXT_DARK, 'Dark text (for light backgrounds)')]

    product = models.ForeignKey(Product, on_delete=models.SET_NULL, null=True, blank=True, related_name='hero_slides',
                                help_text='Tapping the slide opens this product. Name, price and photo come from it.')
    title = models.CharField(max_length=80, blank=True, help_text='Leave blank to use the product name.')
    subtitle = models.CharField(max_length=120, blank=True, help_text='Short spec line, e.g. "16 colours · USB-C · 20 cm"')
    badge_text = models.CharField(max_length=30, blank=True, help_text='Optional tag, e.g. "New Launch" or "Bestseller"')
    price_label = models.CharField(max_length=20, blank=True, default='From', help_text='Word before the price, e.g. "From" or "Just"')
    show_price = models.BooleanField(default=True)
    show_rating = models.BooleanField(default=True, help_text='Shown only when the product has approved reviews.')
    cta_text = models.CharField(max_length=40, blank=True, default='Shop Now')
    image = models.ImageField(upload_to='hero_slides/', blank=True, null=True,
                              help_text='Optional. Leave blank to use the product photo. A cut-out PNG looks best.')
    link = models.CharField(max_length=300, blank=True, help_text='Only used when no product is chosen, e.g. /products/?category=lamps')
    bg_color = models.CharField(max_length=20, default='#5A1D5C', help_text='Left panel colour')
    art_bg_color = models.CharField(max_length=20, default='#FBEFE2', help_text='Background behind the product photo')
    text_color = models.CharField(max_length=10, choices=TEXT_CHOICES, default=TEXT_LIGHT)
    display_order = models.PositiveIntegerField(default=0)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['display_order', 'id']

    def __str__(self):
        return self.display_title or f'Slide {self.pk}'

    @property
    def display_title(self):
        return self.title or (self.product.name if self.product else '')

    @property
    def url(self):
        from django.urls import reverse
        if self.product and self.product.is_active:
            return reverse('store:product_detail', args=[self.product.slug])
        return self.link or reverse('store:products')

    @property
    def image_url(self):
        if self.image:
            return self.image.url
        img = self.product.main_image if self.product else None
        return img.image.url if img else ''

    @property
    def price(self):
        return self.product.base_price if self.product else None

    @property
    def mrp(self):
        p = self.product
        if p and p.compare_price and p.compare_price > p.base_price:
            return p.compare_price
        return None

    def rating(self):
        """(average, count) of approved reviews, or (None, 0)."""
        if not self.product:
            return None, 0
        agg = self.product.reviews.filter(status=Review.STATUS_APPROVED).aggregate(a=models.Avg('rating'), c=models.Count('id'))
        return agg['a'], agg['c'] or 0



class HomeProductPick(models.Model):
    """Staff-picked products for the "Suggested For You" row and the
    "More Products For You" grid on the home page."""
    LIST_DEALS = 'deals'
    LIST_SUGGESTED = 'suggested'
    LIST_MORE = 'more'
    LIST_CHOICES = [(LIST_DEALS, "Today's Deals"), (LIST_SUGGESTED, 'Suggested For You'), (LIST_MORE, 'More Products For You')]
    list_name = models.CharField(max_length=12, choices=LIST_CHOICES, default=LIST_SUGGESTED)
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name='home_picks')
    display_order = models.PositiveIntegerField(default=0)
    # "More Products For You" holds every product automatically; staff can
    # hide one from that row without deleting it.
    hidden = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['list_name', 'display_order', 'id']
        unique_together = [('list_name', 'product')]

    def __str__(self):
        return f'{self.get_list_name_display()}: {self.product}'

    @classmethod
    def sync_more(cls):
        """Give every active product a place in "More Products For You".
        New products are added at the end, so the staff's arrangement stays."""
        have = set(cls.objects.filter(list_name=cls.LIST_MORE).values_list('product_id', flat=True))
        missing = list(Product.objects.filter(is_active=True).exclude(pk__in=have)
                       .order_by('created_at', 'id').values_list('pk', flat=True))
        if not missing:
            return 0
        last = cls.objects.filter(list_name=cls.LIST_MORE).order_by('-display_order').first()
        start = (last.display_order + 1) if last else 0
        cls.objects.bulk_create([cls(list_name=cls.LIST_MORE, product_id=pid, display_order=start + i)
                                 for i, pid in enumerate(missing)], ignore_conflicts=True)
        return len(missing)


class DealSection(models.Model):
    """A coloured deals block on the home page ("Top Deals of the sale",
    "Extra 15% Off" …) holding product tiles with a label like "Min. 65% Off"."""
    title = models.CharField(max_length=80)
    subtitle = models.CharField(max_length=120, blank=True)
    badge_text = models.CharField(max_length=30, blank=True, help_text='Small tag at the top right, e.g. "Festive Deals"')
    badge_image = models.ImageField(upload_to='deal_sections/', blank=True, null=True,
                                    help_text='Optional sale logo shown at the top right (PNG with transparent background).')
    bg_color = models.CharField(max_length=20, default='#1A3FD6')
    label_bg_color = models.CharField(max_length=20, default='#FFE11B', help_text='Colour of the "Min. 65% Off" strip')
    ends_at = models.DateTimeField(null=True, blank=True,
                                   help_text='Optional. Shows a live countdown; the section hides itself after this time.')
    see_all_link = models.CharField(max_length=300, blank=True, help_text='Optional "View all" link, e.g. /products/?deals=1')
    extra_off_percent = models.PositiveSmallIntegerField(
        default=0, validators=[MinValueValidator(0), MaxValueValidator(90)],
        help_text='Extra % off the selling price of every product in this block while it is live. 0 = no extra discount.')
    display_order = models.PositiveIntegerField(default=0)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['display_order', 'id']

    def __str__(self):
        return self.title

    @property
    def is_running(self):
        from django.utils import timezone
        return self.is_active and (self.ends_at is None or self.ends_at > timezone.now())

    @property
    def offer_text(self):
        """'Extra 10% off' or 'Extra 5–20% off' across the products, '' if none."""
        pcts = [it.off_percent for it in self.items.all() if it.off_percent]
        if not pcts:
            return ''
        lo, hi = min(pcts), max(pcts)
        return f'Extra {lo}% off' if lo == hi else f'Extra {lo}–{hi}% off'


class DealItem(models.Model):
    section = models.ForeignKey(DealSection, on_delete=models.CASCADE, related_name='items')
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name='deal_items')
    label = models.CharField(max_length=40, blank=True,
                             help_text='e.g. "Min. 65% Off" or "From ₹199". Blank = real discount or price.')
    caption = models.CharField(max_length=60, blank=True, help_text='Text under the tile. Blank = product name.')
    image = models.ImageField(upload_to='deal_items/', blank=True, null=True, help_text='Blank = product photo.')
    extra_off_percent = models.PositiveSmallIntegerField(
        null=True, blank=True, validators=[MinValueValidator(0), MaxValueValidator(90)],
        help_text="This product's own extra % off. Blank = the block's extra % off; 0 = no extra discount on this product.")
    display_order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ['display_order', 'id']

    def __str__(self):
        return f'{self.section}: {self.product}'

    @property
    def off_percent(self):
        """The extra % off this tile gives: its own, or else the block's."""
        if self.extra_off_percent is not None:
            return self.extra_off_percent
        return self.section.extra_off_percent or 0

    @property
    def display_label(self):
        if self.label:
            return self.label
        if self.off_percent:
            return f'Extra {self.off_percent}% Off'
        if self.product.discount_percent:
            return f'{self.product.discount_percent}% Off'
        return f'From ₹{self.product.base_price.normalize():f}'

    @property
    def display_caption(self):
        return self.caption or self.product.name

    @property
    def image_url(self):
        if self.image:
            return self.image.url
        img = self.product.main_image
        return img.image.url if img else ''


class SiteVisit(models.Model):
    """One storefront page view (or add-to-cart) for Seller Hub's visitor insights.

    Visitors are counted with an anonymous first-party cookie id; no IP address
    is stored. Bots, Seller Hub staff and browsers asking not to be tracked
    (Do Not Track / Global Privacy Control) are not recorded."""
    KIND_PAGE = 'page'
    KIND_CART = 'cart'
    KIND_CHOICES = [(KIND_PAGE, 'Page view'), (KIND_CART, 'Add to cart')]
    PAGE_TYPES = [
        ('home', 'Home'), ('product', 'Product page'), ('listing', 'Shop / category'), ('search', 'Search'),
        ('cart', 'Cart'), ('checkout', 'Checkout'), ('account', 'Account'), ('other', 'Other pages'),
    ]
    visitor_id = models.CharField(max_length=32, db_index=True)
    user = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name='site_visits')
    kind = models.CharField(max_length=8, choices=KIND_CHOICES, default=KIND_PAGE)
    page_type = models.CharField(max_length=12, choices=PAGE_TYPES, default='other')
    path = models.CharField(max_length=255, blank=True)
    product = models.ForeignKey('Product', null=True, blank=True, on_delete=models.SET_NULL, related_name='visits')
    category = models.ForeignKey('Category', null=True, blank=True, on_delete=models.SET_NULL, related_name='visits')
    search_term = models.CharField(max_length=100, blank=True)
    source = models.CharField(max_length=40, blank=True)
    device = models.CharField(max_length=10, blank=True)
    is_new_visitor = models.BooleanField(default=False)
    created_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [models.Index(fields=['kind', 'created_at'])]

    def __str__(self):
        return f"{self.visitor_id[:6]} {self.path}"

def _mail_token():
    import secrets
    return secrets.token_urlsafe(18)


class ReviewEmailSettings(models.Model):
    """The thank-you email asking for a review, sent when an order is marked delivered."""
    is_on = models.BooleanField('Send automatically', default=True)
    subject = models.CharField(max_length=150, default='Your order was delivered. How was it?')
    message = models.TextField(default='Thank you for buying from us. We hope you love it. Please tell us and other shoppers what you think.')

    class Meta:
        verbose_name = verbose_name_plural = 'review email settings'

    @classmethod
    def current(cls):
        return cls.objects.first() or cls()

    def __str__(self):
        return 'Review email'


class ProductBoost(models.Model):
    """One product promoted by email to customers the owner chose."""
    product = models.ForeignKey(Product, on_delete=models.SET_NULL, null=True, related_name='boosts')
    product_name = models.CharField(max_length=200)
    subject = models.CharField(max_length=150)
    message = models.TextField()
    created_by = models.CharField(max_length=200, blank=True)
    created_at = models.DateTimeField(default=timezone.now)
    # Optional limited-time offer sent with the email (a secret code for this product only)
    coupon = models.ForeignKey(Coupon, on_delete=models.SET_NULL, null=True, blank=True, related_name='boosts')
    offer_label = models.CharField(max_length=40, blank=True, default='Limited time deal')

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return self.product_name

    @property
    def live_offer(self):
        """The offer coupon when it still works, else None."""
        c = self.coupon
        return c if c and self.product_id and c.product_id == self.product_id and c.is_valid()[0] else None


class CustomerEmail(models.Model):
    """One email to one customer: a review request for an order, or part of a boost."""
    REVIEW, BOOST = 'review', 'boost'
    QUEUED, SENDING, SENT, FAILED, SKIPPED = 'queued', 'sending', 'sent', 'failed', 'skipped'
    kind = models.CharField(max_length=10, choices=[(REVIEW, 'Review email'), (BOOST, 'Product boost')])
    user = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='shop_emails')
    order = models.ForeignKey(Order, on_delete=models.CASCADE, null=True, blank=True, related_name='shop_emails')
    boost = models.ForeignKey(ProductBoost, on_delete=models.CASCADE, null=True, blank=True, related_name='emails')
    to_email = models.EmailField()
    to_name = models.CharField(max_length=200, blank=True)
    token = models.CharField(max_length=40, unique=True, default=_mail_token)
    status = models.CharField(max_length=10, default=QUEUED, db_index=True, choices=[
        (QUEUED, 'Waiting'), (SENDING, 'Sending'), (SENT, 'Sent'), (FAILED, 'Failed'), (SKIPPED, 'Skipped')])
    error = models.CharField(max_length=300, blank=True)
    times_sent = models.PositiveSmallIntegerField(default=0)
    tried_at = models.DateTimeField(null=True, blank=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    clicked_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ['-created_at']
        constraints = [models.UniqueConstraint(fields=['order'], condition=models.Q(kind='review'), name='one_review_email_per_order')]

    def __str__(self):
        return f'{self.get_kind_display()} to {self.to_email}'
