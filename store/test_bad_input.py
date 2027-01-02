"""Rubbish typed into every box on the shop and in Seller Hub. A form may refuse it or tidy
it, but the page must never crash and the database must never be given a bad value."""
import json
import re
from importlib import import_module
from pathlib import Path
from unittest import mock

from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import models
from django.db.models.signals import pre_save
from django.test import Client, override_settings
from django.urls import reverse

from store.models import (Banner, CartItem, Category, Coupon, DealSection, Enquiry, HelpFAQ, HeroSlide, HomeProductPick, HomeTile, Order,
                          Product, RefundPolicy, Review, SavedAddress, SiteVisit, StoreSettings, TermsCondition, UserProfile)
from store.test_buy_now_and_limits import AJAX
from store.test_hacking import GOOD_PW, MEDIA, Shop, order_for, png, staff

JUNK = ['', '   ', 'abc', '-5', 'NaN', 'Infinity', '1e999', '²', '9' * 30, 'x' * 3000, '{"a": NaN}', '["\\u0000"]', '0001-01-01', '31-31-9999',
        "<script>alert(1)</script>"]
ROOT = Path(__file__).resolve().parent.parent
NAME = re.compile(r"""(?:POST|data|form|P|params)\.(?:get|getlist)\(\s*['"]([\w\[\]]+)['"]|['"]([\w\[\]]+)['"] (?:not )?in (?:request\.POST|data|P)\b|\bg\(['"](\w+)['"]\)""")


def names(folder):
    """Every form field the code reads."""
    out = set()
    for p in (ROOT / folder).glob('*.py'):
        if not p.name.startswith('test_'):
            for m in NAME.finditer(p.read_text(encoding='utf-8')):
                out.add(next(g for g in m.groups() if g))
    return sorted(out)


def strict(sender, instance, **kw):
    """What the live database checks and the one on a computer does not."""
    if sender._meta.app_label not in ('store', 'manage_portal'):
        return
    for f in sender._meta.concrete_fields:
        v = getattr(instance, f.attname)
        where = f'{sender.__name__}.{f.name}'
        if v is None:
            continue
        if isinstance(f, models.CharField) and f.max_length and isinstance(v, str) and len(v) > f.max_length:
            raise AssertionError(f'{where} is too long ({len(v)})')
        if isinstance(f, (models.PositiveIntegerField, models.PositiveSmallIntegerField)) and isinstance(v, int) and v < 0:
            raise AssertionError(f'{where} is negative')
        if isinstance(f, models.IntegerField) and isinstance(v, int) and abs(v) > 2147483647:
            raise AssertionError(f'{where} is too big')
        if isinstance(f, models.DecimalField) and not isinstance(v, models.expressions.Combinable):
            f.clean(f.to_python(v), instance)
        if isinstance(f, models.JSONField):
            assert not re.search(r'(?<!\\)\\u0000', json.dumps(v, allow_nan=False)), where


@override_settings(MEDIA_ROOT=MEDIA, DEFAULT_FILE_STORAGE='django.core.files.storage.FileSystemStorage', RAZORPAY_KEY_ID='', RAZORPAY_KEY_SECRET='')
class BadInput(Shop):
    def setUp(self):
        super().setUp()
        pre_save.connect(strict)
        self.addCleanup(pre_save.disconnect, strict)
        for p in (mock.patch('store.emails._send_via_brevo', return_value=(True, None)), mock.patch('store.customer_mail._send_via_brevo', return_value=(True, None)),
                  mock.patch('urllib.request.urlopen', side_effect=OSError)):
            p.start()
            self.addCleanup(p.stop)
        self.owner = staff()
        self.hub = Client()
        self.hub.post('/manage/login/', {'username': 'boss', 'password': GOOD_PW, 'role': 'owner'})
        self.assertEqual(self.hub.get('/manage/').status_code, 200)
        self.order = order_for(self.user, 'CX77777777', self.a)
        self.bad = []

    def send(self, c, url, data, ajax=False):
        c.raise_request_exception = False
        cache.clear()
        with self.subTest(url=url):
            r = c.post(url, data, **(AJAX if ajax else {}))
        if r.status_code >= 500 and r.status_code != 503:       # 503: payments are not set up here
            e = getattr(r, 'exc_info', None)
            self.bad.append((url, {k: str(v)[:30] for k, v in list(data.items())[:3]}, repr(e[1])[:160] if e else r.status_code))
        return r

    def done(self):
        seen, out = set(), []
        for url, data, why in self.bad:
            if (url, why) not in seen:
                seen.add((url, why))
                out.append(f'{url} {data} {why}')
        self.assertEqual(out, [], '\n'.join([''] + out[:40]))


