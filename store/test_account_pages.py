"""Your Account pages: Back works normally, each page leads back to Your Account, the You tab stays lit."""
from django.contrib.auth.models import User
from django.test import TestCase

from store.models import SavedAddress


class AccountPagesTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('asha', 'a@x.com', 'pw', first_name='Asha')
        self.client.force_login(self.user)

    def test_your_orders_does_not_force_back_to_home(self):
        html = self.client.get('/my-orders/').content.decode()
        self.assertNotIn('ordersGuard', html)
        self.assertIn("sessionStorage.getItem('cxAfterOrder')", html)     # only straight after paying

    def test_every_page_has_a_way_back_to_your_account(self):
        a = SavedAddress.objects.create(user=self.user, full_name='Asha', phone='9500000000', address_line1='1 St', city='Salem', state='Tamil Nadu', pincode='636001')
        for url, here in (('/accounts/profile/', 'Your Profile'), ('/addresses/', 'Your Addresses'), ('/addresses/add/', 'New address'),
                          (f'/addresses/{a.pk}/edit/', 'Edit address'), ('/favorites/', 'Your Wishlist'), ('/my-orders/', 'Your Orders')):
            r = self.client.get(url)
            self.assertContains(r, 'aria-label="Breadcrumb"><a href="/account/">Your Account</a>', msg_prefix=url)
            self.assertContains(r, here, msg_prefix=url)
            self.assertRegex(r.content.decode(), r'class="bn-item active">\s*<svg[^>]*>\s*<circle cx="12" cy="8"', msg=url)

    def test_default_address_comes_first_and_add_tile_is_shown(self):
        SavedAddress.objects.create(user=self.user, full_name='Other', phone='9500000001', address_line1='2 St', city='Salem', state='Tamil Nadu', pincode='636001')
        SavedAddress.objects.create(user=self.user, full_name='Home', phone='9500000002', address_line1='3 St', city='Salem', state='Tamil Nadu', pincode='636001', is_default=True)
        html = self.client.get('/addresses/').content.decode()
        self.assertIn('pr-ad-new', html)
        self.assertLess(html.index('Default address'), html.index('Other'))
