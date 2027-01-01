"""The store product card: Indian price format, rating pill, like button kept."""
from decimal import Decimal

from django.test import TestCase

from store.models import Category, Product, Review
from store.templatetags.store_extras import inr


class InrFilterTests(TestCase):
    def test_indian_grouping(self):
        self.assertEqual(inr(164900), '1,64,900')
        self.assertEqual(inr(Decimal('1233.1')), '1,233.10')
        self.assertEqual(inr(Decimal('64.9000')), '64.90')
        self.assertEqual(inr(999), '999')
        self.assertEqual(inr(10000000), '1,00,00,000')

    def test_bad_values_are_blank(self):
        for bad in (None, 'abc', float('nan'), float('inf')):
            self.assertEqual(inr(bad), '')


class ProductCardTests(TestCase):
    def setUp(self):
        cat = Category.objects.create(name='Decor', slug='decor')
        self.p = Product.objects.create(name='Hand Shelf', base_price=199800, compare_price=299800, category=cat)
        for _ in range(3):
            Review.objects.create(product=self.p, reviewer_name='x', rating=5, title='t', body='b',
                                  status=Review.STATUS_APPROVED)

    def test_card_shows_new_layout(self):
        html = self.client.get('/products/').content.decode()
        self.assertIn('pc-v2', html)
        self.assertIn('₹1,99,800', html)
        self.assertIn('₹2,99,800', html)
        self.assertIn('33% off', html)
        self.assertIn('(3)', html)
        self.assertIn('fav-btn', html)  # like button is still there
