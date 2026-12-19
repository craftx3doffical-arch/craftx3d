"""Staff changes wait for the owner (manage_portal/approvals.py)."""
import io
import os
import shutil
import tempfile

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, override_settings
from PIL import Image

from manage_portal.models import ApprovalFile, ApprovalRequest, StaffActivity, StaffUser
from store.models import Category, Coupon, HelpFAQ, Product, ProductImage

TMP = tempfile.mkdtemp()
AJAX = {'HTTP_X_REQUESTED_WITH': 'XMLHttpRequest'}


def photo(name='a.jpg', colour='red'):
    b = io.BytesIO()
    Image.new('RGB', (20, 20), colour).save(b, 'JPEG')
    return SimpleUploadedFile(name, b.getvalue(), 'image/jpeg')


def stored_files():
    return sorted(f for _r, _d, fs in os.walk(TMP) for f in fs)


@override_settings(MEDIA_ROOT=TMP, PASSWORD_HASHERS=['django.contrib.auth.hashers.MD5PasswordHasher'])
class ApprovalTests(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(TMP, ignore_errors=True)

    def login(self, username, role, perms=None):
        u = StaffUser(username=username, full_name=username.title(), role=role, permissions=perms or {})
        u.set_password('pw123456')
        u.save()
        c = Client()
        r = c.post('/manage/login/', {'username': username, 'password': 'pw123456', 'login_as': role})
        self.assertEqual(r.status_code, 302)
        return u, c

    def setUp(self):
        _o, self.owner = self.login('boss', 'owner')
        self.asha, self.staff = self.login('asha', 'staff', {k: 'edit' for k in (
            'products', 'categories', 'inventory', 'coupons', 'pages', 'reviews')})
        self.cat = Category.objects.create(name='Lamps')
        self.form = {'name': 'Moon Lamp', 'base_price': '399', 'stock': '10', 'track_inventory': 'on', 'is_active': 'on',
                     'category': str(self.cat.pk), 'description': 'Round'}
        self.owner.post('/manage/products/add/', self.form)
        self.p = Product.objects.get()          # an owner's save applies at once
        self.assertFalse(ApprovalRequest.objects.exists())

    def decide(self, req, decision='approve', client=None, go=True, **extra):
        r = self._decide(req, decision, client, **extra)
        if decision == 'approve' and go:                # the sender's OK makes it live
            r = self.staff.post(f'/manage/approvals/{req.pk}/live/', follow=True)
        return r

    def _decide(self, req, decision, client=None, **extra):
        page = self.owner.get(f'/manage/approvals/{req.pk}/')
        self.assertEqual(page.status_code, 200)
        return (client or self.owner).post(f'/manage/approvals/{req.pk}/decide/',
                                           {'decision': decision, 'sig': page.context['sig'], **extra}, follow=True)

    def latest(self):
        return ApprovalRequest.objects.order_by('-pk').first()

    def test_new_product_waits_then_goes_live_with_its_photos(self):
        before = stored_files()
        r = self.staff.post('/manage/products/add/', {**self.form, 'name': 'Star Lamp', 'images': [photo('one.jpg'), photo('two.jpg')]}, follow=True)
        self.assertContains(r, 'Sent to the owner for approval')
        self.assertNotContains(r, 'added successfully')
        self.assertEqual(Product.objects.count(), 1)
        self.assertEqual(stored_files(), before)         # nothing written to the shop's media
        req = self.latest()
        self.assertEqual((req.action, req.title), ('create', 'Add product: Star Lamp'))
        self.assertEqual(req.files.count(), 2)
        f = req.files.first()
        self.assertEqual(self.owner.get(f'/manage/approvals/{req.pk}/file/{f.pk}/')['Content-Type'], 'image/jpeg')
        self.assertContains(self.decide(req), 'is live now')
        p = Product.objects.get(name='Star Lamp')
        self.assertEqual(p.images.count(), 2)
        self.assertTrue(p.images.first().image.storage.exists(p.images.first().image.name))
        self.assertFalse(ApprovalFile.objects.exists())

    def test_edit_shows_old_and_new_and_keeps_later_stock(self):
        self.staff.post(f'/manage/products/{self.p.pk}/edit/', {**self.form, 'base_price': '449'})
        self.p.refresh_from_db()
        self.assertEqual(self.p.base_price, 399)
        req = self.latest()
        self.assertEqual([(f['label'], f['old'], f['new']) for c in req.changes for f in c['fields']], [('Base price', '399', '449')])
        Product.objects.filter(pk=self.p.pk).update(stock=7, name='Moon Lamp XL')   # sold three, owner renamed it
        self.decide(req)
        self.p.refresh_from_db()
        self.assertEqual((self.p.base_price, self.p.stock, self.p.name), (449, 7, 'Moon Lamp XL'))

    def test_decline_changes_nothing_and_tells_the_sender(self):
        self.staff.post(f'/manage/products/{self.p.pk}/edit/', {**self.form, 'base_price': '1'})
        self.decide(self.latest(), 'reject', note='Too low')
        self.p.refresh_from_db()
        self.assertEqual(self.p.base_price, 399)
        self.assertContains(self.staff.get('/manage/approvals/?tab=rejected'), 'Too low')
        self.assertTrue(ApprovalRequest.objects.get().seen)

    def test_form_errors_are_shown_to_staff_not_sent(self):
        r = self.staff.post('/manage/categories/add/', {'name': 'lamps'}, **AJAX)
        self.assertEqual(r.status_code, 400)
        self.assertIn('already a category', r.json()['error'])
        self.assertFalse(ApprovalRequest.objects.exists())

    def test_category_add_edit_toggle(self):
        r = self.staff.post('/manage/categories/add/', {'name': 'Vases', 'is_active': 'on', 'images': photo()}, **AJAX)
        self.assertEqual((r.status_code, r.json()['pending']), (202, True))
        self.decide(self.latest())
        self.assertEqual(Category.objects.get(name='Vases').images.count(), 1)
        self.staff.post(f'/manage/categories/{self.cat.pk}/edit/', {'name': 'Night lamps', 'is_active': 'on'})
        self.cat.refresh_from_db()
        self.assertEqual(self.cat.name, 'Lamps')
        self.decide(self.latest())
        self.cat.refresh_from_db()
        self.assertEqual(self.cat.name, 'Night lamps')
        self.staff.post(f'/manage/categories/{self.cat.pk}/toggle/', **AJAX)
        self.assertEqual(self.latest().title, 'Hide category: Night lamps')

    def test_every_delete_waits(self):
        faq = HelpFAQ.objects.create(question='Q?', answer='A')
        cp = Coupon.objects.create(code='TEN', discount_type='flat', discount_value=10)
        for url, obj in ((f'/manage/products/{self.p.pk}/delete/', self.p), (f'/manage/categories/{self.cat.pk}/delete/', self.cat),
                         (f'/manage/faqs/{faq.pk}/delete/', faq), (f'/manage/coupons/{cp.pk}/delete/', cp)):
            self.staff.post(url)
            self.assertTrue(type(obj).objects.filter(pk=obj.pk).exists(), url)
            req = self.latest()
            self.assertEqual(req.action, 'delete')
            self.decide(req)
            self.assertFalse(type(obj).objects.filter(pk=obj.pk).exists(), url)
        self.assertEqual(ApprovalRequest.objects.filter(status='approved').count(), 4)

    def test_photo_file_survives_until_approved(self):
        self.owner.post(f'/manage/products/{self.p.pk}/edit/', {**self.form, 'images': photo('keep.jpg')})
        img = ProductImage.objects.get()
        name, storage = img.image.name, img.image.storage
        self.staff.post(f'/manage/products/image/{img.pk}/delete/', HTTP_SEC_FETCH_DEST='empty')
        self.assertTrue(storage.exists(name))
        self.decide(self.latest())
        self.assertFalse(storage.exists(name))
        self.assertFalse(ProductImage.objects.exists())

    def test_bulk_and_inventory_price(self):
        self.staff.post('/manage/products/bulk/', {'action': 'delete', 'ids': [self.p.pk]}, **AJAX)
        self.assertTrue(Product.objects.exists())
        r = self.staff.post(f'/manage/inventory/{self.p.pk}/update/', {'price': '5'}, **AJAX)
        self.assertEqual(r.status_code, 202)
        r = self.staff.post(f'/manage/inventory/{self.p.pk}/update/', {'stock': '25'}, **AJAX)   # counting stock is daily work
        self.assertEqual(r.json()['stock'], 25)
        self.p.refresh_from_db()
        self.assertEqual((self.p.base_price, self.p.stock), (399, 25))

    def test_same_request_twice_is_one_request(self):
        for _ in range(2):
            self.staff.post(f'/manage/products/{self.p.pk}/delete/')
        self.assertEqual(ApprovalRequest.objects.count(), 1)

    def test_item_gone_before_approval(self):
        self.staff.post(f'/manage/products/{self.p.pk}/edit/', {**self.form, 'base_price': '449'})
        self.p.delete()
        r = self.decide(self.latest(), go=False)
        self.assertContains(r, 'no longer exists')
        self.assertTrue(self.latest().is_pending)

    def test_owner_must_see_the_current_change(self):
        self.staff.post(f'/manage/products/{self.p.pk}/edit/', {**self.form, 'base_price': '449'})
        r = self.owner.post(f'/manage/approvals/{self.latest().pk}/decide/', {'decision': 'approve', 'sig': 'old'}, follow=True)
        self.assertContains(r, 'check the changes again')
        self.p.refresh_from_db()
        self.assertEqual(self.p.base_price, 399)

    def test_who_can_do_what(self):
        self.staff.post(f'/manage/products/{self.p.pk}/delete/')
        req = self.latest()
        _u, other = self.login('ravi', 'manager', {'products': 'full'})
        self.assertEqual(other.get(f'/manage/approvals/{req.pk}/').status_code, 404)
        self.assertEqual(self.staff.post(f'/manage/approvals/{req.pk}/decide/', {'decision': 'approve'}).status_code, 403)
        self.assertTrue(Product.objects.exists())
        other.post(f'/manage/products/{self.p.pk}/edit/', {**self.form, 'base_price': '10'})   # managers ask too
        self.p.refresh_from_db()
        self.assertEqual(self.p.base_price, 399)
        _u, viewer = self.login('view', 'staff', {'products': 'view'})
        viewer.post(f'/manage/products/{self.p.pk}/delete/')
        self.assertEqual(ApprovalRequest.objects.count(), 2)          # view-only people can't ask
        self.assertEqual(self.staff.post(f'/manage/approvals/{req.pk}/withdraw/').status_code, 404)    # only approve or decline
        self.decide(req, 'reject')
        req.refresh_from_db()
        self.assertEqual(req.status, 'rejected')
        self.assertTrue(Product.objects.exists())
        ApprovalRequest.objects.filter(pk=req.pk).update(status='withdrawn')                            # one from before
        page = self.owner.get('/manage/approvals/?tab=rejected')
        self.assertContains(page, f'/manage/approvals/{req.pk}/')
        self.assertNotContains(page, 'Withdrawn')

    def test_pages_and_log(self):
        self.staff.post(f'/manage/products/{self.p.pk}/edit/', {**self.form, 'base_price': '449'})
        self.assertContains(self.owner.get('/manage/approvals/'), 'Edit product: Moon Lamp')
        self.assertContains(self.owner.get('/manage/'), 'to approve')
        self.assertContains(self.owner.get(f'/manage/products/{self.p.pk}/edit/'), 'Staff requests for this item')
        self.assertContains(self.staff.get('/manage/products/'), 'go to the owner first')
        page = self.staff.get(f'/manage/approvals/{self.latest().pk}/')
        self.assertContains(page, 'Waiting for the owner')
        self.assertNotContains(page, 'Withdraw')
        self.decide(self.latest())
        self.assertEqual(list(StaffActivity.objects.filter(action__in=['request', 'update']).order_by('pk').values_list('action', flat=True)), ['request', 'update'])
        self.assertEqual(self.owner.get('/manage/team/activity/').status_code, 200)

    # ── Two steps: the owner approves, then the sender clicks OK ──
    def price(self):
        self.p.refresh_from_db()
        return self.p.base_price

    def ask(self, price='449'):
        self.staff.post(f'/manage/products/{self.p.pk}/edit/', {**self.form, 'base_price': price})
        return self.latest()

    def test_goes_live_only_after_the_senders_ok(self):
        req = self.ask()
        self.staff.post(f'/manage/approvals/{req.pk}/live/')                 # not before the owner approves
        self.assertEqual(self.price(), 399)
        self.assertContains(self.decide(req, go=False), 'when Asha clicks OK')
        self.assertEqual((self.price(), self.latest().status), (399, 'ready'))
        self.assertContains(self.staff.get('/manage/'), 'Click OK to make it live')
        self.assertContains(self.staff.get('/manage/approvals/'), 'Edit product: Moon Lamp')
        self.assertContains(self.staff.get(f'/manage/approvals/{req.pk}/'), 'OK, make it live')
        self.ask()                                                          # sending it again makes no second request
        self.assertEqual(ApprovalRequest.objects.count(), 1)
        self.assertEqual(self.staff.get(f'/manage/approvals/{req.pk}/live/').status_code, 405)
        self.staff.post(f'/manage/approvals/{req.pk}/live/')
        self.assertEqual((self.price(), self.latest().status), (449, 'approved'))
        Product.objects.filter(pk=self.p.pk).update(base_price=500)
        self.staff.post(f'/manage/approvals/{req.pk}/live/')                 # a second click does nothing
        self.assertEqual(self.price(), 500)

    def test_changed_after_approval_goes_back_to_the_owner(self):
        req = self.ask()
        self.decide(req, go=False)
        Product.objects.filter(pk=self.p.pk).update(base_price=300)
        self.assertContains(self.staff.post(f'/manage/approvals/{req.pk}/live/', follow=True), 'went back to the owner')
        self.assertEqual((self.price(), self.latest().status), (300, 'pending'))

    def test_who_can_make_it_live(self):
        req = self.ask()
        self.decide(req, go=False)
        _u, other = self.login('ravi', 'manager', {'products': 'full'})
        self.assertEqual(other.post(f'/manage/approvals/{req.pk}/live/').status_code, 404)
        self.asha.permissions = {'products': 'view'}                        # access taken away after approval
        self.asha.save()
        self.staff.post(f'/manage/approvals/{req.pk}/live/')
        self.assertEqual(self.price(), 399)
        self.owner.post(f'/manage/approvals/{req.pk}/live/')                 # the owner can finish it
        self.assertEqual(self.price(), 449)

    def test_owner_can_stop_an_approved_change(self):
        req = self.ask()
        self.decide(req, go=False)
        self.owner.post(f'/manage/approvals/{req.pk}/decide/', {'decision': 'reject'})
        self.staff.post(f'/manage/approvals/{req.pk}/live/')
        self.assertEqual((self.price(), self.latest().status), (399, 'rejected'))
