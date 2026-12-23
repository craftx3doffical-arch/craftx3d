"""Security page: who tried to get in without permission (manage_portal/security.py)."""
from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import Client, SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from manage_portal import access
from manage_portal.models import SecurityEvent, StaffUser
from manage_portal.security import attack_kind
from manage_portal.security_views import _safe

URL = '/manage/team/security/'


class AttackPatternTests(SimpleTestCase):
    def test_attacks_are_recognised(self):
        for path, q in (('/products/', 'q=1%27+OR+%271%27=%271'), ('/products/', 'q=x+UNION+SELECT+password'),
                        ('/products/', 'q=%3Cscript%3Ealert(1)')):
            self.assertEqual(attack_kind(path, q), 'inject', q)
        for path in ('/.env', '/.git/config', '/wp-login.php', '/db.sqlite3', '/backup.zip'):
            self.assertEqual(attack_kind(path), 'scan', path)

    def test_normal_shopping_is_not(self):
        for path, q in (('/', ''), ('/products/', 'q=moon+lamp+or+vase'), ('/products/', "q=valentine's+day+gift"),
                        ('/products/', "q=kid's+and+mom's+set"), ('/product/select-union-jack-lamp/', ''),
                        ('/products/', 'category=lamps&sort=price&min=100'), ('/media/products/environment.jpg', '')):
            self.assertEqual(attack_kind(path, q), '', (path, q))


