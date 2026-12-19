"""Attacks on the shop and Seller Hub. Each test does what an attacker would do
and passes only when the site refuses it."""
import atexit
import io
import os
import shutil
import tempfile
from decimal import Decimal
from types import SimpleNamespace
from unittest import mock

from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from manage_portal.models import StaffUser
from store.models import (Cart, CartItem, Coupon, Enquiry, Favorite, Order, OrderItem, Product, SizeOption,
                          SavedAddress, UserProfile)
from store.test_buy_now_and_limits import ADDR, AJAX, KEYS, Base

GOOD_PW = 'Mango-Tree-4821'
MEDIA = tempfile.mkdtemp(prefix='craftx3d_test_')       # never the shop's real photos
atexit.register(shutil.rmtree, MEDIA, ignore_errors=True)


def png(name='a.png'):
    from PIL import Image
    b = io.BytesIO()
    Image.new('RGB', (8, 8), 'red').save(b, 'PNG')
    return SimpleUploadedFile(name, b.getvalue(), content_type='image/png')


def staff(username='boss', role='owner', password=GOOD_PW, **kw):
    s = StaffUser(username=username, full_name=username.title(), role=role, is_active=True, **kw)
    s.set_password(password)
    s.save()
    return s


def order_for(user, order_id, product, **kw):
    data = dict(user=user, order_id=order_id, full_name='V', phone='9500000000', email='v@x.com', address='Secret St',
                city='Salem', state='TN', pincode='635601', subtotal=500, total=500, status='pending', payment_status='paid')
    data.update(kw)
    o = Order.objects.create(**data)
    OrderItem.objects.create(order=o, product=product, product_name=product.name, quantity=1, unit_price=500)
    return o


class Clean(TestCase):
    def setUp(self):
        cache.clear()


class Shop(Base):
    def setUp(self):
        cache.clear()
        super().setUp()
        self.victim = User.objects.create_user('victim@x.com', 'victim@x.com', GOOD_PW, first_name='Victim')


# ─── Other people's data ─────────────────────────────────────────────────────
class OtherPeoplesDataTests(Shop):
    def test_cannot_open_someone_elses_order_invoice_or_payment(self):
        o = order_for(self.victim, 'CX11111111', self.a)
        for path in (f'/my-orders/{o.order_id}/', f'/my-orders/{o.order_id}/invoice/', f'/my-orders/{o.order_id}/download/',
                     f'/order-placed/{o.order_id}/', f'/payment/{o.order_id}/'):
            self.assertEqual(self.client.get(path).status_code, 404, path)
        for path in (f'/payment/{o.order_id}/cancel/', f'/payment/{o.order_id}/failed/'):
            self.assertNotContains(self.client.get(path, follow=True), 'Secret St')
        o.refresh_from_db()
        self.assertEqual(o.status, 'pending')

    def test_cannot_touch_someone_elses_address_or_cart(self):
        ad = SavedAddress.objects.create(user=self.victim, full_name='V', phone='9500000000', address_line1='Secret St',
                                         city='Salem', state='TN', pincode='635601')
        self.assertEqual(self.client.get(f'/addresses/{ad.pk}/edit/').status_code, 404)
        self.assertEqual(self.client.post(f'/addresses/{ad.pk}/delete/').status_code, 404)
        self.assertEqual(self.client.post(f'/addresses/{ad.pk}/set-default/').status_code, 404)
        cart = Cart.objects.create(user=self.victim)
        it = CartItem.objects.create(cart=cart, product=self.a, unit_price=500)
        self.client.post(f'/cart/update/{it.pk}/', {'action': 'remove'}, **AJAX)
        self.assertTrue(CartItem.objects.filter(pk=it.pk).exists())

    @override_settings(**KEYS)
    def test_cannot_ship_to_a_made_up_or_stolen_address(self):
        ad = SavedAddress.objects.create(user=self.victim, full_name='V', phone='9500000000', address_line1='Secret St',
                                         city='Salem', state='TN', pincode='635601')
        for bad in (ad.pk, 'abc', "1' OR 1=1", '9' * 40):
            self.add(self.a)
            r = self.client.post('/checkout/', {'selected_address_id': bad, 'email': 'a@b.com'})
            self.assertEqual(r.status_code, 302, bad)
        self.assertFalse(Order.objects.exists())

    def test_setting_the_default_address_needs_a_real_click(self):
        ad = SavedAddress.objects.create(user=self.user, full_name='V', phone='9500000000', address_line1='1 St',
                                         city='Salem', state='TN', pincode='635601')
        self.assertEqual(self.client.get(f'/addresses/{ad.pk}/set-default/').status_code, 405)


