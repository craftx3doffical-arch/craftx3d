"""A "Select the Model" setup with only empty rows is not shown, so it must not block Buy Now or Add to cart."""
import copy
import io
import json
from decimal import Decimal

from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from PIL import Image

from manage_portal.models import StaffUser
from store.models import CartItem, Category, Product, model_options

AJAX = {'HTTP_X_REQUESTED_WITH': 'XMLHttpRequest'}

# The setup of the phone stand from the report: photos, details, colour, size, note, personalise
# and a switched-on "Select the Model" whose only option was left empty.
SETUP = {
    'section_order': ['photo', 'text_fields', 'select_model', 'size_options', 'suggestion_box'],
    'sections': {
        'photo': {'enabled': True, 'slots': [{'label': 'Photo 1', 'required': True}, {'label': 'Photo 2', 'required': True}]},
        'text_fields': {'enabled': True, 'fields': [{'label': 'Field 1', 'required': True, 'max_chars': 50},
                                                     {'label': 'Field 2', 'required': True, 'max_chars': 50}]},
        'select_model': {'enabled': True, 'title': 'Select the Model', 'options': ['', '  ']},
        'size_options': {'enabled': True, 'title': 'Select Size', 'sizes': [{'label': '4 ich', 'extra_price': 0}]},
        'suggestion_box': {'enabled': True, 'title': 'Special Instructions'},
    },
}


def photo(name='p.webp'):
    b = io.BytesIO()
    Image.new('RGB', (20, 20), (90, 90, 90)).save(b, 'WEBP')
    return SimpleUploadedFile(name, b.getvalue(), content_type='image/webp')


class ModelChoiceTests(TestCase):
    def setUp(self):
        cache.clear()
        self.client.force_login(User.objects.create_user('u', 'u@x.com', 'pw'))
        self.p = Product.objects.create(name='Foldable Small Smartphone Stand', slug='stand', base_price=Decimal('299'),
                                        category=Category.objects.create(name='Stands', slug='stands'),
                                        customization_type='field', customization_data=copy.deepcopy(SETUP))

    def add(self, **extra):
        data = {'quantity': 1, 'custom_photo_0': photo(), 'custom_photo_1': photo(), 'custom_field_0': 'fe', 'custom_field_1': 'ew',
                'custom_size': '4 ich', 'custom_suggestion': 'fsd', **extra}
        return self.client.post(f'/cart/add/{self.p.pk}/', data, **AJAX)

    def test_empty_model_rows_do_not_block_the_order(self):
        r = self.add()
        self.assertEqual(r.status_code, 200, r.content)
        self.assertTrue(r.json()['success'])
        item = CartItem.all_items.get()
        self.assertNotIn('Select the Model', item.customization_data['choices'])
        self.assertEqual(item.customization_data['choices']['Field 1'], 'fe')

    def test_real_models_are_still_required_and_checked(self):
        setup = copy.deepcopy(SETUP)
        setup['sections']['select_model']['options'] = ['iPhone 15', '', 'Galaxy S24', 'iphone 15']
        Product.objects.filter(pk=self.p.pk).update(customization_data=setup)
        r = self.add()
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.json()['message'], 'Please complete: Select the Model')
        self.assertEqual(self.add(custom_model='Nokia 3310').status_code, 400)     # not one of the choices
        r = self.add(custom_model='  galaxy   s24 ')
        self.assertTrue(r.json()['success'])
        self.assertEqual(CartItem.all_items.get().customization_data['choices']['Select the Model'], 'galaxy s24')

    def test_model_options(self):
        self.assertEqual(model_options({'options': ['', ' iPhone  15 ', 'iphone 15', 7, None, {'x': 1}, 'Pixel']}), ['iPhone 15', '7', 'Pixel'])
        for bad in (None, 'x', {}, {'options': None}, {'options': []}, {'options': ['', '   ']}):
            self.assertEqual(model_options(bad), [])

    def test_seller_hub_saves_no_empty_rows(self):
        boss = StaffUser(username='boss', full_name='Boss', role='owner')
        boss.set_password('pw123456')
        boss.save()
        hub = self.client_class()
        hub.post('/manage/login/', {'username': 'boss', 'password': 'pw123456', 'login_as': 'owner'})
        setup = copy.deepcopy(SETUP)
        setup['sections']['select_model']['options'] = ['', 'Round', ' ', 'round', 'Square']
        hub.post(f'/manage/products/{self.p.pk}/edit/', {
            'name': self.p.name, 'category': self.p.category_id, 'base_price': '299', 'stock': '5', 'is_active': 'on',
            'customization_type': 'field', 'customization_data': json.dumps(setup)})
        self.p.refresh_from_db()
        self.assertEqual(self.p.customization_data['sections']['select_model']['options'], ['Round', 'Square'])
