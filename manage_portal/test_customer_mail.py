"""Review emails on delivery, and product boosts. No email leaves the tests: the sender is replaced."""
from decimal import Decimal
from unittest import mock

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import override_settings
from django.urls import reverse

from manage_portal.models import StaffUser
from store.models import CustomerEmail, Order, OrderItem, ProductBoost, Review, ReviewEmailSettings, UserProfile
from store.test_buy_now_and_limits import ADDR, Base, KEYS


@override_settings(BREVO_API_KEY='test', PASSWORD_HASHERS=['django.contrib.auth.hashers.MD5PasswordHasher'])
class MailBase(Base):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.sent = []
        self.ok = (True, None)
        p = mock.patch('store.customer_mail._send_via_brevo', side_effect=self.fake)
        p.start()
        self.addCleanup(p.stop)
        self.staff('boss', 'owner')

    def fake(self, to_email, to_name, subject, html, ref, headers=None):
        if self.ok[0]:
            self.sent.append({'to': to_email, 'subject': subject, 'html': html, 'headers': headers})
        return self.ok

    def staff(self, name, role, perms=None):
        s = StaffUser(username=name, role=role, permissions=perms or {})
        s.set_password('x' * 8)
        s.save()
        ses = self.client.session
        ses.update({'staff_logged_in': True, 'staff_id': s.pk, 'staff_key': s.session_key, 'staff_role': role})
        ses.save()
        return s

    def order(self, user=None, status='shipped', pay='paid', products=None, email='a@x.com'):
        o = Order.objects.create(user=user or self.user, full_name='Asha K', phone='9', email=email, address='1 St', city='C', state='S', pincode='600001',
                                 status=status, payment_status=pay, subtotal=Decimal('300'), total=Decimal('300'))
        for p in products or [self.b]:
            OrderItem.objects.create(order=o, product=p, product_name=p.name, quantity=1, unit_price=Decimal('300'))
        return o

    def move(self, o, status):
        return self.client.post(f'/manage/orders/{o.order_id}/status/', {'status': status}, HTTP_X_REQUESTED_WITH='XMLHttpRequest').json()


class ReviewEmailTests(MailBase):
    def test_review_opens_and_email_goes_once_when_delivered(self):
        o = self.order(products=[self.a, self.b])
        self.assertRedirects(self.client.get('/reviews/write/'), '/my-orders/', fetch_redirect_response=False)
        self.assertIn('Review email sent to a@x.com', self.move(o, 'delivered')['mail'])
        self.assertEqual(self.client.get('/reviews/write/').status_code, 200)
        row = CustomerEmail.objects.get()
        self.assertEqual((row.status, row.times_sent, len(self.sent)), ('sent', 1, 1))
        for text in ('Thank you', 'Alpha', 'Beta', row.token):
            self.assertIn(text, self.sent[0]['html'])
        self.move(o, 'shipped')
        self.move(o, 'delivered')
        self.assertEqual(len(self.sent), 1)

    def test_link_notes_the_open_and_the_star(self):
        o = self.order()
        self.move(o, 'delivered')
        row = CustomerEmail.objects.get()
        r = self.client.get(f'/email/{row.token}/?p={self.b.pk}&r=4')
        self.assertRedirects(r, f'/reviews/write/?product={self.b.pk}&rating=4', fetch_redirect_response=False)
        self.assertContains(self.client.get(r['Location']), 'id="ratingValue" value="4"')
        row.refresh_from_db()
        self.assertIsNotNone(row.clicked_at)
        self.assertEqual(self.client.get('/email/nope/').status_code, 404)

    def test_table_shows_sent_then_reviewed(self):
        o = self.order()
        self.move(o, 'delivered')
        url = reverse('manage:review_emails')
        self.assertContains(self.client.get(url + '?show=waiting'), o.order_id)
        Review.objects.create(product=self.b, user=self.user, reviewer_name='A', rating=5, title='Lovely', body='x')
        self.assertNotContains(self.client.get(url + '?show=waiting'), o.order_id)
        r = self.client.get(url + '?show=reviewed')
        self.assertContains(r, 'Lovely')
        self.assertEqual(r.context['kpi'], {'sent': 1, 'opened': 0, 'reviewed': 1, 'rate': 100})

    def test_failure_keeps_the_order_and_can_be_tried_again(self):
        self.ok = (False, 'bad key')
        o = self.order()
        self.assertIn('bad key', self.move(o, 'delivered')['mail'])
        o.refresh_from_db()
        self.assertEqual(o.status, 'delivered')
        self.assertContains(self.client.get(reverse('manage:review_emails') + '?show=failed'), 'bad key')
        self.ok = (True, None)
        send = reverse('manage:review_email_send', args=[o.order_id])
        self.client.post(send)
        self.assertEqual(CustomerEmail.objects.get().status, 'sent')
        self.client.post(send)                       # again within a day: refused
        self.assertEqual(len(self.sent), 1)

    def test_switched_off_unpaid_or_already_reviewed_sends_nothing(self):
        self.client.post(reverse('manage:review_email_settings'), {'subject': 'Hello', 'message': 'Thanks'})
        self.assertFalse(ReviewEmailSettings.current().is_on)
        self.move(self.order(), 'delivered')
        self.client.post(reverse('manage:review_email_settings'), {'is_on': 'on', 'subject': 'Hello', 'message': 'Thanks'})
        self.move(self.order(pay='failed'), 'delivered')
        Review.objects.create(product=self.b, user=self.user, reviewer_name='A', rating=5, title='L', body='x')
        self.move(self.order(), 'delivered')
        self.assertEqual(self.sent, [])
        self.move(self.order(products=[self.a]), 'delivered')
        self.assertEqual(self.sent[0]['subject'], 'Hello')


