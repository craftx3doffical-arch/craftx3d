"""Add with AI: a 3D file and a name become a product listing to check. The AI is faked here."""
import json
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest import mock

import openai
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, override_settings
from django.utils import timezone

from manage_portal import listing_ai, render3d
from manage_portal.models import ApprovalRequest, Filament, ModelEstimate, ProductDraft, StaffUser
from manage_portal.test_costing import CUBE_F, CUBE_V, stl
from store.models import Category, Product

LISTING = {
    'title': 'Cube Desk Organiser', 'looks_like': 'A plain cube with flat sides.', 'category': 'Desk',
    'short_description': 'A neat cube for your desk.',
    'highlights': [{'icon': 'ruler', 'text': 'Compact 2 cm cube'}, {'icon': 'rocket', 'text': 'Unknown icon becomes a tick'}, {'icon': 'star', 'text': '  '}],
    'spec_groups': [{'title': 'General', 'rows': [{'label': 'Brand', 'value': 'Guessed'}, {'label': 'Model Name', 'value': 'Cube'}, {'label': 'Material', 'value': 'PLA'}, {'label': '', 'value': 'dropped'}]},
                    {'title': 'Dimensions', 'rows': [{'label': 'Width', 'value': 'guessed 9 cm'}]},
                    {'title': 'In the Box', 'rows': [{'label': 'Sales Package', 'value': '1 x Desk Organiser'}]}],
    'generic_name': 'Desk Organiser',
    'know_points': [{'title': 'Made to order', 'text': 'Printed after you order.'}],
    'sections': [{'title': 'Product description', 'text': 'Holds small things.\n\n\n\nPrinted in PLA.'}, {'title': 'Care instructions', 'text': 'Wipe with a dry cloth.'}],
    'keywords': ['Desk Organiser', 'desk organiser', 'pen stand', 'x' * 60],
}


def browser_post(fill, category_pk, price=None):
    """What the product form sends after Fill with AI has filled it in (see pfFill in product_form.html)."""
    r = fill['listing']
    post = {'name': r['title'], 'category': str(category_pk), 'base_price': price or fill['price'] or '', 'info_blocks': '1', 'ai_draft': str(fill['pk']),
            'estimated_weight_g': str(fill['weight'] or ''), 'short_description': r['short_description'], 'show_short_description': 'on',
            'search_keywords': r['keywords'], 'show_highlights': 'on', 'show_specs': 'on', 'show_manufacturer': 'on', 'show_know': 'on',
            'is_active': 'on', 'customization_type': 'none', 'max_order_quantity': '10',
            'hl_icon[]': [h['icon'] for h in r['highlights']], 'hl_text[]': [h['text'] for h in r['highlights']],
            'spec_group[]': [f'g{i}' for i, _ in enumerate(r['spec_groups'])],
            'mf_label[]': ['Generic Name', 'Country of Origin'], 'mf_value[]': [r['generic_name'], 'India'],
            'kb_title[]': [k['title'] for k in r['know_points']], 'kb_text[]': [k['text'] for k in r['know_points']]}
    for i, g in enumerate(r['spec_groups']):
        post[f'spec_gtitle_g{i}'] = g['title']
        post[f'spec_label_g{i}[]'] = [x['label'] for x in g['rows']]
        post[f'spec_value_g{i}[]'] = [x['value'] for x in g['rows']]
    for i, x in enumerate(r['sections'], 1):
        post[f'extra_title_{i}'], post[f'extra_content_{i}'] = x['title'], x['text']
    return post


class Fake:
    """Stands in for openai.OpenAI(): answers in turn, and remembers each request."""
    def __init__(self, *answers):
        self.answers, self.calls = list(answers), []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

    def create(self, **kw):
        self.calls.append(kw)
        a = self.answers.pop(0)
        if isinstance(a, Exception):
            raise a
        stop, data = a if isinstance(a, tuple) else ('stop', a)
        refusal = 'I cannot help with that.' if stop == 'refusal' else None
        msg = SimpleNamespace(content=None if refusal else getattr(self, 'text', None) or json.dumps(data), refusal=refusal)
        return SimpleNamespace(choices=[SimpleNamespace(finish_reason='stop' if refusal else stop, message=msg)])