class EveryFormTests(BadInput):
    """Every address, with every field the code knows set to the same rubbish."""
    def urls(self, ns):
        x = dict(
            product=self.a, category=self.a.category, hero_slide=HeroSlide.objects.create(title='S', product=self.a),
            deal_section=DealSection.objects.create(title='D'), home_tile=HomeTile.objects.create(title='T', max_price=99),
            banner=Banner.objects.create(title='B'), coupon=Coupon.objects.create(code='SAVE10', discount_value=10),
            review=Review.objects.create(product=self.a, reviewer_name='R', rating=5, title='t', body='b'),
            faq=HelpFAQ.objects.create(question='Q', answer='A'), terms=TermsCondition.objects.create(title='T', content='c'),
            refund=RefundPolicy.objects.create(title='T', content='c'), enquiry=Enquiry.objects.create(full_name='E', message='m'),
            inventory=self.a, team=self.owner, customer=self.user)
        addr = SavedAddress.objects.create(user=self.user, full_name='A', phone='9500000000', address_line1='x', city='y', state='Tamil Nadu', pincode='635601')
        item = CartItem.objects.create(cart=self.cart(), product=self.a, quantity=1, unit_price=500)
        for p in import_module(ns).urlpatterns:
            obj = next((v for k, v in x.items() if (p.name or '').startswith(k)), None)
            vals = {'pk': obj.pk if obj else 1, 'order_id': self.order.order_id, 'slug': 'alpha', 'product_id': self.a.pk, 'address_id': addr.pk,
                    'item_id': item.pk, 'pincode': '635601', 'token': 'bad', 'uidb64': 'MQ', 'vid': 'x', 'direction': 'up', 'file_pk': 1}
            if p.name in ('logout', 'checkout') and ns.startswith('manage') or p.name in ('logout', 'team_member_delete', 'staff_delete', 'customer_block'):
                continue
            if p.name.endswith(('_delete',)) or p.name.startswith('delete_'):
                continue
            yield reverse(('store:' if ns == 'store.urls' else 'manage:') + p.name, kwargs={k: vals[k] for k in p.pattern.converters})

    def cart(self):
        self.add(self.b)
        return self.user.cart

    def try_all(self, c, ns, fields):
        keep = {'role', 'is_active'} if ns.startswith('manage') else set()
        for url in list(self.urls(ns)):
            for i, j in enumerate(JUNK):
                data = {f: j for f in fields if f not in keep}
                if url == '/manage/team/%d/edit/' % self.owner.pk:
                    data['password'] = data['password2'] = ''
                self.send(c, url, data, ajax=bool(i % 2))
        self.done()

    def test_seller_hub(self):
        self.try_all(self.hub, 'manage_portal.urls', names('manage_portal') + ['item_1_product', 'item_1_off', 'item_1_id', 'item_1_label', 'order_1'])

    def test_shop(self):
        self.try_all(self.client, 'store.urls', names('store'))


