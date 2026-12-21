"""Boost emails with a real limited-time offer: a secret code for one product that stops by itself."""
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from manage_portal.test_customer_mail import MailBase
from store.models import Cart, Coupon, Order, ProductBoost, Review
from store.test_buy_now_and_limits import ADDR, KEYS

OFFER = {'offer_on': '1', 'offer_type': 'percent', 'offer_value': '10', 'offer_days': '4', 'offer_label': 'Limited time deal', 'offer_once': '1'}


class OfferBase(MailBase):
    def setUp(self):
        super().setUp()
        self.people = [User.objects.create_user(f'c{i}', f'c{i}@x.com', 'pw') for i in range(3)]

    def boost(self, people=None, **extra):
        return self.client.post(reverse('manage:boost_new'), {
            'product': self.a.pk, 'subject': 'New', 'message': 'Look', 'customer': [u.pk for u in people or self.people], **extra})

    def send(self, b):
        return self.client.post(reverse('manage:boost_send', args=[b.pk]), HTTP_X_REQUESTED_WITH='XMLHttpRequest').json()

    def offer(self, b, **data):
        return self.client.post(reverse('manage:boost_offer', args=[b.pk]), data)


class MakingTheOfferTests(OfferBase):
    def test_boost_with_offer_makes_a_secret_code_for_that_product(self):
        self.boost(**OFFER)
        b = ProductBoost.objects.get()
        c = b.coupon
        self.assertEqual((c.product, c.discount_type, c.discount_value, c.is_secret, c.once_per_customer, c.max_uses), (self.a, 'percent', Decimal('10'), True, True, 3))
        self.assertTrue(c.code.startswith('DEAL-'))
        self.assertAlmostEqual((c.valid_until - c.valid_from).total_seconds(), 4 * 86400, delta=5)
        self.assertEqual(b.live_offer, c)

    def test_boost_without_offer_has_no_code(self):
        self.boost()
        self.assertIsNone(ProductBoost.objects.get().coupon)
        self.assertFalse(Coupon.objects.exists())

    def test_bad_offers_are_refused_and_nothing_is_made(self):
        for bad in ({'offer_value': ''}, {'offer_value': '95'}, {'offer_type': 'flat', 'offer_value': '500'}, {'offer_value': 'nan'},
                    {'offer_code': 'a b!'}):
            self.boost(**{**OFFER, **bad})
        Coupon.objects.create(code='TAKEN', discount_type='flat', discount_value=1)
        self.boost(**{**OFFER, 'offer_code': 'taken'})
        self.assertFalse(ProductBoost.objects.exists())
        self.assertEqual(Coupon.objects.count(), 1)

    def test_days_are_kept_between_1_and_30(self):
        self.boost(**{**OFFER, 'offer_days': '999', 'offer_code': 'LONG1'})
        c = Coupon.objects.get(code='LONG1')
        self.assertAlmostEqual((c.valid_until - c.valid_from).days, 30, delta=1)

    def test_change_stop_and_add_later(self):
        self.boost(**OFFER)
        b = ProductBoost.objects.get()
        ends = (timezone.localtime() + timedelta(days=2)).strftime('%Y-%m-%dT%H:%M')
        self.offer(b, offer_type='flat', offer_value='50', offer_ends=ends, offer_max_uses='7', offer_label='Weekend deal')
        b.refresh_from_db()
        c = b.coupon
        self.assertEqual((c.discount_type, c.discount_value, c.max_uses, c.once_per_customer, b.offer_label), ('flat', Decimal('50'), 7, False, 'Weekend deal'))
        self.offer(b, do='stop')
        c.refresh_from_db()
        self.assertFalse(c.is_active)
        self.assertIsNone(b.live_offer)
        self.assertContains(self.client.get(reverse('manage:boost_detail', args=[b.pk])), 'Stopped')
        # A boost made without an offer can get one afterwards
        self.boost()
        b2 = ProductBoost.objects.exclude(pk=b.pk).get()
        self.offer(b2, offer_type='percent', offer_value='15', offer_days='3', offer_once='1')
        b2.refresh_from_db()
        self.assertEqual((b2.coupon.discount_value, b2.coupon.product), (Decimal('15'), self.a))

    def test_view_only_staff_cannot_change_the_offer(self):
        self.boost(**OFFER)
        b = ProductBoost.objects.get()
        self.staff('tom', 'staff', {'boost': 'view'})
        self.offer(b, do='stop')
        self.assertTrue(Coupon.objects.get().is_active)


