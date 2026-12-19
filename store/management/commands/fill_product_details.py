"""Fill the product page info blocks (Product highlights, Specifications,
Manufacturer info, Know before you buy) for products that don't have them yet.

Only uses facts the store already states — product name, category, store name,
"3D printed in PLA", "made in India" and each product's own delivery days.
Nothing is overwritten: a block that already has content is left alone.
Sizes, weights and other measurements are never guessed — add them per
product in Manage → Products → Edit → All details → Specifications.

    python manage.py fill_product_details            # fill every product
    python manage.py fill_product_details --dry-run  # just show what would change
"""
from django.core.management.base import BaseCommand

from store.models import Product, StoreSettings


def details_for(product, store_name):
    cat = product.category.name if product.category else ''
    std, exp = product.standard_delivery_days, product.express_delivery_days
    show_std = product.show_standard_delivery
    show_exp = product.show_express_delivery

    highlights = [
        {'icon': 'layers', 'text': '3D printed in PLA'},
        {'icon': 'tool', 'text': 'Made to order'},
        {'icon': 'home', 'text': 'Designed & made in India'},
    ]
    if cat:
        highlights.insert(0, {'icon': 'star', 'text': cat})
    if show_exp:
        highlights.append({'icon': 'truck', 'text': f'Express delivery in {exp} days'})
    elif show_std:
        highlights.append({'icon': 'truck', 'text': f'Delivery in {std} days'})

    general = [{'label': 'Brand', 'value': store_name}, {'label': 'Model Name', 'value': product.name}]
    if cat:
        general.append({'label': 'Type', 'value': cat})
    general += [{'label': 'Material', 'value': 'PLA'}, {'label': 'Made using', 'value': '3D printing'}]
    specs = [
        {'title': 'General', 'rows': general},
        {'title': 'In the Box', 'rows': [{'label': 'Sales Package', 'value': f'1 × {product.name}'}]},
    ]

    maker = []
    if cat:
        maker.append({'label': 'Generic Name', 'value': cat})
    maker += [
        {'label': 'Country of Origin', 'value': 'India'},
        {'label': 'Manufacturer', 'value': store_name},
        {'label': 'Packer', 'value': store_name},
    ]

    know = [{'title': 'Made to order', 'text': 'Each piece is 3D printed after you order it.'}]
    if show_std and show_exp:
        know.append({'title': 'Delivery', 'text': f'Express in {exp} days or standard in {std} days.'})
    elif show_std:
        know.append({'title': 'Delivery', 'text': f'Standard delivery in {std} days.'})
    elif show_exp:
        know.append({'title': 'Delivery', 'text': f'Express delivery in {exp} days.'})
    know += [
        {'title': 'Finish', 'text': 'Fine layer lines are a normal part of 3D printing.'},
        {'title': 'Colour', 'text': 'May look slightly different from the photos depending on your screen.'},
    ]
    return highlights, specs, maker, know


class Command(BaseCommand):
    help = 'Fill empty product highlights / specifications / manufacturer info / know-before-you-buy blocks.'

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true', help='Show what would change without saving.')

    def handle(self, *args, dry_run=False, **opts):
        settings = StoreSettings.objects.first()
        store_name = (getattr(settings, 'company_legal_name', '') or getattr(settings, 'store_name', '') or 'CraftX3D').strip()
        changed = 0
        for p in Product.objects.select_related('category'):
            hl, specs, maker, know = details_for(p, store_name)
            done = []
            if not p.highlights:
                p.highlights, p.show_highlights = hl, True
                done.append('highlights')
            if not p.spec_groups:
                p.spec_groups, p.show_specs = specs, True
                done.append('specifications')
            if not p.manufacturer_rows:
                p.manufacturer_rows, p.show_manufacturer = maker, True
                done.append('manufacturer info')
            if not p.know_points:
                p.know_points, p.show_know = know, True
                done.append('know before you buy')
            if done:
                changed += 1
                if not dry_run:
                    p.save(update_fields=['highlights', 'show_highlights', 'spec_groups', 'show_specs',
                                          'manufacturer_rows', 'show_manufacturer', 'know_points', 'show_know'])
                self.stdout.write(f'{"Would fill" if dry_run else "Filled"} {p.name}: {", ".join(done)}')
        self.stdout.write(self.style.SUCCESS(
            f'{changed} product(s) {"would be" if dry_run else ""} updated.'.replace('  ', ' ')))