class OneBadBoxTests(BadInput):
    """A form filled in properly except for one box, so the rubbish gets past the other checks."""
    def one_at_a_time(self, c, url, good, ajax=False):
        ok = self.send(c, url, good, ajax)
        self.assertIn(ok.status_code, (200, 302), url)
        for field in good:
            for j in JUNK:
                self.send(c, url, {**good, field: j}, ajax)

    def test_product(self):
        setup = json.dumps({'sections': {'size_options': {'enabled': True, 'title': 'Size', 'sizes': [{'label': 'S', 'price': 100}]}}})
        good = {'name': 'Lamp', 'category': self.a.category_id, 'base_price': '100', 'compare_price': '200', 'stock': '5', 'track_inventory': 'on',
                'max_order_quantity': '10', 'parcel_charge_price': '10', 'parcel_charge_title': 'Fee', 'customization_type': 'field',
                'customization_data': setup, 'section_order': '["size_options"]', 'sale_timer_ends_at': '2027-01-01T10:00', 'sale_timer_label': 'Ends',
                'sale_stock_text': 'x', 'mega_deal_label': 'x', 'parcel_charge_free_label': 'x', 'description': 'd', 'description_title': 't',
                'materials_title': 't', 'production_info_title': 't', 'extra_title_1': 't', 'extra_content_1': 'c', 'standard_delivery_days': '7',
                'express_delivery_days': '3', 'production_time_days': '2', 'short_description': 's', 'info_blocks': '1', 'sc_key[]': 'n1',
                'hl_icon[]': 'truck', 'hl_text[]': 'x', 'spec_group[]': 'a', 'is_active': 'on'}
        for url in ('/manage/products/add/', f'/manage/products/{self.a.pk}/edit/'):
            self.one_at_a_time(self.hub, url, good)
        self.done()
        for p in Product.objects.filter(is_active=True):        # whatever was saved, its pages still open
            self.assertGreater(p.base_price, 0)
            self.assertTrue(p.name)
            self.assertGreaterEqual(p.stock, 0)
        for path in ('/', '/products/', '/products/alpha/', f'/manage/products/{self.a.pk}/edit/', '/manage/inventory/'):
            self.assertEqual((self.hub if 'manage' in path else self.client).get(path).status_code, 200, path)

    def test_home_page_and_coupons(self):
        coupon = {'code': 'SAVE20', 'discount_type': 'percent', 'discount_value': '10', 'min_order_value': '100', 'max_uses': '5',
                  'valid_from': '2026-01-01', 'valid_until': '2027-12-31', 'description': 'd', 'is_active': 'on', 'visibility': 'public'}
        self.one_at_a_time(self.hub, '/manage/coupons/add/', coupon, ajax=True)
        self.one_at_a_time(self.hub, '/manage/hero-slides/add/', {'product': self.a.pk, 'title': 't', 'subtitle': 's', 'badge_text': 'b', 'price_label': 'p',
                                                                  'cta_text': 'c', 'link': '/x/', 'bg_color': '#fff', 'text_color': 'light', 'display_order': '1'})
        self.one_at_a_time(self.hub, '/manage/home-tiles/add/', {'section': 'price', 'title': 't', 'subtitle': 's', 'max_price': '499', 'link': '/x/',
                                                                 'bg_color': '#fff', 'text_color': '#fff', 'display_order': '1', 'is_active': 'on'})
        self.one_at_a_time(self.hub, '/manage/deal-sections/add/', {
            'title': 't', 'subtitle': 's', 'badge_text': 'b', 'bg_color': '#fff', 'label_bg_color': '#fff', 'see_all_link': '/x/', 'ends_at': '2027-01-01T10:00',
            'extra_off_percent': '10', 'is_active': 'on', 'item_n1_product': self.a.pk, 'item_n1_label': 'l', 'item_n1_caption': 'c', 'item_n1_off': '5', 'item_n1_id': ''})
        self.one_at_a_time(self.hub, '/manage/banners/add/', {'title': 't', 'cta_text': 'c', 'cta_url': '/x/', 'display_order': '1'})
        pick = HomeProductPick.objects.create(list_name='suggested', product=self.b).pk
        for act in ('add', 'remove', 'hide', 'show', 'reorder', 'row_settings'):
            self.one_at_a_time(self.hub, '/manage/home-products/', {'action': act, 'list_name': 'suggested', 'product': self.a.pk, 'pick': pick, f'order_{pick}': '2'})
        self.done()
        self.assertEqual(self.client.get('/').status_code, 200)

    def test_other_seller_hub_forms(self):
        self.one_at_a_time(self.hub, '/manage/reviews/add/', {'reviewer_name': 'R', 'body': 'b', 'title': 't', 'product': self.a.pk, 'rating': '5', 'status': 'approved', 'staff_reply': 'r'})
        self.one_at_a_time(self.hub, f'/manage/inventory/{self.a.pk}/update/', {'stock': '5', 'low_stock_threshold': '2', 'price': '99'}, ajax=True)
        self.one_at_a_time(self.hub, '/manage/categories/add/', {'name': 'C', 'description': 'd', 'display_order': '1', 'is_active': 'on'}, ajax=True)
        self.one_at_a_time(self.hub, '/manage/settings/', {
            'store_name': 'S', 'announcement_bar_text': 'a', 'instagram_url': 'https://instagram.com/x', 'gift_wrap_price': '99', 'default_sort': 'newest',
            'company_legal_name': 'L', 'company_address': 'A', 'company_phone': '1', 'company_email': 'a@b.com', 'gst_number': 'G', 'invoice_footer_note': 'n',
            'deals_title': 'd', 'price_tiles_title': 'p', 'price_tiles_link': '/x/', 'suggested_title': 's', 'more_products_title': 'm'})
        self.one_at_a_time(self.hub, f'/manage/orders/{self.order.order_id}/status/', {'status': 'printing', 'courier': 'c', 'tracking_number': 't', 'reason': 'r', 'staff_note': 'n'})
        self.one_at_a_time(self.hub, '/manage/team/add/', {'username': 'newone', 'full_name': 'N', 'phone': '9', 'email': 'a@b.com', 'job_title': 'j', 'role': 'staff',
                                                           'password': 'Mango-Tree-99', 'password2': 'Mango-Tree-99', 'is_active': 'on'})
        for page in ('faqs', 'terms'):
            self.one_at_a_time(self.hub, f'/manage/{page}/add/', {'question': 'Q', 'answer': 'A', 'title': 'T', 'content': 'C', 'display_order': '3'})
        self.one_at_a_time(self.hub, '/manage/contact-info/', {'email': 'a@b.com', 'phone': '9500000000', 'whatsapp_number': '9500000000', 'address_line': 'a', 'business_hours': 'h', 'map_embed_url': ''})
        self.done()

    def test_shop_forms(self):
        addr = {'full_name': 'A B', 'phone': '9500000000', 'alternate_phone': '9500000002', 'email': 'a@b.com', 'address': '1 St', 'address_line1': '1 St', 'address_line2': 'x', 'city': 'Salem', 'state': 'Tamil Nadu', 'pincode': '635601',
                'landmark': 'l', 'address_type': 'home', 'payment_method': 'razorpay', 'notes': 'n', 'gift_message': 'g'}
        self.add(self.a)
        self.one_at_a_time(self.client, '/addresses/add/', addr)
        self.one_at_a_time(self.client, '/checkout/', addr)
        self.one_at_a_time(self.client, f'/cart/add/{self.a.pk}/', {'quantity': '1', 'selected_size': '1', 'custom_size': 'S', 'custom_pack': 'p', 'custom_text_0': 't',
                                                                    'personalisation': 'yes', 'pers_line_0': 'x', 'buy_now': '0'}, ajax=True)
        self.one_at_a_time(self.client, '/cart/save-notes/', {'notes': 'n', 'special_notes': 'n'})
        self.one_at_a_time(self.client, '/cart/coupon/', {'coupon_code': 'X'})
        self.one_at_a_time(self.client, '/accounts/profile/', {'full_name': 'A B', 'first_name': 'A', 'last_name': 'B', 'phone': '9500000000', 'email': 'u@x.com', 'city': 'c'})
        Order.objects.filter(pk=self.order.pk).update(status='delivered')
        self.one_at_a_time(self.client, '/reviews/write/', {'product': self.a.pk, 'rating': '5', 'title': 't', 'body': 'b', 'reviewer_name': 'n'})
        for url in ('/help/', '/custom-enquiry/'):
            self.one_at_a_time(self.client, url, {'full_name': 'A', 'email': 'a@b.com', 'phone': '9500000000', 'subject': 's', 'message': 'm', 'budget': '5',
                                                  'product': self.a.pk, 'products': self.a.pk, 'order_id': 'x', 'category': 'x', 'quantity': '1'})
        guest = Client()
        self.one_at_a_time(guest, '/accounts/register/', {'full_name': 'A B', 'phone': '9500000001', 'email': 'new@x.com', 'password': 'short', 'confirm_password': 'short', 'agree_terms': 'on'})
        self.one_at_a_time(guest, '/accounts/login/', {'email': 'a@b.com', 'password': 'x', 'next': '/'})
        self.done()


