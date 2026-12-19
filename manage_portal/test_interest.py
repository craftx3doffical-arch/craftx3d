"""Favourites & carts page and the dashboard lists (manage_portal/interest_views.py)."""
from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings

from manage_portal.models import StaffUser
from store.models import Cart, CartItem, Favorite, Product

UA = 'Mozilla/5.0 (Windows NT 10.0) Chrome/120'
AJAX = {'HTTP_X_REQUESTED_WITH': 'XMLHttpRequest'}
URL = '/manage/favourites-carts/'


@override_settings(PASSWORD_HASHERS=['django.contrib.auth.hashers.MD5PasswordHasher'])
class InterestTests(TestCase):
    def login(self, name, role, perms=None):
        u = StaffUser(username=name, role=role, permissions=perms or {})
        u.set_password('pw123456')
        u.save()
        c = Client()
        c.post('/manage/login/', {'username': name, 'password': 'pw123456', 'login_as': role})
        return c

    def setUp(self):
        self.owner = self.login('boss', 'owner')
        self.moon = Product.objects.create(name='Moon Lamp', base_price=400, stock=0, track_inventory=True)
        self.vase = Product.objects.create(name='Wave Vase', base_price=250, stock=9, track_inventory=True)
        self.asha = User.objects.create_user('asha', 'a@x.test', 'pw', first_name='Asha')
        self.ravi = User.objects.create_user('ravi', 'r@x.test', 'pw', first_name='Ravi')
        self.admin = User.objects.create_user('root', 'z@x.test', 'pw', is_staff=True)

    def rows(self, query=''):
        return {r['p'].name: r for r in self.owner.get(URL + query).context['rows']}

    def test_pages_open_with_no_data(self):
        for url in ('/manage/', URL, f'{URL}{self.moon.pk}/'):
            self.assertEqual(self.owner.get(url).status_code, 200, url)

    def test_real_shopper_actions_are_counted(self):
        shopper = Client(HTTP_USER_AGENT=UA)
        shopper.force_login(self.asha)
        self.assertTrue(shopper.post(f'/favorites/toggle/{self.moon.pk}/', **AJAX).json()['is_favorited'])
        buyer = Client(HTTP_USER_AGENT=UA)
        buyer.force_login(self.ravi)
        for data in ({'quantity': 2}, {'quantity': 1, 'buy_now': '1'}):
            self.assertTrue(buyer.post(f'/cart/add/{self.vase.pk}/', data, **AJAX).json()['success'])
        rows = self.rows()
        self.assertEqual((rows['Moon Lamp']['favs'], rows['Moon Lamp']['carts']), (1, 0))
        v = rows['Wave Vase']
        self.assertEqual((v['carts'], v['units'], v['adds'], int(v['value'])), (1, 2, 1, 500))     # Buy Now left out
        self.assertContains(self.owner.get(f'{URL}{self.moon.pk}/'), 'Asha')
        self.assertContains(self.owner.get(f'{URL}{self.vase.pk}/'), 'Ravi')
        dash = self.owner.get('/manage/').context['wanted']
        self.assertEqual([t['p'].name for t in dash['top_favs']], ['Moon Lamp'])
        self.assertEqual([t['p'].name for t in dash['top_carts']], ['Wave Vase'])
        shopper.post(f'/favorites/toggle/{self.moon.pk}/', **AJAX)
        self.assertNotIn('Moon Lamp', self.rows())

    def test_filters_sort_search_and_admin_left_out(self):
        for u in (self.asha, self.ravi, self.admin):
            Favorite.objects.create(user=u, product=self.moon)
            CartItem.objects.create(cart=Cart.objects.create(user=u), product=self.vase, unit_price=250)
        Favorite.objects.create(user=self.asha, product=self.vase)
        self.assertEqual(self.rows()['Moon Lamp']['favs'], 2)
        self.assertEqual(self.rows()['Wave Vase']['carts'], 2)
        self.assertEqual(list(self.rows('?show=nostock')), ['Moon Lamp'])
        self.assertEqual(list(self.rows('?show=carts')), ['Wave Vase'])
        self.assertEqual(list(self.rows('?sort=favs')), ['Moon Lamp', 'Wave Vase'])
        self.assertEqual(list(self.rows('?q=wave')), ['Wave Vase'])
        self.assertEqual(self.owner.get(URL + '?d=zz&sort=zz&show=zz&page=99').status_code, 200)

    def test_only_people_with_customer_access(self):
        yes = self.login('cu', 'staff', {'customers': 'view'})
        no = self.login('pr', 'staff', {'products': 'edit'})
        self.assertEqual(yes.get(URL).status_code, 200)
        self.assertNotEqual(no.get(URL).status_code, 200)
        self.assertIsNone(no.get('/manage/').context['wanted'])
        self.assertIsNotNone(yes.get('/manage/').context['wanted'])