@override_settings(AI_API_KEY='test-key', AI_MODEL='gpt-test', AI_PROVIDER='OpenAI', AI_BASE_URL=None)
class AddWithAITests(TestCase):
    def setUp(self):
        cache.clear()
        listing_ai.RUN_IN_BACKGROUND = False
        listing_ai._formats.clear(); listing_ai._tired.clear(); listing_ai._picked.clear()
        self.slept = []
        listing_ai._sleep = self.slept.append
        self.owner = self.sign_in('boss', 'owner', {})
        Filament.objects.create(name='PLA', price_per_kg=1000, density=Decimal('1.24'), is_default=True)
        self.desk = Category.objects.create(name='Desk', slug='desk')

    def tearDown(self):
        listing_ai.RUN_IN_BACKGROUND = True
        import time
        listing_ai._sleep = time.sleep

    def sign_in(self, name, role, perms):
        u = StaffUser(username=name, full_name=name.title(), role=role, permissions=perms)
        u.set_password('pw123456')
        u.save()
        c = Client()
        c.post('/manage/login/', {'username': name, 'password': 'pw123456', 'login_as': role})
        return c

    def start(self, fake, c=None, fname='cube.stl', data=None, **kw):
        post = {'model': SimpleUploadedFile(fname, data or stl()), 'name': 'Cube', 'licence_ok': 'on', 'notes': 'Matte  black', **kw}
        with mock.patch('openai.OpenAI', return_value=fake):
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
        fmt = kw['response_format']
        self.assertIn('The seller\'s notes come first', kw['messages'][0]['content'])
        self.assertEqual((kw['model'], fmt['type'], fmt['json_schema']['strict'], kw['messages'][0]['role']), ('gpt-test', 'json_schema', True, 'system'))
        self.assertEqual(fmt['json_schema']['schema']['properties']['category']['enum'], ['', 'Desk'])
        parts = kw['messages'][1]['content']
        self.assertEqual([p['image_url']['url'][:23] for p in parts if p['type'] == 'image_url'], ['data:image/jpeg;base64,'] * 2)
        text = parts[-1]['text']
        for bit in ('Product name from the seller: Cube', 'Seller notes: Matte black', 'Size: 2.0 x 2.0 x 2.0 cm', 'about 4 g', 'Material (filament): PLA', 'Store categories: Desk',
                    'Follow the seller notes exactly: Matte black'):
            self.assertIn(bit, text)
        # tidied answer, with the store's brand and the measured size put in by us
        res = d.result
        self.assertEqual([h['icon'] for h in res['highlights']], ['ruler', 'check-circle'])
        self.assertEqual(res['spec_groups'], [
            {'title': 'General', 'rows': [{'label': 'Brand', 'value': 'CraftX3D'}, {'label': 'Model Name', 'value': 'Cube'}, {'label': 'Material', 'value': 'PLA'}]},
            {'title': 'Dimensions', 'rows': [{'label': 'Width', 'value': '2.0 cm'}, {'label': 'Depth', 'value': '2.0 cm'}, {'label': 'Height', 'value': '2.0 cm'}, {'label': 'Weight', 'value': 'About 4 g'}]},
            {'title': 'In the Box', 'rows': [{'label': 'Sales Package', 'value': '1 x Desk Organiser'}]}])
        self.assertEqual(res['sections'][0]['text'], 'Holds small things.\n\nPrinted in PLA.')
        self.assertEqual((res['generic_name'], res['keywords']), ('Desk Organiser', 'desk organiser, pen stand, ' + 'x' * 40))
        # the draft page sums it up and opens the full product form, which gets the listing to fill in
        page = self.owner.get(r.url)
        for bit in ('Cube Desk Organiser', 'A plain cube with flat sides.', 'Open in product form', '1 x Desk Organiser', 'Care instructions', 'data:image/jpeg;base64,'):
            self.assertContains(page, bit)
        form = self.owner.get(f'/manage/products/add/?draft={d.pk}&estimate={d.estimate.pk}')
        fill = form.context['ai']['fill']
        self.assertEqual((fill['pk'], fill['weight'], fill['listing']['title']), (d.pk, 4, 'Cube Desk Organiser'))
        self.assertTrue(Decimal(fill['price']) > 0)
        self.assertContains(form, 'id="pfAiFill"')
        self.assertContains(form, 'Fill with AI')
        r = self.owner.post('/manage/products/add/', browser_post(fill, self.desk.pk))
        self.assertRedirects(r, '/manage/products/', fetch_redirect_response=False)
        p = Product.objects.get()
        self.assertEqual((p.name, p.category, p.estimated_weight_g, p.is_active, p.short_description, p.show_short_description),
                         ('Cube Desk Organiser', self.desk, 4, True, 'A neat cube for your desk.', True))
        self.assertEqual(p.highlights, [{'icon': 'ruler', 'text': 'Compact 2 cm cube'}, {'icon': 'check-circle', 'text': 'Unknown icon becomes a tick'}])
        self.assertEqual([g['title'] for g in p.spec_groups], ['General', 'Dimensions', 'In the Box'])
        self.assertEqual(p.manufacturer_rows[0], {'label': 'Generic Name', 'value': 'Desk Organiser'})
        self.assertEqual((p.extra_title_1, p.extra_title_2), ('Product description', 'Care instructions'))
        self.assertEqual(p.know_points, [{'title': 'Made to order', 'text': 'Printed after you order.'}])
        self.assertFalse(p.images.exists())
        d.refresh_from_db()
        self.assertEqual((d.status, d.product, ModelEstimate.objects.get().product), ('used', p, p))
        self.assertContains(self.owner.get(f'/manage/products/ai/{d.pk}/'), 'Added as a product')
        self.assertIsNone(self.owner.get(f'/manage/products/add/?draft={d.pk}').context['ai']['fill'])     # used once only
        # customers find it by a search word and see the details
        self.assertContains(Client().get('/products/?search=pen+stand'), 'Cube Desk Organiser')
        page = Client().get(f'/products/{p.slug}/')
        for bit in ('Estimated weight', 'Care instructions', '1 x Desk Organiser'):
            self.assertContains(page, bit)

    def test_staff_listing_waits_for_the_owner(self):
        staff = self.sign_in('pat', 'staff', {'products': 'edit'})
        self.start(Fake(LISTING), c=staff)
        d = ProductDraft.objects.get()
        page = staff.get(f'/manage/products/ai/{d.pk}/')
        self.assertNotContains(page, 'Suggested price')                      # no Print costs access: no cost or profit shown
        fill = staff.get(f'/manage/products/add/?draft={d.pk}').context['ai']['fill']
        self.assertIsNone(fill['price'])
        staff.post('/manage/products/add/', browser_post(fill, self.desk.pk, price='499'), HTTP_REFERER=f'/manage/products/add/?draft={d.pk}')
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

    def fill(self, fake, c=None, **post):
        with mock.patch('openai.OpenAI', return_value=fake):
            return (c or self.owner).post('/manage/products/ai/fill/', {'name': 'Cube', 'licence_ok': 'on', **post})

    def test_fill_from_the_product_form(self):
        r = self.fill(Fake(LISTING), model=SimpleUploadedFile('cube.stl', stl()))
        self.assertTrue(r.json()['ok'])
        st = self.owner.get(r.json()['state']).json()
        self.assertEqual((st['status'], st['fill']['listing']['title'], st['fill']['weight']), ('ready', 'Cube Desk Organiser', 4))
        for post, why in (({'licence_ok': ''}, 'may sell prints'), ({'name': ''}, 'product name'), ({'model': None}, 'Add the 3D file'),
                          ({'model': SimpleUploadedFile('a.gcode', b'x')}, 'STL, 3MF or OBJ')):
            post = {'model': SimpleUploadedFile('cube.stl', stl()), **post}
            r = self.fill(Fake(), **{k: v for k, v in post.items() if v is not None})
            self.assertEqual((r.status_code, r.json()['ok']), (400, False))
            self.assertIn(why, r.json()['error'])
        self.assertEqual(ProductDraft.objects.count(), 1)

    def test_fill_from_a_print_costs_model(self):
        self.owner.post('/manage/print-costs/', {'model': SimpleUploadedFile('Cube.stl', stl())})
        e = ModelEstimate.objects.get()
        self.assertEqual(len(e.previews), 2)                                  # drawn after measuring, for later
        page = self.owner.get(f'/manage/products/add/?estimate={e.pk}')
        self.assertContains(page, 'Using “Cube” from Print costs')
        fake = Fake(LISTING)
        st = self.owner.get(self.fill(fake, estimate=e.pk).json()['state']).json()
        self.assertEqual(st['status'], 'ready')
        self.assertEqual(sum(p['type'] == 'image_url' for p in fake.calls[0]['messages'][1]['content']), 2)
        self.assertEqual(ModelEstimate.objects.count(), 1)                    # not measured again
        ModelEstimate.objects.update(previews=[])                             # e.g. made from G-code
        fake = Fake(LISTING)
        self.fill(fake, estimate=e.pk)
        parts = fake.calls[0]['messages'][1]['content']
        self.assertEqual([p['type'] for p in parts], ['text'])
        self.assertIn('No pictures of the model', parts[0]['text'])
        staff = self.sign_in('pat', 'staff', {'products': 'edit'})           # no Print costs access: needs the file
        self.assertIn('Add the 3D file', self.fill(Fake(), c=staff, estimate=e.pk).json()['error'])

    def test_uploads_that_are_refused(self):
        for post, why in (({'licence_ok': ''}, 'may sell prints'), ({'name': ' '}, 'Give the product a name'),
                          ({'fname': 'a.gcode'}, 'STL, 3MF or OBJ'), ({'fname': 'a.png'}, 'STL, 3MF or OBJ')):
            post = dict(post)
            fname = post.pop('fname', 'cube.stl')
            data = {'model': SimpleUploadedFile(fname, stl()), 'name': 'Cube', 'licence_ok': 'on', **post}
            data = {k: v for k, v in data.items() if v != ''}
            self.assertContains(self.owner.post('/manage/products/ai/', data, follow=True), why)
        self.assertContains(self.owner.post('/manage/products/ai/', {'name': 'Cube', 'licence_ok': 'on'}, follow=True), 'Choose the 3D file')
        with override_settings(AI_API_KEY=''):
            self.assertContains(self.owner.get('/manage/products/ai/'), 'not turned on yet')
            self.start(Fake())
        self.assertFalse(ProductDraft.objects.exists())

    def test_ai_problems_are_explained_and_can_be_retried(self):
        def limit(code):
            e = openai.RateLimitError.__new__(openai.RateLimitError)
            Exception.__init__(e, 'limit')
            e.code, e.type = code, code
            return e
        self.start(Fake(limit('insufficient_quota')))
        d = ProductDraft.objects.get()
        self.assertEqual(d.status, 'failed')
        self.assertIn('has no credit', d.error)
        with mock.patch('openai.OpenAI', return_value=Fake(*[limit('rate_limit_exceeded')] * 4)):
            self.owner.post(f'/manage/products/ai/{d.pk}/retry/')
        d.refresh_from_db()
        self.assertIn('too many requests', d.error)
        self.assertEqual(self.slept, [31, 31, 31])                  # waited three times first
        self.assertTrue(d.can_retry)
        self.assertContains(self.owner.get(f'/manage/products/ai/{d.pk}/'), 'Try again')
        for answer, why in ((('refusal', {}), 'would not write'), (('content_filter', {}), 'would not write'), (('length', {}), 'did not finish'),
                            ({'title': '', 'description': ''}, 'was empty')):
            with mock.patch('openai.OpenAI', return_value=Fake(answer)):
                self.owner.post(f'/manage/products/ai/{d.pk}/retry/')
            d.refresh_from_db()
            self.assertIn(why, d.error)
        fake = Fake(LISTING)
        with mock.patch('openai.OpenAI', return_value=fake):
            self.owner.post(f'/manage/products/ai/{d.pk}/retry/')
        d.refresh_from_db()
        self.assertEqual((d.status, len(fake.calls), ModelEstimate.objects.count()), ('ready', 1, 1))   # retry does not measure again

    def gemini_limit(self, body):
        e = openai.RateLimitError.__new__(openai.RateLimitError)
        Exception.__init__(e, 'Error code: 429')
        e.code, e.type, e.body = None, None, body
        return e

    def test_overloaded_service_waits_then_tries_another_model(self):
        def err(code, cls=openai.InternalServerError):
            e = cls.__new__(cls)
            Exception.__init__(e, f'Error code: {code}')
            e.status_code, e.body = code, {'error': {'code': code, 'message': 'The model is overloaded.', 'status': 'UNAVAILABLE'}}
            return e
        fake = Fake(err(503), err(503), err(503), err(503), LISTING)
        fake.models = SimpleNamespace(list=lambda: [SimpleNamespace(id='models/gemini-test'), SimpleNamespace(id='models/gemini-3.0-flash-lite')])
        with override_settings(AI_PROVIDER='Gemini', AI_MODEL='gemini-test'):
            self.start(fake)
        d = ProductDraft.objects.get()
        self.assertEqual((d.status, self.slept), ('ready', [10, 20, 30]))
        self.assertEqual([c['model'] for c in fake.calls], ['gemini-test'] * 4 + ['gemini-3.0-flash-lite'])
        fake = Fake(*[err(503)] * 6)
        fake.models = SimpleNamespace(list=lambda: [SimpleNamespace(id='models/gemini-test'), SimpleNamespace(id='models/gemini-3.0-flash-lite')])
        with override_settings(AI_PROVIDER='Gemini', AI_MODEL='gemini-test'):
            with mock.patch('openai.OpenAI', return_value=fake):
                self.owner.post(f'/manage/products/ai/{d.pk}/retry/')
        d.refresh_from_db()
        self.assertIn('Gemini is overloaded right now (error 503)', d.error)
        self.assertEqual(len(fake.calls), 6)                         # 4 on the first model, 2 on the other, then stops
        with mock.patch('openai.OpenAI', return_value=Fake(err(418, openai.APIStatusError))):
            self.owner.post(f'/manage/products/ai/{d.pk}/retry/')
        d.refresh_from_db()
        self.assertIn('(OpenAI error 418)', d.error)

    def test_free_plan_limits_wait_or_switch_model(self):
        minute = [{'error': {'code': 429, 'status': 'RESOURCE_EXHAUSTED', 'details': [
            {'@type': 'type.googleapis.com/google.rpc.QuotaFailure', 'violations': [{'quotaId': 'GenerateRequestsPerMinutePerProjectPerModel-FreeTier'}]},
            {'@type': 'type.googleapis.com/google.rpc.RetryInfo', 'retryDelay': '17s'}]}}]
        day = [{'error': {'code': 429, 'message': 'You exceeded your current quota', 'details': [
            {'@type': 'type.googleapis.com/google.rpc.QuotaFailure', 'violations': [{'quotaId': 'GenerateRequestsPerDayPerProjectPerModel-FreeTier'}]}]}}]
        self.assertEqual(listing_ai.limit_info(self.gemini_limit(minute)), (17.0, False))
        self.assertEqual(listing_ai.limit_info(self.gemini_limit(day)), (None, True))
        # this minute's limit: waits as long as Gemini says, then the listing is written
        fake = Fake(self.gemini_limit(minute), LISTING)
        with override_settings(AI_PROVIDER='Gemini', AI_MODEL='gemini-test'):
            self.start(fake)
        d = ProductDraft.objects.get()
        self.assertEqual((d.status, self.slept, len(fake.calls)), ('ready', [18], 2))
        # today's limit: another free model is used, and remembered for the next listing
        fake = Fake(self.gemini_limit(day), LISTING, LISTING)
        fake.models = SimpleNamespace(list=lambda: [SimpleNamespace(id='models/gemini-test'), SimpleNamespace(id='models/gemini-3.0-flash-lite')])
        with override_settings(AI_PROVIDER='Gemini', AI_MODEL='gemini-test'):
            self.start(fake)
            self.start(fake)
        self.assertEqual([c['model'] for c in fake.calls], ['gemini-test', 'gemini-3.0-flash-lite', 'gemini-3.0-flash-lite'])
        self.assertEqual(ProductDraft.objects.filter(status='ready').count(), 3)
        # no other model left: says when it starts again
        listing_ai._tired.clear()
        fake = Fake(self.gemini_limit(day))
        fake.models = SimpleNamespace(list=lambda: [SimpleNamespace(id='models/gemini-test')])
        with override_settings(AI_PROVIDER='Gemini', AI_MODEL='gemini-test'):
            self.start(fake)
        self.assertIn('limit for today is used up', ProductDraft.objects.latest('pk').error)

    def test_services_that_do_not_take_strict_json(self):
        def refused():
            e = openai.BadRequestError.__new__(openai.BadRequestError)
            Exception.__init__(e, 'response_format not supported')
            return e
        fake = Fake(refused(), refused(), LISTING)
        fake.text = '```json\n' + json.dumps(LISTING) + '\n```'
        with override_settings(AI_PROVIDER='Gemini', AI_MODEL='gemini-test'):
            self.start(fake)
        d = ProductDraft.objects.get()
        self.assertEqual((d.status, d.result['title']), ('ready', 'Cube Desk Organiser'))
        first, second, third = fake.calls
        self.assertEqual((first['response_format']['type'], second['response_format']['type'], 'response_format' in third), ('json_schema', 'json_object', False))
        self.assertEqual((third['model'], third['max_tokens']), ('gemini-test', 8000))
        self.assertIn('follows this JSON Schema', third['messages'][1]['content'][-1]['text'])
        fake = Fake(LISTING)
        fake.text = json.dumps(LISTING)
        with override_settings(AI_PROVIDER='Gemini', AI_MODEL='gemini-test'):
            self.start(fake)
        self.assertEqual(['response_format' in c for c in fake.calls], [False])     # not asked again in ways it refused
        listing_ai._formats.clear()
        with mock.patch('openai.OpenAI', return_value=Fake(refused(), refused(), refused())):
            self.owner.post(f'/manage/products/ai/{d.pk}/retry/')
        d.refresh_from_db()
        self.assertIn('could not read this request', d.error)

    def test_a_retired_model_is_swapped_for_one_the_account_has(self):
        names = ['models/gemini-2.5-flash-preview-tts', 'models/gemini-3.0-flash', 'models/gemini-3.0-flash-lite', 'models/gemini-3.0-pro',
                 'models/gemini-3.5-flash-preview', 'models/text-embedding-004', 'models/gemini-2.0-flash']
        self.assertEqual(listing_ai.pick_model(names, 'gemini-2.5-flash'), 'gemini-3.0-flash')
        self.assertEqual(listing_ai.pick_model(['models/gemini-3.0-pro', 'models/embedding-001'], 'x'), 'gemini-3.0-pro')
        self.assertIsNone(listing_ai.pick_model(['models/text-embedding-004'], 'x'))
        gone = openai.NotFoundError.__new__(openai.NotFoundError)
        Exception.__init__(gone, 'model not found')
        fake = Fake(gone, LISTING)
        fake.models = SimpleNamespace(list=lambda: [SimpleNamespace(id=n) for n in names])
        listing_ai._picked.clear()
        with override_settings(AI_PROVIDER='Gemini', AI_MODEL='gemini-2.5-flash'):
            self.start(fake)
            self.assertEqual(ProductDraft.objects.get().status, 'ready')
            self.assertEqual([c['model'] for c in fake.calls], ['gemini-2.5-flash', 'gemini-3.0-flash'])
            self.assertEqual(fake.calls[1]['response_format']['type'], 'json_schema')
            fake2 = Fake(LISTING)
            self.start(fake2)                                                   # remembered: no failed call first
            self.assertEqual([c['model'] for c in fake2.calls], ['gemini-3.0-flash'])
            fake3 = Fake(gone)
            fake3.models = SimpleNamespace(list=lambda: [SimpleNamespace(id='models/text-embedding-004')])
            listing_ai._picked.clear()
            self.start(fake3)
        self.assertIn('is not available on Gemini', ProductDraft.objects.order_by('-pk').first().error)
        listing_ai._picked.clear()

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

    def several(self, fake, names, c=None, url='/manage/products/ai/', follow=False, **kw):
        big = stl(verts=[tuple(v * 2 for v in p) for p in CUBE_V])        # a 4 cm cube
        files = [SimpleUploadedFile(n, big if i else stl()) for i, n in enumerate(names)]
        with mock.patch('openai.OpenAI', return_value=fake):
            return (c or self.owner).post(url, {'model': files, 'licence_ok': 'on', **kw}, follow=follow)

    def test_several_files_as_parts_of_one_product(self):
        fake = Fake(LISTING)
        r = self.several(fake, ['Lamp_base.stl', 'lamp-shade.stl'], name='Lamp', mode='parts')
        d = ProductDraft.objects.get()
        self.assertRedirects(r, f'/manage/products/ai/{d.pk}/')
        e = d.estimate
        self.assertEqual((d.status, d.given_name, d.file_name, e.file_name), ('ready', 'Lamp', 'Lamp_base.stl + 1 more', 'Lamp_base.stl + 1 more'))
        self.assertEqual((e.note, e.size_x, e.weight_g, ModelEstimate.objects.count()), ('2 parts: Lamp base, Lamp shade', 40.0, 24, 1))
        self.assertEqual(d.parts, [{'name': 'Lamp base', 'size': '2.0 x 2.0 x 2.0 cm'}, {'name': 'Lamp shade', 'size': '4.0 x 4.0 x 4.0 cm'}])
        self.assertEqual([p['label'] for p in d.previews], ['Part 1: Lamp base (front)', 'Part 1: Lamp base (back)', 'Part 2: Lamp shade'])
        self.assertEqual(e.previews, d.previews)
        parts = fake.calls[0]['messages'][1]['content']
        self.assertEqual(sum(p['type'] == 'image_url' for p in parts), 3)
        for bit in ('made of 2 printed parts', '- Lamp base (2.0 x 2.0 x 2.0 cm)', '- Lamp shade (4.0 x 4.0 x 4.0 cm)', 'about 24 g'):
            self.assertIn(bit, parts[-1]['text'])
        dims = next(g for g in d.result['spec_groups'] if g['title'] == 'Dimensions')['rows']
        self.assertEqual(dims, [{'label': 'Lamp base', 'value': '2.0 x 2.0 x 2.0 cm'}, {'label': 'Lamp shade', 'value': '4.0 x 4.0 x 4.0 cm'},
                                {'label': 'Total weight', 'value': 'About 24 g'}])
        page = self.owner.get(f'/manage/products/ai/{d.pk}/')
        self.assertContains(page, '2 files, added up')
        self.assertContains(page, 'Total weight')
        # the same files as Fill with AI on the product form: always parts of one product
        st = self.owner.get(self.several(Fake(LISTING), ['a.stl', 'b.obj.stl'], url='/manage/products/ai/fill/', name='Lamp').json()['state']).json()
        self.assertEqual((st['status'], st['fill']['weight']), ('ready', 24))
        self.assertEqual(len(ProductDraft.objects.latest('pk').parts), 2)

    def test_several_files_as_separate_products(self):
        r = self.several(Fake(LISTING, LISTING, LISTING), ['Owl.stl', 'Fox_planter.stl', 'Cat.stl'], mode='separate', follow=True)
        self.assertEqual(r.redirect_chain, [('/manage/products/ai/', 302)])
        self.assertContains(r, '3 drafts started')
        ds = ProductDraft.objects.order_by('pk')
        self.assertEqual([(d.given_name, d.file_name, d.status, d.parts) for d in ds],
                         [('Owl', 'Owl.stl', 'ready', []), ('Fox planter', 'Fox_planter.stl', 'ready', []), ('Cat', 'Cat.stl', 'ready', [])])
        self.assertEqual([d.estimate.weight_g for d in ds], [4, 20, 20])
        self.assertEqual(len({d.estimate_id for d in ds}), 3)
        self.assertEqual([len(d.previews) for d in ds], [2, 2, 2])

    def test_several_files_that_are_refused(self):
        from manage_portal import ai_views
        for names, kw, why in ((['a.stl'] * 11, {'mode': 'separate'}, 'up to 10 files'),
                               (['a.stl', 'b.gcode'], {'mode': 'separate'}, '“b.gcode” is not an STL'),
                               (['a.stl', 'b.stl'], {'mode': 'parts'}, 'Give the product a name'),
                               (['a.stl', 'b.stl'], {}, 'Give the product a name'),          # parts is the default
                               (['a.stl', 'b.stl'], {'mode': 'separate', 'licence_ok': ''}, 'these designs')):
            r = self.several(Fake(LISTING), names, follow=True, **kw)
            self.assertContains(r, why)
        with mock.patch.object(ai_views, 'MAX_TOTAL', 1000):
            self.assertContains(self.several(Fake(LISTING), ['a.stl', 'b.stl'], name='X', follow=True), 'more than 0 MB together')
            r = self.several(Fake(LISTING), ['a.stl', 'b.stl'], url='/manage/products/ai/fill/', name='X')
            self.assertIn('together', r.json()['error'])
        self.assertFalse(ProductDraft.objects.exists())

    def test_a_bad_part_names_the_file(self):
        with mock.patch('openai.OpenAI', return_value=Fake(LISTING)):
            self.owner.post('/manage/products/ai/', {'model': [SimpleUploadedFile('good.stl', stl()), SimpleUploadedFile('broken.stl', b'solid x\nendsolid')],
                                                     'name': 'Two', 'licence_ok': 'on'})
        d = ProductDraft.objects.get()
        self.assertEqual(d.status, 'failed')
        self.assertIn('broken.stl', d.error)
        self.assertFalse(ModelEstimate.objects.exists())

    def test_uploads_wait_on_disk_and_are_deleted(self):
        import glob, os, tempfile
        before = set(glob.glob(os.path.join(tempfile.gettempdir(), 'cx3d-*.part')))
        seen = []
        real = listing_ai.start

        def spy(pk, files=None, filament_id=None):
            seen.extend((name, data, os.path.exists(data)) for name, data in files or [])
            return real(pk, files, filament_id)
        with mock.patch.object(listing_ai, 'start', spy):
            self.several(Fake(LISTING), ['a.stl', 'b.stl'], name='Two', mode='parts')
            with mock.patch('openai.OpenAI', return_value=Fake(LISTING)):        # a part that cannot be read
                self.owner.post('/manage/products/ai/', {'model': [SimpleUploadedFile('good.stl', stl()), SimpleUploadedFile('broken.stl', b'solid x\nendsolid')],
                                                         'name': 'Bad', 'licence_ok': 'on'})
        self.assertEqual([(n, isinstance(d, str), there) for n, d, there in seen],
                         [('a.stl', True, True), ('b.stl', True, True), ('good.stl', True, True), ('broken.stl', True, True)])
        self.assertEqual(set(glob.glob(os.path.join(tempfile.gettempdir(), 'cx3d-*.part'))), before)   # all removed
        self.assertEqual(sorted(ProductDraft.objects.values_list('given_name', 'status')), [('Bad', 'failed'), ('Two', 'ready')])

    def test_one_model_is_measured_at_a_time(self):
        self.assertTrue(listing_ai._slots.acquire(blocking=False))
        self.assertFalse(listing_ai._slots.acquire(blocking=False))           # only one slot
        try:
            with mock.patch.object(listing_ai._slots, 'acquire', return_value=False):
                r = self.owner.post('/manage/print-costs/', {'model': SimpleUploadedFile('Cube.stl', stl())}, follow=True)
            self.assertContains(r, 'Another 3D model is being measured right now')
            self.assertFalse(ModelEstimate.objects.exists())
        finally:
            listing_ai._slots.release()
        r = self.owner.post('/manage/print-costs/', {'model': SimpleUploadedFile('Cube.stl', stl())})
        self.assertEqual(len(ModelEstimate.objects.get().previews), 2)        # pictures drawn from the one reading
        self.assertTrue(listing_ai._slots.acquire(blocking=False))           # and the slot was given back
        listing_ai._slots.release()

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