class FixedBugTests(BadInput):
    """Mistakes found while reading the code, so they can't come back."""
    def test_a_blocked_customer_is_signed_out_and_cannot_order(self):
        self.add(self.a)
        self.hub.post(f'/manage/customers/{self.user.pk}/block/', **AJAX)
        r = self.client.post(f'/cart/add/{self.b.pk}/', {'quantity': 1}, **AJAX)
        self.assertEqual((r.status_code, r.json()['need_login']), (401, True))
        self.user.set_password(GOOD_PW)
        self.user.save()
        c = Client()
        r = c.post('/accounts/login/', {'email': 'u@x.com', 'password': GOOD_PW}, follow=True)
        self.assertContains(r, 'This account has been blocked')
        self.assertFalse(r.wsgi_request.user.is_authenticated)
        self.assertEqual(c.post('/checkout/', {}).status_code, 302)
        self.hub.post(f'/manage/customers/{self.user.pk}/block/', **AJAX)        # unblock
        c.post('/accounts/login/', {'email': 'u@x.com', 'password': GOOD_PW})
        self.assertEqual(c.get('/my-orders/').status_code, 200)

    def test_other_customers_are_not_affected_by_a_block(self):
        UserProfile.objects.filter(user=self.victim).update(is_blocked=True)
        self.assertEqual(self.client.get('/my-orders/').status_code, 200)

    def test_product_with_a_bad_price_or_photo_is_not_saved(self):
        n = Product.objects.count()
        for bad in ({'base_price': '-100'}, {'base_price': 'NaN'}, {'base_price': ''}, {'name': ' '}, {'compare_price': 'abc'},
                    {'images': SimpleUploadedFile('x.png', b'<?php evil')}, {'extra_image_1': SimpleUploadedFile('x.html', b'<script>')}):
            r = self.hub.post('/manage/products/add/', {'name': 'P', 'base_price': '100', **bad}, follow=True)
            self.assertContains(r, 'Not saved.')
        self.assertEqual(Product.objects.count(), n)
        self.hub.post('/manage/products/add/', {'name': 'P', 'base_price': '100', 'images': png()})
        self.assertEqual(Product.objects.get(name='P').images.count(), 1)

    def test_product_setup_cannot_carry_code(self):
        setup = {'sections': {'text_fields': {'fields': [{'label': 'A', 'max_chars': '"><img src=x onerror=alert(1)>'}]},
                              'text_colours': {'slots': [{'colours': [
                                  {'name': 'Red', 'hex': '"><script>', 'hex3': '<script>'},
                                  {'name': 'B', 'hex': '#00ff00', 'dual': True, 'tri': True,
                                   'hex2': '#FFFFFF', 'hex3': '#123abc', 'image_id': 7}]}]}}}
        self.hub.post('/manage/products/add/', {'name': 'P', 'base_price': '100', 'customization_type': 'field', 'customization_data': json.dumps(setup)})
        got = Product.objects.get(name='P').customization_data['sections']
        self.assertEqual(got['text_fields']['fields'][0], {'label': 'A', 'max_chars': 0})
        self.assertEqual(got['text_colours']['slots'][0]['colours'], [
            {'name': 'Red', 'hex': '#000000', 'hex3': '#000000'},
            {'name': 'B', 'hex': '#00ff00', 'dual': True, 'tri': True,
             'hex2': '#FFFFFF', 'hex3': '#123abc', 'image_id': 7}])

    def test_hiding_a_product_does_not_undo_a_sale(self):
        with mock.patch.object(Product, 'save', autospec=True) as save:
            self.hub.post(f'/manage/products/{self.a.pk}/toggle/')
        self.assertNotIn('stock', save.call_args.kwargs['update_fields'])

    def test_unpaid_order_cannot_be_moved_and_cancel_returns_stock_once(self):
        unpaid = order_for(self.user, 'CX88888888', self.a, payment_status='pending', status='awaiting_payment')
        self.assertEqual(self.hub.post(f'/manage/orders/{unpaid.order_id}/status/', {'status': 'shipped'}, **AJAX).status_code, 400)
        before = Product.objects.get(pk=self.a.pk).stock
        for _ in range(2):
            self.hub.post(f'/manage/orders/{self.order.order_id}/status/', {'status': 'cancelled'}, **AJAX)
        self.assertEqual(Product.objects.get(pk=self.a.pk).stock, before + 1)

    def test_visitors_page_and_its_filters(self):
        SiteVisit.objects.create(visitor_id='v1', kind='page', path='/', is_new_visitor=True)
        SiteVisit.objects.create(visitor_id='v2', kind='page', path='/')
        for seg, n in (('', 2), ('new', 1), ('guests', 2), ('signed', 0)):
            r = self.hub.get('/manage/visitors/', {'seg': seg})
            self.assertEqual((r.status_code, len(r.context['visitors'])), (200, n), seg)

    def test_settings_refuse_a_logo_that_is_not_a_picture(self):
        r = self.hub.post('/manage/settings/', {'store_name': 'S', 'logo': SimpleUploadedFile('a.svg', b'<svg onload="alert(1)"/>')}, follow=True)
        self.assertContains(r, 'The logo was not changed')
        self.assertFalse(StoreSettings.objects.first().logo)
