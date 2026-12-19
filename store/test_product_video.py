"""Product video: upload, replace, remove, storage and playing it on the product page."""
import os
import shutil
import tempfile
from unittest import mock

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, RequestFactory, TestCase, override_settings

from craftix3d.media import serve_media
from manage_portal.models import ApprovalRequest, StaffUser
from store.models import Product

TMP = tempfile.mkdtemp()
MP4 = b'\x00\x00\x00\x18ftypmp42' + bytes(range(256)) * 8


def clip(name='demo.mp4', data=MP4, kind='video/mp4'):
    return SimpleUploadedFile(name, data, kind)


@override_settings(MEDIA_ROOT=TMP, PASSWORD_HASHERS=['django.contrib.auth.hashers.MD5PasswordHasher'])
class ProductVideoTests(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(TMP, ignore_errors=True)

    def login(self, name, role, perms=None):
        u = StaffUser(username=name, role=role, permissions=perms or {})
        u.set_password('pw123456')
        u.save()
        c = Client()
        c.post('/manage/login/', {'username': name, 'password': 'pw123456', 'login_as': role})
        return c

    def setUp(self):
        self.owner = self.login('boss', 'owner')
        self.p = Product.objects.create(name='Moon Lamp', base_price=400, stock=5)
        self.form = {'name': 'Moon Lamp', 'base_price': '400', 'stock': '5', 'is_active': 'on'}
        self.url = f'/manage/products/{self.p.pk}/edit/'

    def save(self, c=None, **extra):
        r = (c or self.owner).post(self.url, {**self.form, **extra})
        self.p.refresh_from_db()
        return r

    def page(self):
        return self.client.get(f'/products/{self.p.slug}/').content.decode()

    def test_upload_shows_a_play_button_and_remove_takes_it_away(self):
        self.assertNotIn('data-play-video', self.page())
        self.save(video=clip())
        self.assertTrue(self.p.video.name.endswith('.mp4'))
        html = self.page()
        self.assertEqual(html.count('data-play-video'), 2)      # the photo-strip tile and the script
        self.assertIn(self.p.video.url, html)
        self.assertIn('Watch video', html)
        self.save()                                             # saving again keeps it
        self.assertTrue(self.p.video)
        self.save(remove_video='1')
        self.assertFalse(self.p.video)
        self.assertNotIn('id="pgalVideo', self.page())

    def test_wrong_files_are_refused(self):
        for f in (clip('photo.jpg', b'x', 'image/jpeg'), clip('a.avi'), clip('fake.mp4', b'<html>hello</html>')):
            r = self.save(video=f, name='Changed')
            self.assertEqual(r['Location'], self.url)
            self.assertFalse(self.p.video)
            self.assertEqual(self.p.name, 'Moon Lamp')
        with override_settings(PRODUCT_VIDEO_MAX_MB=0):
            self.save(video=clip())
            self.assertFalse(self.p.video)

    def test_storage_failure_keeps_the_product(self):
        from unittest import mock
        with mock.patch('django.core.files.storage.FileSystemStorage._save', side_effect=OSError('down')):
            r = self.save(video=clip(), name='Renamed')
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.p.name, 'Renamed')
        self.assertFalse(self.p.video)

    def test_staff_video_waits_for_the_owner(self):
        asha = self.login('asha', 'staff', {'products': 'edit'})
        self.save(asha, video=clip())
        self.assertFalse(self.p.video)
        req = ApprovalRequest.objects.get()
        page = self.owner.get(f'/manage/approvals/{req.pk}/')
        self.assertContains(page, '<video')
        self.owner.post(f'/manage/approvals/{req.pk}/decide/', {'decision': 'approve', 'sig': page.context['sig']})
        self.p.refresh_from_db()
        self.assertFalse(self.p.video)                  # waits for the sender's OK
        asha.post(f'/manage/approvals/{req.pk}/live/')
        self.p.refresh_from_db()
        with self.p.video.open() as f:
            self.assertEqual(f.read(), MP4)

    def test_cloudinary_address_is_playable(self):
        class FakeFile:
            url = 'https://res.cloudinary.com/demo/video/upload/v1/media/product_videos/moon'

            def __bool__(self):
                return True
        p = Product(name='x')
        p.__dict__['video'] = FakeFile()
        self.assertTrue(p.video_src.endswith('/moon.mp4'))

    @mock.patch('django.core.signals.request_finished.send')      # it would close the test's database
    def test_parts_of_a_file(self, _):
        os.makedirs(TMP, exist_ok=True)
        with open(os.path.join(TMP, 'r.mp4'), 'wb') as f:
            f.write(MP4)
        n = len(MP4)

        def get(rng=None):
            r = serve_media(RequestFactory().get('/media/r.mp4', **({'HTTP_RANGE': rng} if rng else {})), 'r.mp4')
            body = b''.join(r.streaming_content) if r.streaming else r.content
            r.close()
            return r, body
        self.assertEqual(get()[1], MP4)
        r, body = get('bytes=0-1')
        self.assertEqual((r.status_code, body, r['Content-Range']), (206, MP4[:2], f'bytes 0-1/{n}'))
        self.assertEqual(get('bytes=100-')[1], MP4[100:])
        self.assertEqual(get('bytes=-50')[1], MP4[-50:])
        self.assertEqual(get(f'bytes={n}-')[0].status_code, 416)