# ─── Paying less than the price ──────────────────────────────────────────────
@override_settings(**KEYS)
class PriceTrickTests(Shop):
    def test_posted_prices_are_ignored(self):
        self.client.post(f'/cart/add/{self.a.pk}/', {'quantity': 1, 'unit_price': '1', 'price': '1', 'base_price': '1', 'total': '1'}, **AJAX)
        self.assertEqual(CartItem.objects.get().unit_price, 500)

    def test_an_old_cart_does_not_keep_an_old_price(self):
        self.add(self.a)
        Product.objects.filter(pk=self.a.pk).update(base_price=900)
        r = self.client.post('/checkout/', ADDR)           # told about the new price before paying it
        self.assertFalse(Order.objects.exists())
        self.assertIn('/checkout/', r.url)
        self.assertContains(self.client.get('/checkout/'), '900')
        self.client.post('/checkout/', ADDR)
        self.assertEqual(Order.objects.get().total, 900)

    def test_a_price_drop_reaches_the_cart(self):
        self.add(self.a)
        Product.objects.filter(pk=self.a.pk).update(base_price=400)
        self.client.get('/cart/')
        self.assertEqual(CartItem.objects.get().unit_price, 400)

    def test_size_prices_are_kept_when_the_cart_is_checked(self):
        SizeOption.objects.create(product=self.a, label='Big', extra_price=120)
        self.client.post(f'/cart/add/{self.a.pk}/', {'quantity': 1, 'selected_size': 'Big'}, **AJAX)
        self.b.customization_data = {'section_order': ['size_options'], 'sections': {'size_options': {
            'enabled': True, 'title': 'Size', 'sizes': [{'label': 'S', 'price': 250}, {'label': 'L', 'price': 700}]}}}
        self.b.save()
        self.client.post(f'/cart/add/{self.b.pk}/', {'quantity': 1, 'custom_size': 'L'}, **AJAX)
        self.client.get('/cart/')
        self.assertEqual(sorted(CartItem.objects.values_list('unit_price', flat=True)), [620, 700])

    def test_made_up_size_is_refused(self):
        SizeOption.objects.create(product=self.a, label='Big', extra_price=120)
        r = self.client.post(f'/cart/add/{self.a.pk}/', {'quantity': 1, 'selected_size': 'Big but free'}, **AJAX)
        self.assertFalse(r.json()['success'])
        self.assertFalse(CartItem.objects.exists())

    def test_a_product_taken_off_sale_cannot_be_bought(self):
        self.add(self.a)
        Product.objects.filter(pk=self.a.pk).update(is_active=False)
        self.client.post('/checkout/', ADDR)
        self.assertFalse(Order.objects.exists())
        Product.objects.filter(pk=self.a.pk).update(is_active=True)
        url = self.add(self.b, buy_now=True).json()['checkout_url']
        Product.objects.filter(pk=self.b.pk).update(is_active=False)
        self.assertEqual(self.client.post(url, ADDR, follow=True).status_code, 200)
        self.assertFalse(Order.objects.exists())

    def test_silly_quantities(self):
        Product.objects.filter(pk=self.a.pk).update(track_inventory=False, max_order_quantity=0)
        for q in ('-5', '0', 'abc', '1e9', '99999999999999999999', '5000'):
            CartItem.objects.all().delete()
            r = self.client.post(f'/cart/add/{self.a.pk}/', {'quantity': q}, **AJAX)
            self.assertEqual(r.status_code, 200, q)
            for it in CartItem.objects.all():
                self.assertTrue(1 <= it.quantity <= 99, (q, it.quantity))

    def test_order_worth_nothing_is_not_created(self):
        self.add(self.a)
        Cart.objects.update(coupon=Coupon.objects.create(code='ALL', discount_type='percent', discount_value=100))
        self.client.post('/checkout/', ADDR)
        self.assertFalse(Order.objects.exists())

    def test_one_shopper_cannot_lock_up_the_stock_with_endless_unpaid_orders(self):
        Product.objects.filter(pk=self.a.pk).update(stock=500)
        for _ in range(16):
            self.add(self.a)
            self.client.post('/checkout/', ADDR)
        self.assertLessEqual(Order.objects.count(), 10)

    def test_coupon_codes_cannot_be_guessed(self):
        Coupon.objects.create(code='SECRET50', discount_type='percent', discount_value=50, is_secret=True)
        self.add(self.a)
        for i in range(15):
            self.client.post('/cart/coupon/', {'coupon_code': f'GUESS{i}'})
        r = self.client.post('/cart/coupon/', {'coupon_code': 'SECRET50'})
        self.assertFalse(r.json()['success'])


