"""The Help page: messages are checked, saved, and can name one of the customer's own orders."""
from django.core.cache import cache

from store.models import Enquiry, Order
from store.test_buy_now_and_limits import Base

OK = {'full_name': 'Asha', 'phone': '+91 95000 00001', 'email': 'a@x.com', 'subject': 'Payment problem', 'message': 'Hi'}


class HelpTests(Base):
    def setUp(self):
        super().setUp()
        cache.clear()

    def order(self, oid, user):
        return Order.objects.create(order_id=oid, user=user, full_name='A', phone='9500000001', address='x', city='C', state='S',
                                    pincode='600001', subtotal=10, total=10, payment_status='paid', status='pending')

    def test_message_is_saved_with_the_order(self):
        self.order('CX1', self.user)
        self.assertContains(self.client.get('/help/?order=CX1'), 'value="CX1" selected')
        self.assertEqual(self.client.post('/help/', {**OK, 'order': 'CX1'}).status_code, 302)
        e = Enquiry.objects.get()
        self.assertEqual((e.subject, e.phone, e.enquiry_type), ('Payment problem (order #CX1)', '9500000001', 'general'))

    def test_someone_elses_order_is_ignored(self):
        self.order('CX2', None)
        self.client.post('/help/', {**OK, 'order': 'CX2'})
        self.assertEqual(Enquiry.objects.get().subject, 'Payment problem')

    def test_mistakes_show_and_nothing_is_saved(self):
        r = self.client.post('/help/', {**OK, 'phone': '12', 'email': 'x', 'message': 'Keep me'})
        self.assertContains(r, 'class="ck-err"', count=2)
        self.assertContains(r, 'Keep me')
        self.assertFalse(Enquiry.objects.exists())

    def test_signed_out_visitors_can_write_and_repeats_are_limited(self):
        self.client.logout()
        for i in range(12):
            self.client.post('/help/', {**OK, 'message': f'Question {i}'})     # different messages: the same one twice is saved once
        self.assertEqual(Enquiry.objects.count(), 10)
