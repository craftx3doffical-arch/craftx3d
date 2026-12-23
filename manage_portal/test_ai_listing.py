"""Add with AI: a 3D file and a name become a product listing to check. The AI is faked here."""
import json
from datetime import timedelta
from decimal import Decimal
from html.parser import HTMLParser
from types import SimpleNamespace
from unittest import mock

import anthropic
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, override_settings
from django.utils import timezone

from manage_portal import listing_ai, render3d
from manage_portal.models import ApprovalRequest, Filament, ModelEstimate, ProductDraft, StaffUser
from manage_portal.test_costing import stl
from store.models import Category, Product

LISTING = {
    'title': 'Cube Desk Organiser', 'looks_like': 'A plain cube with flat sides.', 'category': 'Desk',
    'short_description': 'A neat cube for your desk.', 'description': 'Holds small things.\n\nPrinted in PLA.',
    'highlights': [{'icon': 'ruler', 'text': 'Compact 2 cm cube'}, {'icon': 'rocket', 'text': 'Unknown icon becomes a tick'}, {'icon': 'star', 'text': '  '}],
    'specs': [{'label': 'Material', 'value': 'PLA'}, {'label': 'Dimensions', 'value': '2.0 x 2.0 x 2.0 cm'}, {'label': '', 'value': 'dropped'}],
    'know_points': [{'title': 'Made to order', 'text': 'Printed after you order.'}],
    'keywords': ['Desk Organiser', 'desk organiser', 'pen stand', 'x' * 60],
}


class Fake:
    """Stands in for anthropic.Anthropic(): answers in turn, and remembers each request."""
    def __init__(self, *answers):
        self.answers, self.calls = list(answers), []
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self.create))

    def create(self, **kw):
        self.calls.append(kw)
        a = self.answers.pop(0)
        if isinstance(a, Exception):
            raise a
        stop, data = a if isinstance(a, tuple) else ('end_turn', a)
        return SimpleNamespace(stop_reason=stop, content=[SimpleNamespace(type='thinking', thinking=''), SimpleNamespace(type='text', text=json.dumps(data))])


class Form(HTMLParser):
    """The fields of one form, as a browser would send them."""
    def __init__(self, form_id):
        super().__init__()
        self.id, self.inside, self.data, self.select, self.textarea = form_id, False, [], None, None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == 'form':
            self.inside = a.get('id') == self.id
        if not self.inside or 'disabled' in a:
            return
        if tag == 'input' and a.get('name') and (a.get('type') not in ('checkbox', 'radio') or 'checked' in a):
            self.data.append((a['name'], a.get('value', 'on' if a.get('type') == 'checkbox' else '')))
        elif tag == 'select' and a.get('name'):
            self.select = [a['name'], None, None]
        elif tag == 'option' and self.select:
            if self.select[2] is None:
                self.select[2] = a.get('value', '')
            if 'selected' in a:
                self.select[1] = a.get('value', '')
        elif tag == 'textarea' and a.get('name'):
            self.textarea = [a['name'], '']

    def handle_data(self, d):
        if self.textarea:
            self.textarea[1] += d

    def handle_endtag(self, tag):
        if tag == 'form':
            self.inside = False
        elif tag == 'select' and self.select:
            self.data.append((self.select[0], self.select[1] if self.select[1] is not None else self.select[2]))
            self.select = None
        elif tag == 'textarea' and self.textarea:
            self.data.append(tuple(self.textarea))
            self.textarea = None


def form_of(page, form_id='aiForm'):
    f = Form(form_id)
    f.feed(page.content.decode())
    out = {}
    for k, v in f.data:
        out.setdefault(k, []).append(v)
    return out