# ─── Fake payments ───────────────────────────────────────────────────────────
@override_settings(RAZORPAY_WEBHOOK_SECRET='hook', **KEYS)
class FakePaymentTests(Shop):
    def setUp(self):
        super().setUp()
        self.o = order_for(self.user, 'CX22222222', self.a, status='awaiting_payment', payment_status='pending',
                           razorpay_order_id='order_big')

    def unpaid(self):
        self.o.refresh_from_db()
        self.assertEqual(self.o.payment_status, 'pending')

    def test_fake_signature(self):
        for sig in ('x', '0' * 64, 'é'):
            d = {'razorpay_payment_id': 'pay_1', 'razorpay_order_id': 'order_big', 'razorpay_signature': sig}
            self.assertEqual(self.client.post('/payment/CX22222222/verify/', d).status_code, 400, sig)
            self.assertEqual(Client().post('/payment/CX22222222/callback/', d).status_code, 302)
        self.unpaid()

    def test_a_real_payment_for_a_cheap_order_cannot_pay_a_dear_one(self):
        import hashlib
        import hmac
        sig = hmac.new(b'secret', b'order_cheap|pay_1', hashlib.sha256).hexdigest()      # truly signed, other order
        d = {'razorpay_payment_id': 'pay_1', 'razorpay_order_id': 'order_cheap', 'razorpay_signature': sig}
        self.assertEqual(self.client.post('/payment/CX22222222/verify/', d).status_code, 400)
        Client().post('/payment/CX22222222/callback/', d)
        self.unpaid()

    def test_fake_webhook(self):
        for body in (b'{"event":"payment.captured"}', b'\xff\xfe\x00', b'', b'[]'):
            r = Client().post('/razorpay/webhook/', body, content_type='application/json', HTTP_X_RAZORPAY_SIGNATURE='bad')
            self.assertEqual(r.status_code, 400, body)
        self.unpaid()

    def test_callback_does_not_tell_which_order_numbers_exist(self):
        real = Client().post('/payment/CX22222222/callback/', {})
        fake = Client().post('/payment/CX99999999/callback/', {})
        self.assertEqual(real.url.replace('CX22222222', ''), fake.url.replace('CX99999999', ''))


