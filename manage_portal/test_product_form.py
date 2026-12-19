"""Blocks taken off the product form are gone from it, and saving keeps their old values."""
from django.test import TestCase
from django.urls import reverse

from manage_portal.models import StaffUser
from store.models import Category, Product


class RemovedBlocksTests(TestCase):
    def test_form_has_no_removed_blocks_and_saving_keeps_old_values(self):
        boss = StaffUser(username='boss', full_name='Boss', role='owner')
        boss.set_password('pw123456')
        boss.save()
        self.client.post('/manage/login/', {'username': 'boss', 'password': 'pw123456', 'login_as': 'owner'})
        cat = Category.objects.create(name='C', slug='c')
        rows = [{'label': 'Material', 'value': 'PLA'}]
        p = Product.objects.create(name='P', slug='p', category=cat, base_price=100, trust_badge_1='Mine',
                                   show_materials_table=True, materials_table_rows=rows, about_craft_text='Hi')
        edit = reverse('manage:product_edit', args=[p.pk])
        for url in (reverse('manage:product_add'), edit):
            r = self.client.get(url)
            self.assertContains(r, 'Short intro paragraph')
            for gone in ('Feature tick list', 'Trust badges', 'Small details table', 'bout our craft', 'MatRow', 'matRows'):
                self.assertNotContains(r, gone)
        self.client.post(edit, {'name': 'New', 'category': cat.pk, 'base_price': '120', 'stock': '5', 'is_active': 'on'})
        p.refresh_from_db()
        self.assertEqual((p.name, p.trust_badge_1, p.show_materials_table, p.materials_table_rows, p.about_craft_text),
                         ('New', 'Mine', True, rows, 'Hi'))