@override_settings(ANTHROPIC_API_KEY='test-key')
class AddWithAITests(TestCase):
    def setUp(self):
        cache.clear()
        listing_ai.RUN_IN_BACKGROUND = False
        self.owner = self.sign_in('boss', 'owner', {})
        Filament.objects.create(name='PLA', price_per_kg=1000, density=Decimal('1.24'), is_default=True)
        self.desk = Category.objects.create(name='Desk', slug='desk')

    def tearDown(self):
        listing_ai.RUN_IN_BACKGROUND = True

    def sign_in(self, name, role, perms):
        u = StaffUser(username=name, full_name=name.title(), role=role, permissions=perms)
        u.set_password('pw123456')
        u.save()
        c = Client()
        c.post('/manage/login/', {'username': name, 'password': 'pw123456', 'login_as': role})
        return c

    def start(self, fake, c=None, fname='cube.stl', data=None, **kw):
        post = {'model': SimpleUploadedFile(fname, data or stl()), 'name': 'Cube', 'licence_ok': 'on', 'notes': 'Matte  black', **kw}
        with mock.patch('anthropic.Anthropic', return_value=fake):
            return (c or self.owner).post('/manage/products/ai/', post)

    def test_owner_file_to_listing_to_product(self):
        fake = Fake(LISTING)
        r = self.start(fake)
        d = ProductDraft.objects.get()
        self.assertRedirects(r, f'/manage/products/ai/{d.pk}/')
        self.assertEqual((d.status, d.given_name, d.notes, d.created_by, len(d.previews)), ('ready', 'Cube', 'Matte black', 'Boss', 2))
        self.assertEqual((d.estimate.name, d.estimate.weight_g), ('Cube', 4))
        # what the AI was asked
        kw = fake.calls[0]
        self.assertEqual((kw['model'], kw['fallbacks'], kw['betas'], kw['max_tokens'], kw['output_config']['effort']),
                         ('claude-opus-5-6', 'default', ['server-side-fallback-2026-07-01'], 16000, 'medium'))
        self.assertNotIn('thinking', kw)
        self.assertEqual(kw['output_config']['format']['schema']['properties']['category']['enum'], ['', 'Desk'])
        parts = kw['messages'][0]['content']
        self.assertEqual([p['source']['media_type'] for p in parts if p['type'] == 'image'], ['image/jpeg', 'image/jpeg'])
        text = parts[-1]['text']
        for bit in ('Product name from the seller: Cube', 'Seller notes: Matte black', 'Size: 2.0 x 2.0 x 2.0 cm', 'about 4 g', 'Material (filament): PLA', 'Store categories: Desk'):
            self.assertIn(bit, text)
        # tidied answer
        res = d.result
        self.assertEqual([h['icon'] for h in res['highlights']], ['ruler', 'check-circle'])
        self.assertEqual(len(res['specs']), 2)
        self.assertEqual(res['keywords'], 'desk organiser, pen stand, ' + 'x' * 40)
        # the review page, posted exactly as drawn
        page = self.owner.get(r.url)
        for bit in ('Cube Desk Organiser', 'A plain cube with flat sides.', 'Suggested from Print costs', 'Add product', 'data:image/jpeg;base64,'):
            self.assertContains(page, bit)
        form = form_of(page)
        self.assertEqual(form['category'], [str(self.desk.pk)])
        r = self.owner.post('/manage/products/add/', form)
        self.assertRedirects(r, '/manage/products/', fetch_redirect_response=False)
        p = Product.objects.get()
        self.assertEqual((p.name, p.category, p.estimated_weight_g, p.is_active, p.track_inventory, p.short_description, p.show_short_description),
                         ('Cube Desk Organiser', self.desk, 4, True, False, 'A neat cube for your desk.', True))
        self.assertEqual(p.highlights, [{'icon': 'ruler', 'text': 'Compact 2 cm cube'}, {'icon': 'check-circle', 'text': 'Unknown icon becomes a tick'}])
        self.assertEqual(p.spec_groups, [{'title': '', 'rows': [{'label': 'Material', 'value': 'PLA'}, {'label': 'Dimensions', 'value': '2.0 x 2.0 x 2.0 cm'}]}])
        self.assertEqual(p.know_points, [{'title': 'Made to order', 'text': 'Printed after you order.'}])
        self.assertTrue(p.base_price > 0 and p.show_highlights and p.show_specs and p.show_know)
        self.assertFalse(p.images.exists())
        d.refresh_from_db()
        self.assertEqual((d.status, d.product, ModelEstimate.objects.get().product), ('used', p, p))
        self.assertContains(self.owner.get(f'/manage/products/ai/{d.pk}/'), 'Added as a product')
        # customers find it by a search word and see the weight
        self.assertContains(Client().get('/products/?search=pen+stand'), 'Cube Desk Organiser')
        self.assertContains(Client().get(f'/products/{p.slug}/'), 'Estimated weight')

    def test_staff_listing_waits_for_the_owner(self):
        staff = self.sign_in('pat', 'staff', {'products': 'edit'})
        self.start(Fake(LISTING), c=staff)
        d = ProductDraft.objects.get()
        page = staff.get(f'/manage/products/ai/{d.pk}/')
        self.assertNotContains(page, 'Suggested from Print costs')           # no Print costs access: no cost or profit shown
        self.assertContains(page, 'Send to owner for approval')
        form = form_of(page)
        self.assertEqual(form['base_price'], [''])
        form['base_price'] = ['499']
        staff.post('/manage/products/add/', form, HTTP_REFERER=f'/manage/products/ai/{d.pk}/')
        self.assertFalse(Product.objects.exists())
        req = ApprovalRequest.objects.get()
        self.assertEqual((req.action, req.url_name), ('create', 'product_add'))
        self.assertContains(staff.get(f'/manage/products/ai/{d.pk}/'), 'Sent to the owner')
        page = self.owner.get(f'/manage/approvals/{req.pk}/')
        self.owner.post(f'/manage/approvals/{req.pk}/decide/', {'decision': 'approve', 'sig': page.context['sig']})
        staff.post(f'/manage/approvals/{req.pk}/live/')
        p = Product.objects.get()
        d.refresh_from_db()
        self.assertEqual((p.name, p.base_price, d.status, d.product), ('Cube Desk Organiser', Decimal('499.00'), 'used', p))

    def test_uploads_that_are_refused(self):
        for post, why in (({'licence_ok': ''}, 'may sell prints'), ({'name': ' '}, 'Give the product a name'),
                          ({'fname': 'a.gcode'}, 'STL, 3MF or OBJ'), ({'fname': 'a.png'}, 'STL, 3MF or OBJ')):
            post = dict(post)
            fname = post.pop('fname', 'cube.stl')
            data = {'model': SimpleUploadedFile(fname, stl()), 'name': 'Cube', 'licence_ok': 'on', **post}
            data = {k: v for k, v in data.items() if v != ''}
            self.assertContains(self.owner.post('/manage/products/ai/', data, follow=True), why)
        self.assertContains(self.owner.post('/manage/products/ai/', {'name': 'Cube', 'licence_ok': 'on'}, follow=True), 'Choose the 3D file')
        with override_settings(ANTHROPIC_API_KEY=''):
            self.assertContains(self.owner.get('/manage/products/ai/'), 'not turned on yet')
            self.start(Fake())
        self.assertFalse(ProductDraft.objects.exists())

    def test_ai_problems_are_explained_and_can_be_retried(self):
        resp = SimpleNamespace(status_code=429, headers={}, request=SimpleNamespace(method='POST', url='https://api.anthropic.com/v1/messages'))
        self.start(Fake(anthropic.RateLimitError('busy', response=resp, body=None)))
        d = ProductDraft.objects.get()
        self.assertEqual((d.status, d.error), ('failed', 'The AI is busy right now. Try again in a minute.'))
        self.assertTrue(d.can_retry)
        self.assertContains(self.owner.get(f'/manage/products/ai/{d.pk}/'), 'Try again')
        for answer, why in ((('refusal', {}), 'would not write'), (('max_tokens', {}), 'did not finish'),
                            (('schema_enforcement_failed', {}), 'did not fit'), ({'title': '', 'description': ''}, 'was empty')):
            extra = [answer] * (2 if answer[0] == 'schema_enforcement_failed' else 1) if isinstance(answer, tuple) else [answer]
            with mock.patch('anthropic.Anthropic', return_value=Fake(*extra)):
                self.owner.post(f'/manage/products/ai/{d.pk}/retry/')
            d.refresh_from_db()
            self.assertIn(why, d.error)
        fake = Fake(('schema_enforcement_failed', {}), LISTING)            # one bad answer is asked again
        with mock.patch('anthropic.Anthropic', return_value=fake):
            self.owner.post(f'/manage/products/ai/{d.pk}/retry/')
        d.refresh_from_db()
        self.assertEqual((d.status, len(fake.calls), ModelEstimate.objects.count()), ('ready', 2, 1))   # retry does not measure again

    def test_bad_file_stuck_draft_and_discard(self):
        self.start(Fake(), data=b'junk junk')
        d = ProductDraft.objects.get()
        self.assertEqual(d.status, 'failed')
        self.assertIn('could not be read', d.error)
        self.assertFalse(d.can_retry)
        self.assertContains(self.owner.post(f'/manage/products/ai/{d.pk}/retry/', follow=True), 'upload it again')
        ProductDraft.objects.filter(pk=d.pk).update(status='working', started_at=timezone.now() - timedelta(minutes=10))
        self.assertEqual(self.owner.get(f'/manage/products/ai/{d.pk}/?state=1').json()['status'], 'failed')
        self.assertContains(self.owner.get(f'/manage/products/ai/{d.pk}/'), 'stopped before it finished')
        self.owner.post(f'/manage/products/ai/{d.pk}/discard/')
        self.assertFalse(ProductDraft.objects.exists())

    def test_ai_text_is_shown_as_text(self):
        evil = dict(LISTING, title='<script>alert(1)</script>', looks_like='<img src=x onerror=alert(1)>')
        self.start(Fake(evil))
        page = self.owner.get(f'/manage/products/ai/{ProductDraft.objects.get().pk}/').content.decode()
        self.assertNotIn('<script>alert(1)', page)
        self.assertNotIn('<img src=x', page)

    def test_who_may_use_it(self):
        self.start(Fake(LISTING))
        d = ProductDraft.objects.get()
        nobody = self.sign_in('nob', 'staff', {'orders': 'edit'})
        for url in ('/manage/products/ai/', f'/manage/products/ai/{d.pk}/'):
            self.assertEqual(nobody.get(url).status_code, 403, url)
        viewer = self.sign_in('val', 'staff', {'products': 'view'})
        self.assertNotContains(viewer.get('/manage/products/ai/'), 'Write the listing')
        self.start(Fake(LISTING), c=viewer)
        viewer.post(f'/manage/products/ai/{d.pk}/discard/')
        self.assertEqual(ProductDraft.objects.count(), 1)                    # view only: nothing changes
        self.assertEqual(Client().get('/manage/products/ai/').status_code, 302)
        self.assertContains(self.owner.get('/manage/products/'), 'Add with AI')

    def test_previews_are_small_jpegs(self):
        from manage_portal import model3d
        pics = render3d.previews(model3d.read('a.stl', stl(), keep=listing_ai.KEEP_TRIANGLES)['tris'])
        self.assertEqual([label for label, _ in pics], ['Front', 'Back'])
        self.assertTrue(all(jpg[:2] == b'\xff\xd8' and len(jpg) < 200000 for _, jpg in pics))