# ─── Stealing or guessing accounts ───────────────────────────────────────────
class AccountAttackTests(Clean):
    def wrong(self, email, n=1, c=None, **kw):
        c = c or self.client
        for i in range(n):
            c.post('/accounts/login/', {'email': email, 'password': f'bad{i}'}, **kw)

    def test_changing_the_address_header_does_not_reset_the_limit(self):
        User.objects.create_user('v@x.com', 'v@x.com', GOOD_PW)
        for i in range(12):
            self.client.post('/accounts/login/', {'email': 'v@x.com', 'password': 'bad'}, HTTP_X_FORWARDED_FOR=f'9.9.9.{i}', HTTP_CF_CONNECTING_IP=f'9.9.9.{i}')
        self.client.post('/accounts/login/', {'email': 'v@x.com', 'password': GOOD_PW})
        self.assertNotIn('_auth_user_id', self.client.session)

    def test_one_password_against_many_accounts_is_stopped(self):
        User.objects.create_user('v@x.com', 'v@x.com', GOOD_PW)
        for i in range(40):
            self.client.post('/accounts/login/', {'email': f'p{i}@x.com', 'password': GOOD_PW})
        self.client.post('/accounts/login/', {'email': 'v@x.com', 'password': GOOD_PW})
        self.assertNotIn('_auth_user_id', self.client.session)

    def test_an_attacker_cannot_lock_the_real_customer_out(self):
        User.objects.create_user('v@x.com', 'v@x.com', GOOD_PW)
        self.wrong('v@x.com', 10, REMOTE_ADDR='6.6.6.6')
        home = Client(REMOTE_ADDR='5.5.5.5')
        home.post('/accounts/login/', {'email': 'v@x.com', 'password': GOOD_PW})
        self.assertIn('_auth_user_id', home.session)

    def reg(self, **kw):
        d = dict(full_name='New Person', phone='9500000001', email='new@x.com', password=GOOD_PW, confirm_password=GOOD_PW, agree_terms='on')
        d.update(kw)
        return self.client.post('/accounts/register/', d)

    def test_easy_passwords_are_refused(self):
        for p in ('password', '12345678', 'qwertyui', '99999999'):
            self.assertEqual(self.reg(password=p, confirm_password=p).status_code, 200)
        self.assertFalse(User.objects.exists())
        self.assertEqual(self.reg().status_code, 302)

    def test_very_long_name_does_not_crash_sign_up(self):
        self.reg(full_name='N' * 190)
        self.assertLessEqual(len(User.objects.get().first_name), 150)

    def test_accounts_cannot_be_mass_created(self):
        for i in range(25):
            self.client = Client()
            self.reg(email=f'n{i}@x.com', phone=f'95000000{i:02d}')
        self.assertLessEqual(User.objects.count(), 10)

    def test_reset_link_works_once_and_signs_the_thief_out(self):
        from django.contrib.auth.tokens import default_token_generator
        from django.utils.encoding import force_bytes
        from django.utils.http import urlsafe_base64_encode
        u = User.objects.create_user('v@x.com', 'v@x.com', GOOD_PW)
        thief = Client()
        thief.force_login(u)
        url = f'/accounts/reset-password/{urlsafe_base64_encode(force_bytes(u.pk))}/{default_token_generator.make_token(u)}/'
        self.client.post(url, {'password': 'password', 'confirm_password': 'password'})
        u.refresh_from_db()
        self.assertTrue(u.check_password(GOOD_PW))                         # too easy: not changed
        self.client.post(url, {'password': 'New-Lemon-777', 'confirm_password': 'New-Lemon-777'})
        u.refresh_from_db()
        self.assertTrue(u.check_password('New-Lemon-777'))
        self.assertEqual(thief.get('/accounts/profile/').status_code, 302)
        self.client.post(url, {'password': 'Again-Lemon-777', 'confirm_password': 'Again-Lemon-777'})
        u.refresh_from_db()
        self.assertTrue(u.check_password('New-Lemon-777'))

    def test_reset_page_survives_rubbish_links(self):
        for uid in ('zzz', 'AA', 'OTk5OTk5OTk5OTk5OTk5OTk5OTk5OTk5OTk', '%00'):
            self.assertIn(self.client.get(f'/accounts/reset-password/{uid}/x-y/').status_code, (200, 400), uid)

    def test_forgot_password_does_not_reveal_accounts(self):
        User.objects.create_user('v@x.com', 'v@x.com', GOOD_PW)
        with mock.patch('store.emails._send_via_brevo'):
            a = self.client.post('/accounts/forgot-password/', {'email': 'v@x.com'})
            b = self.client.post('/accounts/forgot-password/', {'email': 'nobody@x.com'})
        self.assertEqual((a.status_code, a.url), (b.status_code, b.url))

    def test_sign_in_never_sends_people_to_another_site(self):
        User.objects.create_user('v@x.com', 'v@x.com', GOOD_PW)
        for n in ('https://evil.com', '//evil.com', '/\\evil.com', 'javascript:alert(1)', 'http:evil.com'):
            c = Client()
            r = c.post('/accounts/login/?next=' + n, {'email': 'v@x.com', 'password': GOOD_PW})
            self.assertEqual(r.url, '/', n)

    def test_another_site_cannot_sign_people_out(self):
        self.client.force_login(User.objects.create_user('v'))
        self.client.get('/accounts/logout/', HTTP_SEC_FETCH_SITE='cross-site')
        self.assertIn('_auth_user_id', self.client.session)
        self.client.get('/accounts/logout/', HTTP_SEC_FETCH_SITE='same-origin')
        self.assertNotIn('_auth_user_id', self.client.session)


class GoogleLinkTests(Clean):
    """Attack: sign up with the victim's email and a password, then wait for the victim to use Google."""
    def google(self, email, verified=True):
        from allauth.account.models import EmailAddress
        from store.adapters import CustomSocialAccountAdapter
        req = self.client.get('/accounts/login/').wsgi_request
        linked = []
        sl = SimpleNamespace(is_existing=False, user=User(email=email), email_addresses=[EmailAddress(email=email, verified=verified)],
                             connect=lambda r, u: linked.append(u))
        try:
            CustomSocialAccountAdapter().pre_social_login(req, sl)
        except Exception as e:
            if type(e).__name__ != 'ImmediateHttpResponse':
                raise
        return linked

    def test_planted_password_stops_working_once_the_owner_of_the_email_arrives(self):
        u = User.objects.create_user('v@x.com', 'v@x.com', 'Attacker-Pass-1')
        thief = Client()
        thief.force_login(u)
        self.assertEqual(self.google('v@x.com'), [u])
        u.refresh_from_db()
        self.assertFalse(u.check_password('Attacker-Pass-1'))
        self.assertEqual(thief.get('/accounts/profile/').status_code, 302)

    def test_password_is_kept_when_the_email_was_already_proven(self):
        from allauth.account.models import EmailAddress
        u = User.objects.create_user('v@x.com', 'v@x.com', GOOD_PW)
        EmailAddress.objects.create(user=u, email='v@x.com', verified=True, primary=True)
        self.google('v@x.com')
        u.refresh_from_db()
        self.assertTrue(u.check_password(GOOD_PW))

    def test_google_sign_up_only_uses_the_email_google_confirmed(self):
        from allauth.account.models import EmailAddress
        from allauth.socialaccount.models import SocialAccount, SocialLogin
        from store.forms import CustomSocialSignupForm
        me = User(username='me@x.com', email='me@x.com')
        sl = SocialLogin(user=me, account=SocialAccount(provider='google', uid='1'), email_addresses=[EmailAddress(email='me@x.com', verified=True)])
        form = CustomSocialSignupForm({'email': 'victim@x.com', 'full_name': 'Me', 'agree_terms': 'on'}, sociallogin=sl)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data['email'], 'me@x.com')

    def test_unproven_google_email_and_admin_accounts_are_not_linked(self):
        User.objects.create_user('v@x.com', 'v@x.com', GOOD_PW)
        User.objects.create_superuser('root', 'root@x.com', GOOD_PW)
        self.assertEqual(self.google('v@x.com', verified=False), [])
        self.assertEqual(self.google('root@x.com'), [])