class BoostTests(MailBase):
    def setUp(self):
        super().setUp()
        self.people = [User.objects.create_user(f'c{i}', f'c{i}@x.com', 'pw') for i in range(10)]
        for u in self.people:
            self.order(u, 'delivered')

    def boost(self, people, **extra):
        return self.client.post(reverse('manage:boost_new'), {
            'product': self.a.pk, 'subject': 'New', 'message': 'Look', 'customer': [u.pk for u in people], **extra})

    def send(self, b):
        return self.client.post(reverse('manage:boost_send', args=[b.pk]), HTTP_X_REQUESTED_WITH='XMLHttpRequest').json()

    def test_every_customer_is_listed_even_without_an_order(self):
        never = User.objects.create_user('never', 'n@x.com', 'pw')
        User.objects.create_user('worker', 'w@x.com', 'pw', is_staff=True)
        User.objects.create_user('gone', 'g@x.com', 'pw', is_active=False)
        r = self.client.get(reverse('manage:boost_new'))
        self.assertContains(r, 'n@x.com')
        self.assertNotContains(r, 'w@x.com')
        self.assertNotContains(r, 'g@x.com')
        self.boost([never])
        self.send(ProductBoost.objects.get())
        self.assertEqual([m['to'] for m in self.sent], ['n@x.com'])
        self.assertIn('because you have a CraftX3D account', self.sent[0]['html'])

    def test_only_chosen_customers_get_it_in_small_batches(self):
        self.boost(self.people[:9])
        b = ProductBoost.objects.get()
        self.assertEqual((b.emails.count(), self.sent), (9, []))        # nothing goes before Send
        self.assertEqual(self.send(b)['waiting'], 1)
        self.assertEqual(self.send(b)['waiting'], 0)
        self.assertEqual(sorted(m['to'] for m in self.sent), [f'c{i}@x.com' for i in range(9)])
        self.send(b)
        self.assertEqual(len(self.sent), 9)
        self.assertIn('List-Unsubscribe', self.sent[0]['headers'])
        self.assertContains(self.client.get(reverse('manage:boosts')), 'Finished')

    def test_opened_and_bought_are_counted(self):
        self.boost(self.people[:2])
        b = ProductBoost.objects.get()
        self.send(b)
        row = b.emails.get(user=self.people[0])
        self.assertRedirects(self.client.get(f'/email/{row.token}/'), '/products/alpha/', fetch_redirect_response=False)
        self.order(self.people[0], 'pending', products=[self.a])
        n = self.client.get(reverse('manage:boost_detail', args=[b.pk])).context['n']
        self.assertEqual((n['sent'], n['opened'], n['n_bought']), (2, 1, 1))

    def test_stopping_offers_is_respected(self):
        self.boost(self.people[:2])
        b = ProductBoost.objects.get()
        row = b.emails.get(user=self.people[0])
        stop = f'/email/{row.token}/stop/'
        self.client.get(stop)
        self.assertFalse(UserProfile.objects.filter(no_offers=True).exists())      # opening the page changes nothing
        self.client.post(stop)
        self.assertEqual(self.send(b)['skipped'], 1)
        self.assertEqual([m['to'] for m in self.sent], ['c1@x.com'])
        self.boost([self.people[0]])
        self.assertEqual(ProductBoost.objects.count(), 1)
        self.client.post(stop, {'do': 'start'})
        self.assertFalse(UserProfile.objects.filter(no_offers=True).exists())

    def test_all_failing_stops_then_retry(self):
        self.ok = (False, 'limit')
        self.boost(self.people)
        b = ProductBoost.objects.get()
        d = self.send(b)
        self.assertTrue(d['stopped'])
        self.assertEqual((d['failed'], d['waiting']), (8, 2))
        self.ok = (True, None)
        self.client.post(reverse('manage:boost_retry', args=[b.pk]))
        self.send(b), self.send(b)
        self.assertEqual(len(self.sent), 10)

    def test_needs_product_customer_and_access(self):
        self.boost([])
        self.boost(self.people[:1], product='')
        self.assertFalse(ProductBoost.objects.exists())
        self.staff('sam', 'staff', {'orders': 'edit'})
        self.assertEqual(self.client.get(reverse('manage:boosts')).status_code, 403)
        self.assertEqual(self.client.get(reverse('manage:review_emails')).status_code, 403)
        self.staff('tom', 'staff', {'boost': 'view'})
        self.assertEqual(self.client.get(reverse('manage:boosts')).status_code, 200)
        self.boost(self.people[:1])
        self.assertFalse(ProductBoost.objects.exists())


@override_settings(**KEYS)
class CheckoutFormTests(Base):
    def test_errors_show_beside_their_field_and_keep_what_was_typed(self):
        self.add(self.a, 1)
        r = self.client.post('/checkout/', {**ADDR, 'email': 'not-an-email', 'city': 'Salem'})
        self.assertContains(r, 'class="ck-err"', count=1)
        self.assertContains(r, 'value="Salem"')
        self.assertFalse(Order.objects.exists())
