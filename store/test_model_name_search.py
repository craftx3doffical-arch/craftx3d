"""The "Model Name" row of a product's specifications can be searched everywhere."""
import importlib
from decimal import Decimal

from django.apps import apps
from django.core.cache import cache
from django.test import Client, TestCase

from manage_portal.models import ModelEstimate, StaffUser
from store.models import Category, Product, model_name_of


def specs(label='Model Name', value='CX-Lotus 12'):
    return [{'title': 'General', 'rows': [{'label': 'Brand', 'value': 'CraftX3D'}, {'label': label, 'value': value}]}]


class ModelNameSearchTests(TestCase):
    def setUp(self):
        cache.clear()
        self.cat = Category.objects.create(name='Lamps', slug='lamps')
        self.lamp = Product.objects.create(name='Tea Light Holder', category=self.cat, base_price=Decimal('199'), spec_groups=specs())
        self.other = Product.objects.create(name='Moon Lamp', category=self.cat, base_price=Decimal('899'))
        u = StaffUser(username='boss', full_name='Boss', role='owner', permissions={})
        u.set_password('pw123456')
        u.save()
        self.hub = Client()
        self.hub.post('/manage/login/', {'username': 'boss', 'password': 'pw123456', 'login_as': 'owner'})

    def test_model_name_is_read_from_the_specifications(self):
        self.assertEqual(self.lamp.model_name, 'CX-Lotus 12')
        self.assertEqual(self.other.model_name, '')
        for label in ('model name', ' MODEL  NAME ', 'Model', 'Model Number', 'Model No.'):
            self.assertEqual(model_name_of(specs(label, '  A  1 ')), 'A 1')
        for bad in (None, 'x', [1], [{'rows': 'x'}], [{'rows': [{'label': 'Model Name', 'value': ''}]}], specs('Material', 'PLA')):
            self.assertEqual(model_name_of(bad), '')
        self.assertEqual(model_name_of(specs(value='x' * 300)), 'x' * 200)
        # saving only the specifications still updates it
        self.lamp.spec_groups = specs(value='CX-Lotus 14')
        self.lamp.save(update_fields=['spec_groups'])
        self.lamp.refresh_from_db()
        self.assertEqual(self.lamp.model_name, 'CX-Lotus 14')
        # removing the row clears it
        self.lamp.spec_groups = []
        self.lamp.save()
        self.assertEqual(Product.objects.get(pk=self.lamp.pk).model_name, '')

    def test_existing_products_are_filled_in_by_the_migration(self):
        Product.objects.filter(pk=self.lamp.pk).update(model_name='')
        mig = importlib.import_module('store.migrations.0049_product_model_name')
        mig.fill(apps, None)
        self.assertEqual(Product.objects.get(pk=self.lamp.pk).model_name, 'CX-Lotus 12')

    def test_store_search_finds_the_model_name(self):
        self.assertContains(Client().get('/products/', {'q': 'cx-lotus'}), 'Tea Light Holder')
        self.assertNotContains(Client().get('/products/', {'q': 'cx-lotus'}), 'Moon Lamp')

    def test_seller_hub_searches_find_the_model_name(self):
        r = self.hub.get('/manage/products/', {'q': 'cx-lotus'})
        self.assertContains(r, 'Tea Light Holder')
        self.assertContains(r, 'Model: CX-Lotus 12')
        self.assertNotContains(r, '>Moon Lamp<')
        e = ModelEstimate.objects.create(name='Holder v2', file_name='h.stl', file_kind='stl', source='model', grams=8, minutes=25, weight_g=8, product=self.lamp)
        ModelEstimate.objects.create(name='Keychain', file_name='k.stl', file_kind='stl', source='model', grams=8, minutes=25, weight_g=8)
        r = self.hub.get('/manage/print-costs/', {'q': 'CX-LOTUS'})
        self.assertContains(r, 'Holder v2')
        self.assertContains(r, 'Model: CX-Lotus 12')
        self.assertNotContains(r, 'Keychain')
        page = self.hub.get(f'/manage/print-costs/{e.pk}/')
        self.assertContains(page, 'data-model="CX-Lotus 12"')
        # what a product name holds is shown as text, never as page code
        Product.objects.create(name='Odd', base_price=1, spec_groups=specs(value='<b>x</b>"'))
        page = self.hub.get(f'/manage/print-costs/{e.pk}/')
        self.assertContains(page, 'data-model="&lt;b&gt;x&lt;/b&gt;&quot;"')
        self.assertContains(self.hub.get('/manage/products/', {'q': '<b>'}), 'Model: &lt;b&gt;x&lt;/b&gt;&quot;')