# ─── Getting into Seller Hub / Django admin ──────────────────────────────────
class SellerHubAttackTests(Clean):
    def login(self, c, username='boss', password=GOOD_PW, tab='owner', **kw):
        return c.post('/manage/login/', {'username': username, 'password': password, 'login_as': tab}, **kw)

    def test_lockout_cannot_be_dodged_with_headers(self):
        staff()
        for i in range(6):
            self.login(self.client, password='bad', HTTP_X_FORWARDED_FOR=f'9.9.9.{i}', HTTP_CF_CONNECTING_IP=f'9.9.9.{i}')
        self.login(self.client)
        self.assertNotIn('staff_id', self.client.session)

    def test_many_usernames_from_one_place_are_stopped(self):
        staff()
        for i in range(30):
            self.login(self.client, username=f'u{i}')
        self.login(self.client)
        self.assertNotIn('staff_id', self.client.session)

    def test_owner_is_not_locked_out_by_an_attacker_elsewhere(self):
        staff()
        for i in range(8):
            self.login(self.client, password='bad', REMOTE_ADDR='6.6.6.6')
        home = Client(REMOTE_ADDR='5.5.5.5')
        self.login(home)
        self.assertIn('staff_id', home.session)

    def test_new_password_signs_the_thief_out(self):
        s = staff()
        self.login(self.client)
        self.assertEqual(self.client.get('/manage/dashboard/').status_code, 200)
        s.refresh_from_db()
        s.set_password('Another-Pass-99')
        s.save()
        self.assertEqual(self.client.get('/manage/dashboard/').status_code, 302)

    def test_owner_changing_own_password_stays_signed_in(self):
        s = staff()
        self.login(self.client)
        r = self.client.post(f'/manage/team/{s.pk}/edit/', {'username': 'boss', 'full_name': 'Boss', 'role': 'owner', 'is_active': 'on', 'password': 'Another-Pass-99'})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.client.get('/manage/dashboard/').status_code, 200)

    def test_easy_staff_passwords_are_refused(self):
        staff()
        self.login(self.client)
        for p in ('qq', '123456', 'password', 'helper12'):
            self.client.post('/manage/team/add/', {'username': 'helper12', 'role': 'staff', 'is_active': 'on', 'password': p})
        self.assertEqual(StaffUser.objects.count(), 1)

    def test_deploying_again_does_not_sign_the_owner_out(self):
        from django.core.management import call_command
        with mock.patch.dict(os.environ, {'STAFF_ADMIN_USERNAME': 'boss', 'STAFF_ADMIN_PASSWORD': GOOD_PW}):
            call_command('create_staff_admin', stdout=io.StringIO())
            self.login(self.client)
            call_command('create_staff_admin', stdout=io.StringIO())
        self.assertEqual(self.client.get('/manage/dashboard/').status_code, 200)

    def test_setup_script_makes_random_passwords_and_leaves_existing_accounts_alone(self):
        from django.core.management import call_command
        out = io.StringIO()
        call_command('first_admin', stdout=out)
        s = StaffUser.objects.get()
        self.assertFalse(s.check_password('admin123') or s.check_password('admin'))
        before = s.password_hash
        call_command('first_admin', stdout=io.StringIO())
        self.assertEqual(StaffUser.objects.get().password_hash, before)

    def test_easy_password_owners_are_told(self):
        staff(password='qq')
        self.assertContains(self.client.post('/manage/login/', {'username': 'boss', 'password': 'qq', 'login_as': 'owner'}, follow=True), 'easy to guess')

    def test_django_admin_guessing_is_stopped(self):
        User.objects.create_superuser('root', 'root@x.com', GOOD_PW)
        for i in range(6):
            self.client.post('/admin/login/', {'username': 'root', 'password': 'bad'}, HTTP_X_FORWARDED_FOR=f'9.9.9.{i}')
        self.client.post('/admin/login/', {'username': 'root', 'password': GOOD_PW})
        self.assertNotIn('_auth_user_id', self.client.session)
        home = Client(REMOTE_ADDR='5.5.5.5')
        home.post('/admin/login/', {'username': 'root', 'password': GOOD_PW})
        self.assertIn('_auth_user_id', home.session)

    def test_staff_cannot_make_themselves_owner(self):
        s = staff('helper', 'staff', permissions={'products': 'edit'})
        self.login(self.client, 'helper', tab='staff')
        for url in (f'/manage/team/{s.pk}/edit/', '/manage/team/add/', f'/manage/logins/{s.pk}/delete/', '/manage/logins/'):
            r = self.client.post(url, {'username': 'helper', 'role': 'owner', 'is_active': 'on', 'password': GOOD_PW})
            self.assertEqual(r.status_code, 403, url)
        self.assertEqual(StaffUser.objects.get().role, 'staff')

    def test_customer_login_is_not_a_seller_login(self):
        self.client.force_login(User.objects.create_superuser('root', 'root@x.com', GOOD_PW))
        self.assertIn('/manage/login/', self.client.get('/manage/dashboard/').url)

    def test_private_pages_are_not_kept_by_the_browser(self):
        staff()
        self.login(self.client)
        self.assertIn('no-store', self.client.get('/manage/dashboard/').get('Cache-Control', ''))

    def test_customer_text_cannot_run_as_a_spreadsheet_formula(self):
        staff()
        self.login(self.client)
        p = Product.objects.create(name='=HYPERLINK("http://evil")', slug='p', base_price=5)
        u = User.objects.create_user('c', 'c@x.com', 'x', first_name='=cmd|calc')
        order_for(u, 'CX33333333', p, full_name='=cmd|calc', city='@SUM(1)')
        order_for(u, 'CX33333334', p, full_name='=cmd|calc', status='delivered')
        order_for(u, 'CX33333335', p, full_name='=cmd|calc', status='cancelled')
        for n in ('inventory', 'orders', 'delivered', 'cancelled', 'customers'):
            text = self.client.get(f'/manage/export/{n}/').content.decode()
            for cell in ('=cmd', '@SUM', '=HYPERLINK'):
                self.assertNotRegex(text, r'(^|,|\n)"?' + cell, n)
        self.assertIn("'=cmd", text)