class ModelListTests(TestCase):
    def setUp(self):
        cache.clear()
        self.owner = AddWithAITests.sign_in(None, 'boss', 'owner', {})

    def make(self, n):
        return [ModelEstimate.objects.create(name=f'M{i}', file_name='m.stl', file_kind='stl', source='model', grams=10) for i in range(n)]

    def test_edit_remove_and_bulk_remove(self):
        a, b, c = self.make(3)
        page = self.owner.get('/manage/print-costs/')
        for bit in (f'/manage/print-costs/{a.pk}/delete/', 'cmBulk', '> Edit</a>', 'Remove'):
            self.assertContains(page, bit)
        self.owner.post('/manage/print-costs/remove/', {'pk': [a.pk, b.pk]})
        self.assertEqual(list(ModelEstimate.objects.values_list('name', flat=True)), ['M2'])
        self.assertContains(self.owner.post('/manage/print-costs/remove/', {}, follow=True), 'Tick the models')
        staff = AddWithAITests.sign_in(None, 'ed', 'staff', {'costing': 'edit'})
        self.assertContains(staff.get('/manage/print-costs/'), 'Ask owner to remove')
        staff.post('/manage/print-costs/remove/', {'pk': [c.pk]})
        self.assertTrue(ModelEstimate.objects.filter(pk=c.pk).exists())       # waits for the owner
        req = ApprovalRequest.objects.get()
        self.assertEqual(req.action, 'delete')
        viewer = AddWithAITests.sign_in(None, 'val', 'staff', {'costing': 'view'})
        self.assertNotIn('id="cmBulk"', viewer.get('/manage/print-costs/').content.decode())
        viewer.post('/manage/print-costs/remove/', {'pk': [c.pk]})
        self.assertTrue(ModelEstimate.objects.filter(pk=c.pk).exists())
