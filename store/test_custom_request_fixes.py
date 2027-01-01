"""Customisation requests are saved once, take WEBP photos, and money shows two decimals."""
import io
from decimal import Decimal

from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from PIL import Image

from store.models import Cart, Category, Coupon, Enquiry, Product


def webp():
    b = io.BytesIO()
    Image.new('RGB', (40, 30), (200, 120, 40)).save(b, 'WEBP')
    return SimpleUploadedFile('da054815f3fd2d65.webp', b.getvalue(), content_type='image/webp')


class CustomRequestTests(TestCase):
    def setUp(self):
        cache.clear()
        self.p = Product.objects.create(name='Couple Sculpture for Home Decor', base_price=Decimal('649'),
                                        category=Category.objects.create(name='Decor', slug='decor'))

    def post(self, **kw):
        data = {'full_name': 'J Siranjeevi', 'phone': '9876543210', 'products': [self.p.pk], 'quantity': 23, 'budget': '321', 'message': 'ww3', **kw}
        return self.client.post('/custom-enquiry/', data, follow=True)

    def test_a_second_tap_is_not_saved_twice(self):
        self.assertContains(self.post(image=webp()), 'customization request has been sent')
        self.assertContains(self.post(image=webp()), 'customization request has been sent')      # the customer still sees "sent"
        self.assertEqual(Enquiry.objects.count(), 1)
        e = Enquiry.objects.get()
        self.assertTrue(e.image.name.endswith('.webp'))
        self.assertEqual((e.enquiry_type, e.quantity, list(e.products.all())), ('customization', 23, [self.p]))
        self.post(message='Another idea')                                                       # a different request is saved
        self.assertEqual(Enquiry.objects.count(), 2)

    def test_the_product_is_optional(self):
        r = self.client.post('/custom-enquiry/', {'full_name': 'J', 'phone': '9876543210', 'message': 'A name plate with my shop name'}, follow=True)
        self.assertContains(r, 'customization request has been sent')
        e = Enquiry.objects.get()
        self.assertEqual((e.product, list(e.products.all()), e.subject), (None, [], 'Customization: custom idea'))
        page = self.client.get('/custom-enquiry/')
        self.assertContains(page, 'Which product? <span style="color:var(--text-muted);font-weight:400;">(optional)</span>', html=False)
        self.assertContains(page, "leave this empty if it's your own idea")
        self.assertNotContains(page, 'id="ceFind"')                          # one product: no search box needed
        for i in range(9):
            Product.objects.create(name=f'Stand {i}', base_price=1)
        self.assertContains(self.client.get('/custom-enquiry/'), 'id="ceFind"')

    def test_the_page_stops_a_double_tap_and_names_webp(self):
        page = self.client.get('/custom-enquiry/')
        self.assertContains(page, 'JPG, PNG or WEBP, up to 8 MB')
        self.assertContains(page, "f.dataset.sent = '1'; send.disabled = true")
        self.assertContains(page, 'image/webp')

    def test_help_messages_are_saved_once(self):
        data = {'full_name': 'J', 'phone': '9876543210', 'email': 'j@example.com', 'subject': 'Order help', 'message': 'Where is my order?'}
        for _ in range(2):
            self.assertContains(self.client.post('/help/', data, follow=True), 'Your message has been sent')
        self.assertEqual(Enquiry.objects.count(), 1)
        self.assertContains(self.client.get('/help/'), 'JPG, PNG or WEBP, up to 8 MB')


class CouponMoneyTests(TestCase):
    def test_five_percent_off_shows_two_decimals(self):
        cache.clear()
        user = User.objects.create_user('u', 'u@x.com', 'pw')
        self.client.force_login(user)
        p = Product.objects.create(name='Vase', slug='vase', base_price=Decimal('649'), category=Category.objects.create(name='V', slug='v'))
        self.client.post(f'/cart/add/{p.pk}/', {'quantity': 2}, HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        Coupon.objects.create(code='CRAFT5', discount_type='percent', discount_value=5)
        r = self.client.post('/cart/coupon/', {'coupon_code': 'craft5'}).json()
        self.assertEqual((r['discount_amount'], r['total'], r['message']), (64.9, 1233.1, '🎉 Coupon applied! You save ₹64.90'))
        cart = Cart.objects.get(user=user)
        self.assertEqual((cart.subtotal, cart.discount_amount, cart.total), (Decimal('1298.00'), Decimal('64.90'), Decimal('1233.10')))
        page = self.client.get('/checkout/')
        self.assertContains(page, '−₹64.90')
        self.assertContains(page, '₹1,233.10')
        self.assertNotContains(page, '.9000')
        self.assertNotContains(page, '.1000')