# ─── Forged clicks, scripts in text, bad files ───────────────────────────────
@override_settings(MEDIA_ROOT=MEDIA)
class InjectionTests(Shop):
    XSS = '"><script>alert(1)</script><img src=x onerror=alert(1)>'

    def test_forms_from_other_sites_are_refused(self):
        c = Client(enforce_csrf_checks=True)
        c.force_login(self.user)
        for url in (f'/cart/add/{self.a.pk}/', '/cart/coupon/', '/checkout/', '/accounts/profile/', '/addresses/add/', '/help/',
                    '/accounts/login/', '/accounts/register/', '/manage/login/', f'/favorites/toggle/{self.a.pk}/', '/admin/login/'):
            self.assertEqual(c.post(url, {}).status_code, 403, url)

    def test_scripts_in_customer_text_are_shown_as_text(self):
        o = order_for(self.user, 'CX44444444', self.a, full_name=self.XSS, address=self.XSS, notes=self.XSS, city=self.XSS)
        OrderItem.objects.filter(order=o).update(customization_data={'choices': {self.XSS: self.XSS}}, product_name=self.XSS)
        Enquiry.objects.create(full_name=self.XSS, phone='9500000000', email='a@b.com', subject=self.XSS, message=self.XSS)
        self.user.first_name = self.XSS[:140]
        self.user.save()
        staff()
        boss = Client()
        boss.post('/manage/login/', {'username': 'boss', 'password': GOOD_PW, 'login_as': 'owner'})
        pages = [(self.client, u) for u in ('/', '/account/', '/my-orders/', '/my-orders/CX44444444/', '/my-orders/CX44444444/invoice/',
                                            '/accounts/profile/', '/products/?q=' + self.XSS, '/help/')]
        pages += [(boss, u) for u in ('/manage/', '/manage/orders/', '/manage/orders/CX44444444/', '/manage/orders/CX44444444/invoice/',
                                      '/manage/orders/CX44444444/printing-invoice/', '/manage/enquiries/', '/manage/customers/',
                                      f'/manage/customers/{self.user.pk}/', '/manage/orders/?q=' + self.XSS)]
        for c, u in pages:
            r = c.get(u)
            self.assertEqual(r.status_code, 200, u)
            self.assertNotIn('<script>alert(1)', r.content.decode(), u)
            self.assertNotIn('<img src=x', r.content.decode(), u)

    def test_fake_pictures_are_refused(self):
        fakes = [SimpleUploadedFile('a.jpg', b'<html><script>alert(1)</script>', content_type='image/jpeg'),
                 SimpleUploadedFile('a.png', b'MZ\x90\x00' * 50, content_type='image/png'),
                 SimpleUploadedFile('a.svg', b'<svg onload=alert(1)>', content_type='image/svg+xml'),
                 SimpleUploadedFile('a.heic', b'not a heic file at all', content_type='image/heic')]
        for f in fakes:
            r = self.client.post(f'/cart/add/{self.a.pk}/', {'quantity': 1, 'custom_photo': f}, **AJAX)
            self.assertEqual(r.status_code, 400, f.name)
        self.assertFalse(CartItem.objects.exists())

    def test_real_pictures_still_work(self):
        from django.core.files.storage import default_storage
        heic = SimpleUploadedFile('b.heic', b'\x00\x00\x00\x18ftypheic' + b'\0' * 40, content_type='image/heic')
        for f in (png(), heic):
            with mock.patch.object(type(default_storage._wrapped or default_storage), 'save', return_value='x/y.png'):
                r = self.client.post(f'/cart/add/{self.a.pk}/', {'quantity': 1, 'custom_photo': f}, **AJAX)
            self.assertTrue(r.json()['success'], f.name)
        self.assertEqual(CartItem.objects.filter(customization_data__has_key='uploaded_photos').count(), 2)

    def test_too_many_pictures_at_once(self):
        r = self.client.post(f'/cart/add/{self.a.pk}/', {'quantity': 1, **{f'custom_photo_{i}': png() for i in range(40)}}, **AJAX)
        self.assertEqual(r.status_code, 400)

    def test_huge_text_is_cut(self):
        self.client.post('/cart/save-notes/', {'notes': 'x' * 100000})
        self.assertLessEqual(len(Cart.objects.get(user=self.user).notes), 2000)
        self.a.customization_data = {'section_order': ['text_fields', 'suggestion_box'], 'sections': {
            'text_fields': {'enabled': True, 'fields': [{'label': 'Name'}]}, 'suggestion_box': {'enabled': True}}}
        self.a.save()
        self.client.post(f'/cart/add/{self.a.pk}/', {'quantity': 1, 'custom_field_0': 'x' * 100000, 'custom_suggestion': 'y' * 100000}, **AJAX)
        self.assertLess(len(str(CartItem.objects.get().customization_data)), 4000)

    def test_favourite_button_never_leaves_the_site(self):
        r = self.client.post(f'/favorites/toggle/{self.a.pk}/', HTTP_REFERER='https://evil.com/x')
        self.assertNotIn('evil', r.url)
        self.assertEqual(Favorite.objects.count(), 1)

    def test_pincode_lookup_only_takes_pincodes(self):
        with mock.patch('urllib.request.urlopen', side_effect=OSError) as net:
            for p in ('..', 'abc', '12345', '1234567', '６３５６０１'):
                self.client.get(f'/api/pincode/{p}/')
            self.assertFalse(net.called)
            for i in range(80):
                self.client.get(f'/api/pincode/{600000 + i}/')
            self.assertLessEqual(net.call_count, 40)

    def test_safety_headers(self):
        r = self.client.get('/')
        self.assertEqual(r['X-Frame-Options'], 'DENY')
        self.assertEqual(r['X-Content-Type-Options'], 'nosniff')
        csp = r.get('Content-Security-Policy', '')
        for part in ("object-src 'none'", "base-uri 'self'", "frame-ancestors 'none'"):
            self.assertIn(part, csp)