class TheEmailTests(OfferBase):
    def test_email_shows_the_real_offer(self):
        Review.objects.create(product=self.a, user=self.people[0], rating=4, title='Nice', body='Good', status=Review.STATUS_APPROVED, reviewer_name='C0')
        self.boost(**OFFER)
        b = ProductBoost.objects.get()
        self.send(b)
        html = self.sent[0]['html']
        for want in ('Limited time deal', 'Ends in 4 days', '&minus;10%', '450', b.coupon.code, 'once per customer', 'Shop now', '1 rating', 'works on Alpha only'):
            self.assertIn(want, html)

    def test_email_after_the_offer_ended_leaves_it_out(self):
        self.boost(**OFFER)
        b = ProductBoost.objects.get()
        Coupon.objects.update(valid_until=timezone.now() - timedelta(minutes=1))
        self.send(b)
        html = self.sent[0]['html']
        self.assertNotIn(Coupon.objects.get().code, html)
        self.assertNotIn('Limited time deal', html)
        self.assertIn('See this product', html)

    def test_plain_email_still_works(self):
        self.boost()
        self.send(ProductBoost.objects.get())
        self.assertIn('See this product', self.sent[0]['html'])
        self.assertNotIn('Your code', self.sent[0]['html'])


@override_settings(**KEYS)
class UsingTheOfferTests(OfferBase):
    def setUp(self):
        super().setUp()
        self.boost(**OFFER)
        self.bo = ProductBoost.objects.get()
        self.code = self.bo.coupon.code
        self.send(self.bo)
        self.me = self.people[0]
        self.client.force_login(self.me)

    def open_email(self, who=None):
        row = self.bo.emails.get(user=who or self.me)
        return self.client.get(f'/email/{row.token}/')

    def test_opening_the_email_puts_the_code_in_the_cart(self):
        self.open_email()
        self.assertEqual(Cart.objects.get(user=self.me).coupon.code, self.code)

    def test_discount_counts_only_on_that_product(self):
        self.open_email()
        self.add(self.a, 2)          # 1000
        self.add(self.b, 1)          # 300 — not part of the offer
        cart = Cart.objects.get(user=self.me)
        self.assertEqual((cart.subtotal, cart.discount_amount, cart.total), (Decimal('1300'), Decimal('100.00'), Decimal('1200.00')))
        self.client.post('/checkout/', ADDR)
        o = Order.objects.get(user=self.me)
        self.assertEqual((o.discount_amount, o.coupon_code, o.total), (Decimal('100.00'), self.code, Decimal('1200.00')))
        self.assertEqual(Coupon.objects.get().used_count, 1)

    def test_offer_without_the_product_takes_nothing_and_is_kept(self):
        self.open_email()
        self.add(self.b, 1)
        cart = Cart.objects.get(user=self.me)
        self.assertEqual(cart.discount_amount, 0)
        self.assertTrue(cart.coupon_waits)
        self.assertContains(self.client.get('/cart/'), 'Works on “Alpha” only')
        self.client.post('/checkout/', ADDR)
        o = Order.objects.get(user=self.me)
        self.assertEqual((o.discount_amount, o.coupon_code), (0, ''))
        self.assertEqual(Coupon.objects.get().used_count, 0)
        self.assertEqual(Cart.objects.get(user=self.me).coupon.code, self.code)

    def test_buy_now_uses_the_offer(self):
        self.open_email()
        self.add(self.b, 1)
        url = self.add(self.a, 1, buy_now=True).json()['checkout_url']
        self.assertContains(self.client.get(url), self.code)
        self.client.post(url, ADDR)
        o = Order.objects.get(user=self.me)
        self.assertEqual((o.discount_amount, o.total, o.coupon_code), (Decimal('50.00'), Decimal('450.00'), self.code))
        self.assertIsNone(Cart.objects.get(user=self.me).coupon)      # used, so it leaves the cart
        self.assertEqual(Cart.objects.get(user=self.me).item_count, 1)

    def test_buy_now_of_another_product_ignores_it(self):
        self.open_email()
        url = self.add(self.b, 1, buy_now=True).json()['checkout_url']
        self.client.post(url, ADDR)
        o = Order.objects.get(user=self.me)
        self.assertEqual((o.discount_amount, o.coupon_code), (0, ''))
        self.assertEqual(Cart.objects.get(user=self.me).coupon.code, self.code)

    def test_stops_by_itself_at_the_end(self):
        self.open_email()
        self.add(self.a, 1)
        Coupon.objects.update(valid_until=timezone.now() - timedelta(seconds=1))
        self.assertEqual(Cart.objects.get(user=self.me).discount_amount, 0)
        self.client.post('/checkout/', ADDR)
        self.assertFalse(Order.objects.filter(user=self.me).exists())

    def test_once_per_customer(self):
        Order.objects.create(user=self.me, full_name='A', phone='9', email='a@x.com', address='1', city='C', state='S', pincode='600001',
                             status='confirmed', payment_status='paid', subtotal=500, total=450, coupon_code=self.code)
        self.open_email()
        self.assertIsNone(Cart.objects.get_or_create(user=self.me)[0].coupon)
        self.add(self.a, 1)
        r = self.client.post('/cart/coupon/', {'coupon_code': self.code}, HTTP_X_REQUESTED_WITH='XMLHttpRequest').json()
        self.assertFalse(r['success'])
        Cart.objects.filter(user=self.me).update(coupon=Coupon.objects.get())
        self.client.post('/checkout/', ADDR)
        self.assertEqual(Order.objects.filter(user=self.me).count(), 1)

    def test_someone_elses_email_link_does_not_touch_their_cart(self):
        self.open_email(self.people[1])
        self.assertFalse(Cart.objects.filter(user=self.me, coupon__isnull=False).exists())
        self.assertIsNone(Cart.objects.get_or_create(user=self.people[1])[0].coupon)

    def test_typed_code_works_too(self):
        self.add(self.a, 1)
        r = self.client.post('/cart/coupon/', {'coupon_code': self.code.lower()}, HTTP_X_REQUESTED_WITH='XMLHttpRequest').json()
        self.assertTrue(r['success'])
        self.assertEqual(Decimal(str(r['discount_amount'])), Decimal('50'))

    def test_existing_coupon_is_not_replaced(self):
        mine = Coupon.objects.create(code='MINE', discount_type='flat', discount_value=20)
        Cart.objects.get_or_create(user=self.me)
        Cart.objects.filter(user=self.me).update(coupon=mine)
        self.open_email()
        self.assertEqual(Cart.objects.get(user=self.me).coupon, mine)

    def test_ordinary_coupons_are_unchanged(self):
        Coupon.objects.create(code='ALL10', discount_type='percent', discount_value=10, min_order_value=600)
        self.add(self.a, 1)
        self.add(self.b, 1)
        self.client.post('/cart/coupon/', {'coupon_code': 'ALL10'}, HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        cart = Cart.objects.get(user=self.me)
        self.assertEqual(cart.discount_amount, Decimal('80.00'))
        self.client.post('/checkout/', ADDR)
        o = Order.objects.get(user=self.me)
        self.assertEqual((o.coupon_code, o.discount_amount), ('ALL10', Decimal('80.00')))
        self.assertIsNone(Cart.objects.get_or_create(user=self.me)[0].coupon)
