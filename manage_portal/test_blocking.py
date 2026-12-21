"""Seller Hub → Security → Blocked addresses: the owner blocks unknown addresses; nobody can lock out the team."""
from datetime import timedelta
from io import StringIO

from django.core.cache import cache
from django.core.management import call_command
from django.test import Client, TestCase, override_settings
from django.utils import timezone

from manage_portal import blocking
from manage_portal.models import BlockedAddress, SecurityEvent, SecurityOptions, StaffUser

BAD = '130.131.217.153'


@override_settings(PASSWORD_HASHERS=['django.contrib.auth.hashers.MD5PasswordHasher'])
class BlockingTests(TestCase):
    def setUp(self):
        cache.clear()
        blocking.changed()
        self.hub = Client()
        self.person('boss', 'owner')
        self.person('ravi', 'staff', {'products': 'view'})
        self.hub.post('/manage/login/', {'username': 'boss', 'password': 'pw123456', 'login_as': 'owner'})

    def tearDown(self):
        blocking.changed()

    def person(self, name, role, perms=None):
        u = StaffUser(username=name, full_name=name.title(), role=role, permissions=perms or {})
        u.set_password('pw123456')
        u.save()
        return u

    def block(self, ip=BAD, days='7', **kw):
        return self.hub.post('/manage/team/security/block/', {'ip': ip, 'days': days, 'reason': 'Looked for secret files', **kw})

    def test_blocked_address_sees_blocked_page_everywhere_but_the_payment_notice(self):
        self.block()
        b = BlockedAddress.objects.get()
        self.assertEqual((b.ip_address, b.created_by, b.auto), (BAD, 'Boss', False))
        self.assertAlmostEqual((b.until - timezone.now()).days, 6, delta=1)
        bot = Client(REMOTE_ADDR=BAD)
        for path in ('/', '/products/', '/manage/login/', '/wp-login.php', '/admin/'):
            r = bot.get(path)
            self.assertEqual(r.status_code, 403, path)
            self.assertContains(r, 'Access from your connection is blocked', status_code=403)
        self.assertNotEqual(bot.post('/razorpay/webhook/', '{}', content_type='application/json').status_code, 403)
        self.assertEqual(Client(REMOTE_ADDR='8.8.4.4').get('/').status_code, 200)       # everyone else is fine
        self.assertEqual(BlockedAddress.objects.get().hits, 5)
        self.assertFalse(SecurityEvent.objects.filter(ip_address=BAD).exists())       # no more noise in the log

    def test_unblock_and_time_limit(self):
        self.block()
        self.hub.post('/manage/team/security/unblock/', {'ip': BAD})
        self.assertFalse(BlockedAddress.objects.exists())
        self.assertEqual(Client(REMOTE_ADDR=BAD).get('/').status_code, 200)
        self.block(days='1')
        BlockedAddress.objects.update(until=timezone.now() - timedelta(minutes=1))
        blocking.changed()
        self.assertEqual(Client(REMOTE_ADDR=BAD).get('/').status_code, 200)              # ended by itself
        page = self.hub.get('/manage/team/security/blocked/')
        self.assertContains(page, 'Blocks that ended')
        self.block(days='0')
        self.assertIsNone(BlockedAddress.objects.get().until)

    def test_team_and_own_address_and_junk_cannot_be_blocked(self):
        Client(REMOTE_ADDR='223.185.22.1').post('/manage/login/', {'username': 'ravi', 'password': 'pw123456', 'login_as': 'staff'})
        for ip in ('223.185.22.1', '127.0.0.1', 'not-an-ip', '', '1.2.3.4; DROP TABLE'):
            self.block(ip)
        self.assertFalse(BlockedAddress.objects.exists())
        self.assertContains(self.hub.get('/manage/team/security/blocked/', follow=True), 'No address is blocked')

    def test_only_the_owner_can_block(self):
        ravi = Client()
        ravi.post('/manage/login/', {'username': 'ravi', 'password': 'pw123456', 'login_as': 'staff'})
        self.assertEqual(ravi.post('/manage/team/security/block/', {'ip': BAD, 'days': '7'}).status_code, 403)
        self.assertEqual(ravi.get('/manage/team/security/blocked/').status_code, 403)
        self.assertEqual(Client().post('/manage/team/security/block/', {'ip': BAD}).status_code, 302)   # to sign-in
        self.assertFalse(BlockedAddress.objects.exists())

    def test_automatic_blocking_only_when_switched_on(self):
        bot = Client(REMOTE_ADDR=BAD)
        for p in ('/a.php', '/b.php', '/c.php'):
            bot.get(p)
        self.assertFalse(BlockedAddress.objects.exists())
        self.hub.post('/manage/team/security/blocked/', {'auto_block': '1', 'auto_days': '30'})
        self.assertTrue(SecurityOptions.current().auto_block)
        for p in ('/d.php', '/e.php', '/f.php'):
            bot.get(p)
        b = BlockedAddress.objects.get()
        self.assertEqual((b.ip_address, b.auto), (BAD, True))
        self.assertAlmostEqual((b.until - timezone.now()).days, 29, delta=1)
        self.assertEqual(bot.get('/').status_code, 403)
        # a team member's address never is, even when it scans
        Client(REMOTE_ADDR='223.185.22.1').post('/manage/login/', {'username': 'ravi', 'password': 'pw123456', 'login_as': 'staff'})
        team = Client(REMOTE_ADDR='223.185.22.1')
        for p in ('/x.php', '/y.php', '/z.php', '/.env'):
            team.get(p)
        self.assertEqual(BlockedAddress.objects.count(), 1)

    def test_record_page_offers_block_and_shows_state(self):
        Client(REMOTE_ADDR=BAD).get('/wp-login.php')
        e = SecurityEvent.objects.get()
        page = self.hub.get(f'/manage/team/security/{e.pk}/')
        self.assertContains(page, f'Block {BAD}')
        self.block(next=f'/manage/team/security/{e.pk}/')
        page = self.hub.get(f'/manage/team/security/{e.pk}/')
        self.assertContains(page, 'This address is blocked')
        self.assertContains(page, f'Unblock {BAD}')
        listing = self.hub.get('/manage/team/security/')
        self.assertContains(listing, 'Blocked addresses <b class="bk-n">1</b>')
        self.assertContains(listing, '<span class="ml-pill is-bad">Blocked</span>')

    def test_unsafe_next_is_ignored(self):
        r = self.block(next='https://evil.example/')
        self.assertEqual(r['Location'], '/manage/team/security/blocked/')

    def test_server_command_unblocks(self):
        self.block()
        out = StringIO()
        call_command('unblock_ip', BAD, stdout=out)
        self.assertIn('unblocked', out.getvalue())
        self.assertFalse(BlockedAddress.objects.exists())
