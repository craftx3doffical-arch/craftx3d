"""Store Settings saves safely, and its alert switches control the bell."""
from django.test import TestCase
from django.urls import reverse

from manage_portal.models import StaffUser
from store.models import Category, Product, StoreSettings

URL = '/manage/settings/'


class SettingsTests(TestCase):
    def setUp(self):
        boss = StaffUser(username='boss', full_name='Boss', role='owner')
        boss.set_password('pw123456')
        boss.save()
        self.client.post('/manage/login/', {'username': 'boss', 'password': 'pw123456', 'login_as': 'owner'})
        self.s = StoreSettings.objects.create(store_name='Old', free_delivery_above=999, standard_delivery_days=6, gift_wrap_price=50)

    def save(self, **data):
        r = self.client.post(URL, {'store_name': 'Shop', 'gift_wrap_price': '40', **data}, follow=True)
        self.s.refresh_from_db()
        return r

    def test_saves_and_leaves_fields_not_on_the_page_alone(self):
        self.assertEqual(self.client.get(URL).status_code, 200)
        self.save(gift_wrap_enabled='on', instagram_url='https://instagram.com/x', gst_number='22aaaaa0000a1z5', company_email='a@b.com', show_deals_section='on')
        s = self.s
        self.assertEqual((s.store_name, s.gift_wrap_price, s.gst_number, s.company_email, s.show_deals_section, s.show_suggested),
                         ('Shop', 40, '22AAAAA0000A1Z5', 'a@b.com', True, False))
        self.assertEqual((s.free_delivery_above, s.standard_delivery_days), (999, 6))

    def test_wrong_values_keep_the_old_one_and_say_so(self):
        r = self.save(gift_wrap_price='abc', instagram_url='javascript:alert(1)', company_email='nope')
        self.assertContains(r, 'The gift wrap price was not saved')
        self.assertEqual((self.s.store_name, self.s.gift_wrap_price, self.s.instagram_url, self.s.company_email), ('Shop', 50, '', ''))
        self.save(gift_wrap_price='0')
        self.assertEqual(self.s.gift_wrap_price, 0)

    def test_alert_switches_control_the_bell(self):
        Product.objects.create(name='Low', base_price=10, stock=1, low_stock_threshold=5, track_inventory=True, category=Category.objects.create(name='C'))
        self.save(low_stock_alerts='on')
        self.assertEqual(self.client.get(URL).context['bell']['total'], 1)
        self.assertContains(self.client.get(reverse('manage:dashboard')), 'low or out of stock')
        self.save()
        self.assertEqual(self.client.get(URL).context['bell']['total'], 0)
