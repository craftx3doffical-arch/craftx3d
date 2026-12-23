"""Who can open and change what in Seller Hub.

Every Seller Hub page belongs to one *section*. Owners can do everything.
Managers and Staff get a level per section, set by the owner:

    ''      No access  — the section is hidden and its pages are blocked
    'view'  View       — can open the pages, but every save is blocked
    'edit'  Edit       — can add and change things
    'full'  Full       — edit, plus block customers

Owners' saves apply straight away. For everyone else, product and category
changes and every delete wait for the owner (see approvals.py), so 'edit' is
enough to ask for a delete.

The Team section (people, attendance, activity) is always owner-only.
"""

LEVELS = ['', 'view', 'edit', 'full']
LEVEL_LABELS = {'': 'No access', 'view': 'View', 'edit': 'Edit', 'full': 'Full'}

# key, label, short description, icon (sprite id in manage/base.html)
SECTIONS = [
    ('products',   'Products',         'Add and edit products, photos, prices and details', 'box'),
    ('categories', 'Categories',       'Shop categories and their images',                  'folder'),
    ('inventory',  'Inventory',        'Stock levels and stock tracking',                   'layers'),
    ('costing',    'Print costs',      '3D model estimates, filament prices, electricity and profit margin', 'tool'),
    ('orders',     'Orders',           'Orders, status updates, invoices, delivered and cancelled', 'cart'),
    ('coupons',    'Coupons',          'Discount codes',                                    'tag'),
    ('customers',  'Customers',        'Customer list, blocking and export',                'users'),
    ('reviews',    'Reviews',          'Approve, reject and feature reviews',               'star'),
    ('boost',      'Boost products',   'Email a product to the customers you choose',   'megaphone'),
    ('enquiries',  'Enquiries',        'Customer messages and custom requests',             'chat'),
    ('storefront', 'Storefront',       'Hero slides, deal sections, product rows, tiles, banners', 'image'),
    ('pages',      'Pages & FAQs',     'Help FAQs, About page, contact info',               'book'),
    ('policies',   'Policies',         'Terms, privacy, refund, shipping and other policies', 'file'),
    ('settings',   'Store settings',   'Store name, delivery, payments and other settings', 'gear'),
]
SECTION_KEYS = [s[0] for s in SECTIONS]
# The pages each section opens, as named in the side menu (shown when giving access)
SECTION_PAGES = {
    'products': ['Products'], 'categories': ['Categories'], 'inventory': ['Inventory'], 'costing': ['Print costs'],
    'orders': ['Orders', 'Delivered', 'Cancelled', 'Cancelled payments'], 'coupons': ['Coupons'],
    'customers': ['Customers', 'Insights & graphs', 'Favourites & carts', 'Visitors'],
    'reviews': ['Reviews', 'Review emails'], 'boost': ['Boost products'], 'enquiries': ['Enquiries', 'Custom Requests'],
    'storefront': ['Hero Slides', 'Deal Sections', "Today's Deals", 'Product Rows', 'Home Page Tiles'],
    'pages': ['Help FAQs', 'About Page', 'Contact Info'],
    'policies': ['Terms & Conditions', 'Privacy Policy', 'Refund Policy', 'Shipping Policy', 'Custom Order Policy', 'Product Disclaimer'],
    'settings': ['Store Settings'],
}
SECTION_LABELS = {s[0]: s[1] for s in SECTIONS}
SECTION_LABELS['team'] = 'Team'

# Starting points the owner can apply and then adjust per person
PRESETS = {
    'manager': {
        'products': 'full', 'categories': 'full', 'inventory': 'full', 'costing': 'view', 'orders': 'full',
        'coupons': 'edit', 'customers': 'edit', 'reviews': 'full', 'enquiries': 'full',
        'storefront': 'edit', 'pages': 'edit', 'policies': 'edit', 'settings': 'view',
    },
    'staff': {
        'products': 'edit', 'categories': 'view', 'inventory': 'edit', 'orders': 'edit',
        'reviews': 'view', 'enquiries': 'edit',
    },
}

# Pages anyone signed in can open
OPEN_URLS = {'login', 'logout', 'dashboard', 'checkout', 'no_access',
             'approvals', 'approval_detail', 'approval_file', 'approval_decide', 'approval_live'}

# url_name prefix → section (first match wins, so longer prefixes come first)
_PREFIXES = [
    ('product_disclaimer', 'policies'),
    ('custom_order_policy', 'policies'),
    ('home_products', 'storefront'),
    ('delete_product_image', 'products'),
    ('delete_category_image', 'categories'),
    ('ai_listing', 'products'),
    ('product', 'products'),
    ('categor', 'categories'),
    ('costing', 'costing'),
    ('inventor', 'inventory'), ('export_inventory', 'inventory'),
    ('order', 'orders'), ('sync_payments', 'orders'), ('resend_order_email', 'orders'),
    ('printing_invoice', 'orders'), ('export_orders', 'orders'),
    ('delivered', 'orders'), ('cancelled', 'orders'), ('export_delivered', 'orders'), ('export_cancelled', 'orders'),
    ('coupon', 'coupons'),
    ('customer', 'customers'), ('export_customers', 'customers'), ('insights', 'customers'), ('interest', 'customers'), ('visitor', 'customers'),
    ('review', 'reviews'), ('boost', 'boost'),
    ('custom_enquir', 'enquiries'), ('export_custom_enquiries', 'enquiries'),
    ('enquir', 'enquiries'), ('export_enquiries', 'enquiries'),
    ('banner', 'storefront'), ('hero_slide', 'storefront'), ('todays_deals', 'storefront'),
    ('deal_section', 'storefront'), ('home_tile', 'storefront'),
    ('faq', 'pages'), ('about', 'pages'), ('contact', 'pages'),
    ('terms', 'policies'), ('privacy', 'policies'), ('refund', 'policies'), ('shipping', 'policies'),
    ('settings', 'settings'),
    ('team', 'team'), ('manage_logins', 'team'), ('staff_', 'team'),
]


def section_for(url_name):
    """The section a Seller Hub url name belongs to ('' for always-open pages)."""
    url_name = url_name or ''
    if url_name in OPEN_URLS:
        return ''
    for prefix, sec in _PREFIXES:
        if url_name.startswith(prefix):
            return sec
    return 'team'   # unknown pages: owner-only until they are given a section


def needed_level(url_name, method):
    """What it takes to use this page: open it ('view'), save or ask to delete
    ('edit'), or block a customer ('full')."""
    if method in ('GET', 'HEAD', 'OPTIONS'):
        return 'view'
    n = url_name or ''
    if n.endswith('_block'):
        return 'full'
    return 'edit'


def level_for(staff, section):
    if staff is None:
        return ''
    if staff.is_owner:
        return 'full'
    if section == 'team':
        return ''
    if section == '':
        return 'full'
    lvl = (staff.permissions or {}).get(section, '')
    return lvl if lvl in LEVELS else ''


def allows(level, needed):
    return LEVELS.index(level or '') >= LEVELS.index(needed or 'view')


def clean_permissions(data):
    """Keep only known sections and levels (from a POSTed matrix)."""
    out = {}
    for key in SECTION_KEYS:
        lvl = (data.get(key) or '').strip()
        if lvl in ('view', 'edit', 'full'):
            out[key] = lvl
    return out
