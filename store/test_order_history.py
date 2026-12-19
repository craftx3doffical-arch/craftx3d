"""Customers see an order only once its payment is confirmed."""
from decimal import Decimal

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import override_settings
from django.urls import reverse

from store.models import CartItem, Order, OrderItem, Product
from store.test_buy_now_and_limits import ADDR, Base, KEYS
from store.test_payment_recovery import PAID, razorpay_says


@override_settings(**KEYS)
class OrderHistoryTests(Base):
    def setUp(self):
        super().setUp()
        cache.clear()

    def order(self, status='pending', pay='paid', user=None, product=None, **extra):
        product = product or self.b
        o = Order.objects.create(
            user=user or self.user, full_name='Asha K', phone='9', email='a@x.com', address='1 St', city='C', state='S',
            pincode='600001', status=status, payment_status=pay, subtotal=Decimal('300'), total=Decimal('300'), **extra)
        OrderItem.objects.create(order=o, product=product, product_name=product.name, quantity=1, unit_price=Decimal('300'))
        return o

    def page(self, query=''):
        r = self.client.get('/my-orders/' + query)
        self.assertEqual(r.status_code, 200)
        return r.content.decode()

    def test_only_confirmed_payments_are_listed_anywhere(self):
        good = [self.order(), self.order('delivered'), self.order('cancelled'), self.order('cancelled', 'refunded')]
        bad = [self.order('cancelled', 'failed'), self.order('awaiting_payment', 'pending'), self.order('pending', 'pending')]
        html = self.page()
        self.assertTrue(all(o.order_id in html for o in good))
        self.assertFalse(any(o.order_id in html for o in bad))
        self.assertEqual(self.client.get(reverse('store:profile')).context['order_count'], 4)
        self.assertEqual(self.client.get(reverse('store:account')).context['orders_total'], 4)
        self.assertIn('₹300 has been refunded', html)
        self.assertIn('Your refund of ₹300', html)

    def test_unpaid_order_has_no_order_page_success_page_or_invoice(self):
        failed, waiting = self.order('cancelled', 'failed'), self.order('awaiting_payment', 'pending')
        for path in ('/my-orders/{}/', '/my-orders/{}/invoice/', '/my-orders/{}/download/', '/order-placed/{}/'):
            for o, target in ((failed, f'/payment/{failed.order_id}/failed/'), (waiting, f'/payment/{waiting.order_id}/')):
                self.assertRedirects(self.client.get(path.format(o.order_id)), target, fetch_redirect_response=False)
        paid = self.order()
        for path in ('/my-orders/{}/', '/my-orders/{}/invoice/', '/my-orders/{}/download/', '/order-placed/{}/'):
            self.assertEqual(self.client.get(path.format(paid.order_id)).status_code, 200)

    def test_tabs_search_and_dates(self):
        open_, done = self.order('shipped'), self.order('delivered', product=self.a)
        self.assertNotIn(done.order_id, self.page('?tab=open'))
        self.assertNotIn(open_.order_id, self.page('?tab=delivered'))
        self.assertNotIn(open_.order_id, self.page('?q=alph'))
        self.assertIn(done.order_id, self.page('?q=%23' + done.order_id))
        self.assertIn(done.order_id, self.page(f'?when={done.created_at.year}'))
        self.assertIn('No matching orders', self.page('?q=zzz'))
        self.page('?tab=x&when=abc&page=zz')

    def test_others_orders_never_show(self):
        theirs = self.order(user=User.objects.create_user('v', 'v@x.com', 'pw'))
        self.assertNotIn(theirs.order_id, self.page())
        self.assertEqual(self.client.get(f'/my-orders/{theirs.order_id}/').status_code, 404)

    def test_steps_and_deleted_product(self):
        o = self.order('printing')
        html = self.client.get(f'/my-orders/{o.order_id}/').content.decode()
        self.assertEqual((html.count('class="is-done"'), html.count('class="is-now"')), (1, 1))
        Product.objects.filter(pk=self.b.pk).delete()
        self.assertEqual(self.client.get(f'/my-orders/{o.order_id}/').status_code, 200)
        self.assertIn('Beta', self.page())

    def checkout(self):
        self.add(self.b, 2)
        self.client.post('/checkout/', ADDR)
        Order.objects.update(razorpay_order_id='order_X')
        return Order.objects.get()

    def test_closing_the_payment_window_shows_the_failed_page_and_keeps_the_cart(self):
        o = self.checkout()
        patcher, _ = razorpay_says([])
        with patcher:
            r = self.client.get(f'/payment/{o.order_id}/cancel/', follow=True)
        self.assertContains(r, 'Payment not completed')
        self.assertContains(r, 'Your order was not placed')
        self.assertEqual(CartItem.objects.get().quantity, 2)
        with patcher:
            self.assertNotIn(o.order_id, self.page())

    def test_unknown_payment_is_shown_as_being_checked_then_confirmed(self):
        o = self.checkout()
        patcher, _ = razorpay_says(error=RuntimeError('network'))
        with patcher:
            r = self.client.get(f'/payment/{o.order_id}/failed/?reason=error')
            self.assertContains(r, "Please don't pay again yet.")
            self.assertNotContains(r, 'Your order was not placed')
            html = self.page()
        self.assertIn('We are checking your payment', html)
        cache.clear()
        patcher, _ = razorpay_says(PAID)
        with patcher:
            html = self.page()
        self.assertNotIn('We are checking your payment', html)
        self.assertIn(o.order_id, html)

    def test_refunded_order_is_never_turned_into_failed_or_paid(self):
        o = self.order('cancelled', 'refunded', razorpay_order_id='order_X')
        patcher, _ = razorpay_says(PAID)
        with patcher:
            for path in ('cancel/', 'failed/', ''):
                self.client.get(f'/payment/{o.order_id}/{path}')
        o.refresh_from_db()
        self.assertEqual((o.status, o.payment_status), ('cancelled', 'refunded'))