@override_settings(PASSWORD_HASHERS=['django.contrib.auth.hashers.MD5PasswordHasher'])
class SecurityTests(TestCase):
    def setUp(self):
        cache.clear()
        self.owner = self.person('boss', 'owner')
        self.asha = self.person('asha', 'staff', {'products': 'view'})
        self.hub = Client()
        self.sign_in(self.hub, 'boss', 'pw123456', 'owner')

    def person(self, name, role, perms=None):
        u = StaffUser(username=name, full_name=name.title(), role=role, permissions=perms or {})
        u.set_password('pw123456')
        u.save()
        return u

    def sign_in(self, c, name, pw, tab='staff', **kw):
        return c.post('/manage/login/', {'username': name, 'password': pw, 'login_as': tab}, **kw)

    def one(self, kind):
        return SecurityEvent.objects.get(kind=kind)

    def test_wrong_passwords_then_locked_out(self):
        c = Client()
        for _ in range(7):
            self.sign_in(c, 'asha', 'S3cret-guess', REMOTE_ADDR='203.0.113.9')
        e = self.one('password')
        self.assertEqual((e.count, e.severity, e.staff, e.ip_address), (5, 3, self.asha, '203.0.113.9'))
        self.assertEqual(self.one('locked').count, 2)
        for row in SecurityEvent.objects.values():
            self.assertNotIn('S3cret-guess', str(row))
        page = self.hub.get(URL)
        self.assertContains(page, '203.0.113.9')
        self.assertContains(page, 'tried Asha’s account')
        self.assertFalse(e.by_staff)
        self.assertContains(self.hub.get(f'{URL}{e.pk}/'), 'Wrong password for a real account')

    def test_right_password_is_only_noted_after_many_wrong(self):
        self.sign_in(Client(), 'asha', 'pw123456')
        self.assertFalse(SecurityEvent.objects.exists())
        c = Client()
        for _ in range(3):
            self.sign_in(c, 'asha', 'bad')
        self.assertEqual(self.sign_in(c, 'asha', 'pw123456').status_code, 302)
        self.assertEqual(self.one('after').staff, self.asha)

    def test_unknown_name_is_shown_safely(self):
        self.sign_in(Client(), '<script>alert(1)</script>', 'x')
        page = self.hub.get(URL).content.decode()
        self.assertNotIn('<script>alert(1)', page)
        self.assertIn('&lt;script&gt;alert(1)', page)
        self.assertEqual(_safe('=cmd()'), "'=cmd()")
        self.assertEqual(self.hub.get(URL + '?export=csv').status_code, 200)

    def test_private_pages_without_sign_in(self):
        c = Client()
        self.assertEqual(c.get('/manage/orders/').status_code, 302)
        c.get('/manage/')                          # just coming to sign in is not an attempt
        e = self.one('no_login')
        self.assertEqual((e.path, e.severity), ('/manage/orders/', 1))

    def test_staff_outside_their_sections(self):
        c = Client()
        self.sign_in(c, 'asha', 'pw123456')
        self.assertEqual(c.get('/manage/products/').status_code, 200)
        self.assertEqual(c.get('/manage/customers/').status_code, 403)
        self.assertEqual(c.get(URL).status_code, 403)
        self.assertEqual(sorted(SecurityEvent.objects.filter(kind='access', staff=self.asha).values_list('section', flat=True)),
                         ['customers', 'team'])

    def test_django_admin_and_attacks(self):
        User.objects.create_user('shopper', password='pw')
        c = Client()
        c.post('/admin/login/', {'username': 'shopper', 'password': 'pw'})
        c.get('/admin/store/order/')
        c.get('/products/?q=1%27+OR+%271%27=%271')
        c.get('/wp-login.php')
        self.assertEqual(sorted(SecurityEvent.objects.values_list('kind', flat=True)), ['admin', 'inject', 'no_login', 'scan'])
        User.objects.create_superuser('root', 'r@x.test', 'pw')
        SecurityEvent.objects.all().delete()
        self.assertEqual(c.post('/admin/login/', {'username': 'root', 'password': 'pw'}).status_code, 302)
        self.assertEqual(c.get('/admin/store/order/').status_code, 200)
        self.assertEqual(self.one('opened').result['label'], 'Opened by your team')     # the owner signed in from here

    def test_refused_attempts_say_not_opened(self):
        c = Client(REMOTE_ADDR='9.9.9.9')
        c.get('/admin/store/order/')
        c.post('/admin/login/', {'username': 'x', 'password': 'y'})
        c.get('/products/?q=1%27+OR+%271%27=%271')
        c.get('/backup.sql')
        c.get('/manage/orders/')
        self.assertEqual(set(SecurityEvent.objects.values_list('outcome', flat=True)), {'no'})
        self.assertEqual(sorted(e.result['label'] for e in SecurityEvent.objects.all()), ['Database not opened'] * 4 + ['Not opened'])
        page = self.hub.get(URL)
        self.assertContains(page, 'No unknown person opened your database')
        self.assertContains(self.hub.get(URL + '?export=csv'), 'Database not opened')
        rows = self.hub.get(URL + '?tab=database').context['rows']
        self.assertEqual((len(rows), all(e.on_database for e in rows)), (4, True))
        self.assertEqual(len(self.hub.get(URL + '?tab=opened').context['rows']), 0)

    def test_stranger_in_the_database_admin_is_shouted_about(self):
        User.objects.create_superuser('root', 'r@x.test', 'pw')
        c = Client(REMOTE_ADDR='9.9.9.9')
        c.post('/admin/login/', {'username': 'root', 'password': 'pw'})
        c.get('/admin/store/order/')
        c.get("/admin/store/order/?q=1%27+OR+%271%27=%271")         # attack text can't hide it
        e = self.one('opened')
        self.assertEqual((e.severity, e.count, e.username, e.method, e.needs_check), (3, 3, 'root', 'GET', True))
        self.assertEqual(self.hub.get('/manage/').context['security_alerts'], 1)
        page = self.hub.get(URL)
        self.assertContains(page, 'Your database admin was opened from an unknown address')
        self.assertNotContains(page, 'No unknown person')
        c.post('/admin/auth/group/add/', {'name': 'g'})
        self.assertEqual(SecurityEvent.objects.get().method, 'POST')
        self.assertContains(self.hub.get(f'{URL}{e.pk}/'), 'saved a change')
        # only the owner can say it was them; afterwards that address is familiar
        staff = Client()
        self.sign_in(staff, 'asha', 'pw123456')
        self.assertEqual(staff.post(f'{URL}{e.pk}/mine/').status_code, 403)
        self.assertEqual(self.hub.get(f'{URL}{e.pk}/mine/').status_code, 405)
        self.hub.post(f'{URL}{e.pk}/mine/')
        c.get('/admin/store/product/')
        e.refresh_from_db()
        self.assertEqual((e.severity, e.result['label']), (1, 'Opened by you'))
        self.assertContains(self.hub.get(URL), 'No unknown person opened your database')

    def test_a_page_that_answers_is_never_called_refused(self):
        from django.http import HttpResponse
        from django.test import RequestFactory
        from manage_portal import security
        def ask(path, status):
            security.watch(RequestFactory().get(path, REMOTE_ADDR='9.9.9.9'), HttpResponse(status=status))
        ask('/a.php', 404), ask('/.env', 200), ask('/b.php', 404)
        ask("/products/?q=1'+OR+'1'='1", 500)
        got = sorted((e.path[:6], e.result['label'], e.needs_check) for e in SecurityEvent.objects.all())
        self.assertEqual(got, [('/.env', 'Page opened', True), ('/a.php', 'Not opened', False), ('/produ', 'Page failed', True)])
        self.assertContains(self.hub.get(URL), 'Something needs a check')

    def test_older_scans_are_not_given_a_made_up_result(self):
        e = SecurityEvent.objects.create(kind='scan', path='/.env', ip_address='9.9.9.9')
        self.assertEqual(e.result['label'], 'Older record')
        self.assertContains(self.hub.get(f'{URL}{e.pk}/'), 'Older record')

    def test_a_flood_stays_small(self):
        c = Client()
        for i in range(60):
            c.get(f'/products/?q=x{i}%27+OR+%271%27=%271', REMOTE_ADDR='9.9.9.9')
        self.assertEqual(SecurityEvent.objects.count(), 40)
        self.assertEqual(sum(SecurityEvent.objects.values_list('count', flat=True)), 60)

    def test_one_scanner_sweep_is_one_record(self):
        c = Client()
        for i in range(150):
            c.get(f'/x{i}.php', REMOTE_ADDR='8.8.8.8')
        c.get('/x3.php', REMOTE_ADDR='8.8.8.8')
        c.get('/.env', REMOTE_ADDR='7.7.7.7')
        rows = {e.ip_address: e for e in SecurityEvent.objects.all()}
        self.assertEqual(len(rows), 2)
        sweep = rows['8.8.8.8']
        self.assertEqual((sweep.count, sweep.path), (151, '/x0.php'))
        pages, more = sweep.other_pages
        self.assertEqual((pages[:2], more, len(pages) == len(set(pages))), (['/x1.php', '/x2.php'], True, True))
        self.assertLessEqual(len(sweep.detail), 255)
        page = self.hub.get(URL + '?d=7')
        self.assertContains(page, '/x0.php and ')
        self.assertContains(page, '+ other pages')
        self.assertContains(self.hub.get(reverse('manage:security_event', args=[sweep.pk])), 'Other pages tried')

    def test_alert_badge_clears_after_looking(self):
        self.sign_in(Client(), 'nobody', 'x')
        self.assertEqual(self.hub.get('/manage/').context['security_alerts'], 1)
        self.assertEqual(self.hub.get(URL + '?d=7&tab=signin&risk=2&q=nobody').context['page'].paginator.count, 1)
        self.assertEqual(self.hub.get('/manage/').context['security_alerts'], 0)

    def test_every_section_lists_its_pages(self):
        page = self.hub.get('/manage/team/add/')
        self.assertContains(page, 'data-sec="', count=len(access.SECTIONS))
        self.assertContains(page, 'Deal Sections')
