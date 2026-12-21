"""Cancelled payments: why a customer did not pay, on the dashboard and its own page."""
from datetime import timedelta
from decimal import Decimal
from unittest import mock

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import Client, override_settings
from django.utils import timezone

from manage_portal.models import StaffUser
from store.models import Order, OrderItem
from store.test_buy_now_and_limits import ADDR, Base, KEYS
from store.test_payment_recovery import PAID, razorpay_says

URL = '/manage/cancelled/payments/'
DECLINED = {'id': 'pay_9', 'status': 'failed', 'method': 'card', 'created_at': 5, 'error_reason': 'payment_failed',
            'error_description': 'Your bank <b>declined the payment.'}


@override_settings(**KEYS)
class CancelledPaymentTests(Base):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.hub = self.sign_in('boss', 'owner', {})

    def sign_in(self, name, role, perms):
        u = StaffUser(username=name, full_name=name.title(), role=role, permissions=perms)
        u.set_password('pw123456')
        u.save()
        c = Client()
        c.post('/manage/login/', {'username': name, 'password': 'pw123456', 'login_as': role})
        return c

    def checkout(self, rzp='order_X'):
        url = self.add(self.b, 1, buy_now=True).json()['checkout_url']
        self.client.post(url, ADDR)
        o = Order.objects.order_by('-pk').first()
        Order.objects.filter(pk=o.pk).update(razorpay_order_id=rzp)
        o.refresh_from_db()
        return o

    def leave(self, o, how='cancel/', pays=()):
        with razorpay_says(list(pays))[0]:
            self.client.get(f'/payment/{o.order_id}/{how}')
        o.refresh_from_db()
        return o

    def saved(self, status='cancelled', pay='failed', days=0, user=None, total='300', **kw):
        o = Order.objects.create(user=user or self.user, full_name='Asha K', phone='98765 43210', email='a@x.com', address='1 St', city='C',
                                 state='S', pincode='600001', status=status, payment_status=pay, subtotal=Decimal(total), total=Decimal(total), **kw)
        OrderItem.objects.create(order=o, product=self.b, product_name='Name Lamp', quantity=1, unit_price=Decimal(total))
        Order.objects.filter(pk=o.pk).update(created_at=timezone.now() - timedelta(days=days))
        return o

    def test_why_it_stopped_comes_from_razorpay(self):
        o = self.leave(self.checkout())
        self.assertEqual((o.pay_stop, o.pay_stop_note), ('closed', ''))
        self.assertIsNotNone(o.pay_stop_at)
        # the address says "cancelled", but Razorpay says the bank refused: the bank's answer is kept
        o = self.leave(self.checkout('order_Y'), pays=[{**DECLINED, 'created_at': 1, 'error_description': 'old'}, DECLINED])
        self.assertEqual((o.pay_stop, o.pay_stop_note, o.pay_stop_method), ('failed', DECLINED['error_description'], 'card'))
        o = self.leave(self.checkout('order_Z'), 'failed/?reason=failed', [{**DECLINED, 'method': 'upi', 'error_reason': 'payment_cancelled'}])
        self.assertEqual((o.pay_stop, o.pay_stop_note, o.pay_stop_method), ('closed', '', 'upi'))

    def test_leaving_and_coming_back_to_pay_late(self):
        o = self.checkout()
        Order.objects.filter(pk=o.pk).update(created_at=timezone.now() - timedelta(minutes=30))
        with razorpay_says([])[0]:
            self.assertContains(self.hub.get(URL), 'Left without paying')
        o.refresh_from_db()
        self.assertEqual((o.pay_stop, o.status), ('timeout', 'cancelled'))
        with razorpay_says(PAID)[0], mock.patch('store.emails._send_via_brevo', return_value=(True, ''), create=True):
            self.client.get(f'/payment/{o.order_id}/failed/')
        o.refresh_from_db()
        self.assertEqual((o.payment_status, o.pay_stop, o.pay_stop_at), ('paid', '', None))
        self.assertEqual(self.hub.get(URL).context['kpi']['tries'], 0)

    def test_razorpay_could_not_start(self):
        o = self.checkout('')
        client = mock.MagicMock()
        client.order.create.side_effect = RuntimeError('down')
        with mock.patch('razorpay.Client', return_value=client):
            self.client.get(f'/payment/{o.order_id}/')
        self.assertEqual(self.leave(o).pay_stop, 'setup')
        self.assertContains(self.hub.get(URL), 'Payment could not start')

    def test_numbers_count_each_customer_once(self):
        other = User.objects.create_user('o@x.com', 'o@x.com', 'pw')
        self.saved(days=3, total='500'), self.saved(days=2, total='700')
        self.saved(days=2, user=other, total='900')
        paid = self.saved('pending', 'paid', days=1, user=other)
        self.saved(days=60)                                             # outside the period
        self.saved('cancelled', 'paid')                                 # a paid order the shop cancelled is not here
        self.saved('awaiting_payment', 'pending')
        page = self.hub.get(URL + '?d=30')
        k = page.context['kpi']
        self.assertEqual((k['tries'], k['people'], k['waiting'], k['value'], k['back'], k['paid'], k['rate'], k['now']), (3, 2, 1, Decimal('700'), 1, 2, 40, 1))
        self.assertContains(page, f'/manage/orders/{paid.order_id}/')
        self.assertEqual([len(self.hub.get(URL + q).context['orders']) for q in ('?who=waiting', '?who=back', '?q=lamp', '?q=zzz', '?why=old', '?why=failed', '?why=x&d=x')],
                         [2, 1, 3, 0, 3, 0, 3])

    def test_dashboard_order_page_and_csv(self):
        o = self.saved(pay_stop='failed', pay_stop_note=DECLINED['error_description'], pay_stop_method='card', pay_stop_at=timezone.now())
        dash = self.hub.get('/manage/dashboard/')
        self.assertContains(dash, 'Customers still to order')
        for page in (dash, self.hub.get(URL)):
            for text in ('Name Lamp', 'Asha K', 'Payment failed', 'Your bank &lt;b&gt;declined', 'https://wa.me/919876543210?text=Hi%20Asha', 'tel:+919876543210', 'mailto:a@x.com'):
                self.assertContains(page, text)
        page = self.hub.get(f'/manage/orders/{o.order_id}/')
        self.assertContains(page, 'Payment not completed')
        self.assertContains(page, 'tried to pay by card')
        self.assertNotContains(page, 'printing-invoice')
        self.assertNotContains(page, 'Order placed')
        self.assertNotContains(page, 'name="courier"')
        self.assertContains(page, '0 paid orders')
        self.hub.post(f'/manage/orders/{o.order_id}/status/', {'staff_note': 'Called', 'status': 'printing'})
        o.refresh_from_db()
        self.assertEqual(o.status, 'cancelled')                         # not paid, so it cannot be moved
        self.assertNotContains(page, 'Resend confirmation email')
        self.assertContains(self.hub.get(f"/manage/orders/{self.saved('pending', 'paid').order_id}/"), 'printing-invoice')
        self.assertContains(self.hub.get('/manage/export/cancelled-payments/'), 'Name Lamp x1')

    def test_only_people_with_the_orders_section(self):
        self.saved()
        for perms, code, seen in (({'products': 'view'}, 403, False), ({'orders': 'view'}, 200, True)):
            c = self.sign_in('p' + str(code), 'staff', perms)
            self.assertEqual([c.get(u).status_code for u in (URL, '/manage/export/cancelled-payments/')], [code, code])
            self.assertEqual('Asha K' in c.get('/manage/dashboard/').content.decode(), seen)
        self.assertEqual(Client().get(URL).status_code, 302)