# ─── Every page, with rubbish in the address ─────────────────────────────────
class ErrorPageTests(Shop):
    def test_wrong_addresses_and_stale_forms_get_a_proper_page(self):
        r = self.client.get('/no-such-page/')
        self.assertContains(r, "We can't find that page", status_code=404, html=False)
        self.assertContains(self.client.get('/?q=%00'), 'Go to the home page', status_code=400)
        self.assertContains(Client(enforce_csrf_checks=True).post('/accounts/login/', {}), 'open too long', status_code=403)

    def test_a_crash_shows_a_proper_page_without_details(self):
        c = Client(raise_request_exception=False)
        with mock.patch('store.views.render', side_effect=RuntimeError('secret detail')):
            r = c.get('/')
        self.assertContains(r, 'Something went wrong on our side', status_code=500)
        self.assertNotContains(r, 'secret detail', status_code=500)


class CrawlTests(Shop):
    BAD = ['', '?q=%00', "?q=' OR 1=1--", '?q=' + 'x' * 5000, '?min_price=NaN&max_price=Infinity', '?min_price=1e999999', '?max_price=-1',
           '?page=999999999999999999999', '?page=abc&sort=zzz&status=zzz&category=zzz&rating=9', '?from=9999-99-99&to=0001-01-01',
           '?from=0001-01-01&to=9999-12-31', '?days=99999999999&range=zzz&period=zzz', '?product=99999999999999999999999&order=%00',
           '?member=99999999999999999999999&action=x&section=x&type=x&tab=x&view=x', '?buy_now=99999999999999999999999', '?export=csv&q=%27']

    def urls(self, ns):
        from importlib import import_module
        order_for(self.user, 'CX55555555', self.a)
        vals = {'pk': 1, 'order_id': 'CX55555555', 'slug': 'alpha', 'product_id': self.a.pk, 'address_id': 1, 'item_id': 1, 'pincode': '635601',
                'token': 'bad', 'uidb64': 'MQ', 'vid': 'x', 'direction': 'up', 'file_pk': 1}
        for p in import_module(ns).urlpatterns:
            kw = {k: vals[k] for k in p.pattern.converters}
            name = ('store:' if ns == 'store.urls' else 'manage:') + p.name
            if p.name == 'logout':
                continue
            yield name, reverse(name, kwargs=kw)
            if any(v == 1 or k.endswith('id') and k != 'order_id' for k, v in kw.items()):
                yield name, reverse(name, kwargs={k: (10 ** 25 if isinstance(v, int) else v) for k, v in kw.items()})

    def crawl(self, c, ns):
        bad = []
        c.raise_request_exception = False
        with mock.patch('urllib.request.urlopen', side_effect=OSError):
            for name, url in self.urls(ns):
                for q in self.BAD:
                    cache.clear()
                    code = c.get(url + q).status_code
                    if code >= 500:
                        bad.append((name, q[:40], code))
                        break
        return bad

    def test_shop_signed_out(self):
        self.assertEqual(self.crawl(Client(), 'store.urls'), [])

    def test_shop_signed_in(self):
        self.assertEqual(self.crawl(self.client, 'store.urls'), [])

    def test_seller_hub_signed_out_shows_nothing(self):
        c = Client()
        for name, url in self.urls('manage_portal.urls'):
            if name == 'manage:login':
                continue
            for r in (c.get(url), c.post(url, {})):
                self.assertIn(r.status_code, (302, 405), name)
                if r.status_code == 302:
                    self.assertTrue(r.url.startswith('/manage/login/'), (name, r.url))

    def test_seller_hub_owner(self):
        staff()
        c = Client()
        c.post('/manage/login/', {'username': 'boss', 'password': GOOD_PW, 'login_as': 'owner'})
        before = {m: m.objects.count() for m in (Product, Order, User, StaffUser, Coupon)}
        self.assertEqual(self.crawl(c, 'manage_portal.urls'), [])
        self.assertEqual(before, {m: m.objects.count() - (m is Order) for m in before})      # opening pages deletes nothing

    def test_staff_without_access_sees_nothing(self):
        staff('helper', 'staff', permissions={})
        c = Client()
        c.post('/manage/login/', {'username': 'helper', 'password': GOOD_PW, 'login_as': 'staff'})
        for name, url in self.urls('manage_portal.urls'):
            n = name.split(':')[1]
            if n in ('login', 'dashboard', 'checkout') or n.startswith('approval'):
                continue
            self.assertIn(c.get(url).status_code, (403, 405), name)

    def test_rubbish_posted_to_every_shop_form(self):
        c = self.client
        c.raise_request_exception = False
        bad = []
        keys = ('quantity', 'email', 'phone', 'full_name', 'coupon_code', 'notes', 'product', 'products', 'rating', 'next', 'address_line1', 'city',
                'state', 'pincode', 'selected_address_id', 'buy_now', 'selected_size', 'subject', 'message', 'password', 'confirm_password')
        with mock.patch('store.emails._send_via_brevo'), mock.patch('urllib.request.urlopen', side_effect=OSError):
            for name, url in self.urls('store.urls'):
                for v in ('', '\x00', '9' * 30, 'x' * 3000, "'; DROP TABLE store_order;--", '\ud83d\ude00'.encode('utf-16', 'surrogatepass').decode('utf-16')):
                    cache.clear()
                    r = c.post(url, {k: v for k in keys})
                    if r.status_code >= 500 and name != 'store:razorpay_webhook':
                        bad.append((name, v[:20]))
                        break
                c.force_login(self.user)
        self.assertEqual(bad, [])
        self.assertTrue(Order.objects.exists())
