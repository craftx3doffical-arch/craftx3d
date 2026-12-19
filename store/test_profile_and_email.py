"""Every order needs an email, and the profile page saves and checks its details."""
from django.contrib.auth.models import User
from django.test import override_settings

from store.models import Order, SavedAddress, UserProfile
from store.test_buy_now_and_limits import ADDR, Base, KEYS


@override_settings(**KEYS)
class OrderEmailTests(Base):
    def setUp(self):
        super().setUp()
        self.add(self.a, 1)

    def test_new_address_needs_an_email(self):
        r = self.client.post('/checkout/', {**ADDR, 'email': ''})
        self.assertContains(r, 'Enter your email.')
        self.assertFalse(Order.objects.exists())

    def test_saved_address_needs_an_email_and_keeps_the_choice(self):
        User.objects.filter(pk=self.user.pk).update(email='')
        one, two = [SavedAddress.objects.create(user=self.user, full_name=n, phone='9500000000', address_line1='1', city='C',
                                                state='Tamil Nadu', pincode='600001', is_default=n == 'One') for n in ('One', 'Two')]
        for data in ({}, {'email': ''}, {'email': 'nope'}):
            r = self.client.post('/checkout/', {'selected_address_id': two.pk, **data})
            self.assertContains(r, 'class="ck-err"', count=1)
            self.assertContains(r, f'value="{two.pk}" required checked')
            self.assertNotContains(r, f'value="{one.pk}" required checked')
        self.assertFalse(Order.objects.exists())
        self.client.post('/checkout/', {'selected_address_id': two.pk, 'email': 'me@x.com'})
        self.assertEqual(Order.objects.get().email, 'me@x.com')
        self.add(self.a, 1)
        self.assertContains(self.client.get('/checkout/'), 'value="me@x.com"')      # remembered next time


class ProfileTests(Base):
    URL = '/accounts/profile/'
    OK = {'full_name': 'Asha Devi K', 'phone': '9500000001', 'city': 'Salem', 'has_offers': '1'}

    def test_saves_details_and_offer_choice(self):
        self.assertRedirects(self.client.post(self.URL, {**self.OK, 'email': 'hack@x.com'}), self.URL)
        self.user.refresh_from_db()
        p = UserProfile.objects.get(user=self.user)
        self.assertEqual((self.user.first_name, self.user.last_name, self.user.email), ('Asha', 'Devi K', 'u@x.com'))
        self.assertEqual((p.phone, p.city, p.no_offers), ('9500000001', 'Salem', True))
        self.client.post(self.URL, {**self.OK, 'offers': 'on'})
        self.assertFalse(UserProfile.objects.get(user=self.user).no_offers)

    def test_mistakes_show_beside_the_field_and_nothing_is_saved(self):
        other = User.objects.create_user('v', 'v@x.com', 'pw')
        UserProfile.objects.update_or_create(user=other, defaults={'phone': '9500000009'})
        for phone, text in (('123', 'valid 10-digit'), ('9500000009', 'already used')):
            r = self.client.post(self.URL, {**self.OK, 'phone': phone})
            self.assertContains(r, text)
            self.assertContains(r, 'value="Asha Devi K"')
        self.user.refresh_from_db()
        self.assertEqual(self.user.first_name, '')

    def test_account_without_email_can_add_one_once(self):
        User.objects.create_user('v', 'v@x.com', 'pw')
        User.objects.filter(pk=self.user.pk).update(email='')
        self.assertContains(self.client.post(self.URL, {**self.OK, 'email': 'V@x.com'}), 'already used')
        self.client.post(self.URL, {**self.OK, 'email': 'new@x.com'})
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, 'new@x.com')
