"""The "Letters" customisation step: the customer types letters and pays a price for each one."""
import copy
from decimal import Decimal

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import TestCase

from manage_portal.checks import tidy_setup
from store.deals import refresh_item_price
from store.models import CartItem, Category, Product, letters_count, letters_only_ok

AJAX = {'HTTP_X_REQUESTED_WITH': 'XMLHttpRequest'}

SETUP = {
    'section_order': ['letters'],
    'sections': {
        'letters': {'enabled': True, 'title': 'Your Letters', 'charge': 'add', 'letters_only': True, 'lines': [
            {'label': 'Name', 'price_per_letter': 20, 'min_letters': 1, 'max_letters': 10, 'required': True},
            {'label': 'Second name', 'price_per_letter': 15, 'min_letters': 3, 'max_letters': 8, 'required': False},
        ]},
    },
}


class LetterCountTests(TestCase):
    def test_spaces_are_free(self):
        self.assertEqual(letters_count('RIYA'), 4)
        self.assertEqual(letters_count('A B  C'), 3)
        self.assertEqual(letters_count(''), 0)

    def test_vowel_signs_belong_to_their_letter(self):
        self.assertEqual(letters_count('சுமா'), 2)       # சு + மா
        self.assertEqual(letters_count('राम'), 2)        # रा + म
        self.assertTrue(letters_only_ok('சுமா 2'))

    def test_symbols_are_not_letters(self):
        self.assertFalse(letters_only_ok('RIYA@'))
        self.assertFalse(letters_only_ok('I ♥ U'))
        self.assertTrue(letters_only_ok('Riya 21'))

    def test_seller_hub_keeps_numbers_as_numbers(self):
        out = tidy_setup({'sections': {'letters': {'lines': [{'price_per_letter': '20', 'min_letters': '1', 'max_letters': 'x'}]}}})
        ln = out['sections']['letters']['lines'][0]
        self.assertEqual((ln['price_per_letter'], ln['min_letters'], ln['max_letters']), (20, 1, 0))


class LetterCartTests(TestCase):
    def setUp(self):
        cache.clear()
        self.client.force_login(User.objects.create_user('u', 'u@x.com', 'pw'))
        self.p = Product.objects.create(name='Mini Letters', slug='mini-letters', base_price=Decimal('299'),
                                        compare_price=Decimal('499'),
                                        category=Category.objects.create(name='Decor', slug='decor'),
                                        customization_type='field', customization_data=copy.deepcopy(SETUP))

    def add(self, **extra):
        return self.client.post(f'/cart/add/{self.p.pk}/', {'quantity': 1, **extra}, **AJAX)

    def set(self, **changes):
        cfg = copy.deepcopy(SETUP)
        cfg['sections']['letters'].update(changes)
        self.p.customization_data = cfg
        self.p.save()

    def test_letters_are_added_to_the_product_price(self):
        r = self.add(custom_letters_0='RIYA', unit_price='1')      # a price sent by the page is ignored
        self.assertTrue(r.json()['success'], r.content)
        item = CartItem.all_items.get()
        self.assertEqual(item.unit_price, Decimal('379'))          # 299 + 4 x 20
        self.assertEqual(item.customization_data['choices']['Name'], 'RIYA (4 letters)')
        self.assertEqual(item.customization_data['letters'], ['RIYA', ''])
        self.assertEqual(item.mrp, Decimal('579'))                  # M.R.P. moves with the letters

    def test_each_box_has_its_own_price(self):
        self.add(custom_letters_0='RIYA', custom_letters_1='RAM')
        self.assertEqual(CartItem.all_items.get().unit_price, Decimal('299') + 80 + 45)

    def test_letters_only_mode_five_letters_cost_100(self):
        self.set(charge='only')
        r = self.add(custom_letters_0='A B C D E')                 # spaces are free
        self.assertTrue(r.json()['success'], r.content)
        item = CartItem.all_items.get()
        self.assertEqual(item.unit_price, Decimal('100'))
        self.assertIsNone(item.mrp)

    def test_letters_only_mode_needs_some_letters(self):
        cfg = copy.deepcopy(SETUP)
        cfg['sections']['letters']['charge'] = 'only'
        for ln in cfg['sections']['letters']['lines']:
            ln['required'] = False
        self.p.customization_data = cfg
        self.p.save()
        r = self.add()
        self.assertFalse(r.json()['success'])
        self.assertFalse(CartItem.all_items.exists())

    def test_required_box_must_be_filled(self):
        r = self.add(custom_letters_0='   ')
        self.assertEqual(r.status_code, 400)
        self.assertIn('Name', r.json()['message'])

    def test_too_many_too_few_and_symbols_are_refused(self):
        for text, words in [('ABCDEFGHIJK', '10 letters or fewer'), ('RIYA@', 'only letters and numbers')]:
            r = self.add(custom_letters_0=text)
            self.assertEqual(r.status_code, 400, text)
            self.assertIn(words, r.json()['message'])
        r = self.add(custom_letters_0='RIYA', custom_letters_1='AB')
        self.assertIn('at least 3 letters', r.json()['message'])
        self.assertFalse(CartItem.all_items.exists())

    def test_symbols_allowed_when_the_seller_allows_them(self):
        self.set(letters_only=False)
        r = self.add(custom_letters_0='I♥U')
        self.assertTrue(r.json()['success'], r.content)
        self.assertEqual(CartItem.all_items.get().unit_price, Decimal('359'))

    def test_cart_follows_a_new_letter_price(self):
        self.add(custom_letters_0='RIYA')
        cfg = copy.deepcopy(SETUP)
        cfg['sections']['letters']['lines'][0]['price_per_letter'] = 25
        self.p.customization_data = cfg
        self.p.save()
        item = CartItem.all_items.get()
        self.assertTrue(refresh_item_price(item))
        self.assertEqual(item.unit_price, Decimal('399'))          # 299 + 4 x 25

    def test_step_switched_off_charges_nothing(self):
        self.set(enabled=False)
        r = self.add(custom_letters_0='RIYA')
        self.assertTrue(r.json()['success'])
        item = CartItem.all_items.get()
        self.assertEqual(item.unit_price, Decimal('299'))
        self.assertNotIn('letters', item.customization_data)

    def test_product_page_shows_the_letters_step(self):
        html = self.client.get(f'/products/{self.p.slug}/').content.decode()
        self.assertIn('"letters"', html)
        self.assertIn('price_per_letter', html)
