"""Invoice, shipping label, barcode and the announcement strip's colours."""
from decimal import Decimal

from django.core.cache import cache
from django.test import Client, override_settings

from manage_portal.models import StaffUser
from store import barcode, invoice
from store.models import Order, OrderItem, StoreSettings
from store.test_buy_now_and_limits import Base, KEYS

D = Decimal


@override_settings(**KEYS)
class InvoiceTests(Base):
    def setUp(self):
        super().setUp()
        cache.clear()
        StoreSettings.objects.all().delete()
        self.s = StoreSettings.objects.create(company_legal_name='Craft Co', company_address='1 Mill Rd\nChennai', gst_number='33ABCDE1234F1Z5')
        self.hub = Client()
        u = StaffUser(username='boss', full_name='Boss', role='owner', permissions={})
        u.set_password('pw123456')
        u.save()
        self.hub.post('/manage/login/', {'username': 'boss', 'password': 'pw123456', 'login_as': 'owner'})

    def order(self, prices=((2, '300'), (1, '99.99')), discount='0', parcel='0', gift='0', state='Tamil Nadu', total=None, data=None, **kw):
        sub = sum(q * D(p) for q, p in prices)
        o = Order.objects.create(
            user=self.user, full_name='Asha <b>K', phone='9876543210', email='a@x.com', address='12 Beach St', city='Chennai', state=state,
            pincode='600001', subtotal=sub, discount_amount=D(discount), parcel_charge_total=D(parcel), gift_wrap=D(gift) > 0, gift_wrap_price=D(gift),
            total=D(total) if total else sub - D(discount) + D(parcel) + D(gift), **{'status': 'pending', 'payment_status': 'paid', **kw})
        for n, (q, p) in enumerate(prices):
            OrderItem.objects.create(order=o, product=self.b, product_name=f'Lamp {n}', quantity=q, unit_price=D(p), customization_data=data or {})
        return o

    def gst(self, **kw):
        StoreSettings.objects.update(show_gst_on_invoice=True, **kw)
        self.s.refresh_from_db()

    def test_rows_always_add_up_to_what_was_paid(self):
        cases = [dict(), dict(discount='77.77', parcel='40', gift='99'), dict(prices=((3, '33.33'),), discount='0.01'), dict(total='1000'),
                 dict(total='650'), dict(prices=((1, '10'),), discount='30', parcel='50'), dict(discount='699.99', parcel='20')]
        for gst in (False, True):
            if gst:
                self.gst()
            for case in cases:
                for state in ('Tamil Nadu', 'Kerala', 'Somewhere'):
                    o = self.order(state=state, **case)
                    v = invoice.build(o, self.s)
                    self.assertEqual(sum(r['net'] for r in v['rows']), o.total, case)
                    self.assertEqual(v['sum_taxable'] + v['sum_tax'], o.total, case)
                    self.assertEqual(sum(a for _, a in v['taxes']), v['sum_tax'], case)
                    self.assertEqual(sum(r['discount'] for r in v['rows']), o.discount_amount, case)

    def test_gst_kind_rate_and_title(self):
        o = self.order(prices=((1, '118'),))
        v = invoice.build(o, self.s)
        self.assertEqual((v['title'], v['taxes'], v['gstin']), ('Invoice', [], ''))          # GST off: no tax is claimed
        self.gst(hsn_code='9405')
        self.assertEqual(invoice.build(o, self.s)['taxes'], [('CGST 9%', D('9')), ('SGST 9%', D('9'))])
        o.state = 'Kerala'
        self.assertEqual(invoice.build(o, self.s)['taxes'], [('IGST 18%', D('18.00'))])
        o.state = 'Nowhere'
        self.assertEqual(invoice.build(o, self.s)['taxes'][0][0], 'GST 18%')
        self.gst(gst_rate=D('5'))
        o.state = 'KERALA '
        self.assertEqual(invoice.build(o, self.s)['taxes'], [('IGST 5%', D('5.62'))])
        page = self.client.get(f'/my-orders/{o.order_id}/invoice/')
        self.assertContains(page, '<h1>Tax Invoice</h1>')
        self.assertContains(page, 'HSN: 9405')

    def test_customer_and_seller_see_the_same_invoice(self):
        o = self.order(discount='50', coupon_code='SAVE50', razorpay_payment_id='pay_X1', notes='Ring the bell',
                       data={'choices': {'Text': 'Happy <i>Day', 'login_password': 'x'}, 'selected_size': 'Large'})
        mine = self.client.get(f'/my-orders/{o.order_id}/invoice/')
        hub = self.hub.get(f'/manage/orders/{o.order_id}/invoice/')
        for page in (mine, hub):
            for text in ('Craft Co', 'INV-' + o.order_id, 'Size: Large', 'Text: Happy &lt;i&gt;Day', 'Asha &lt;b&gt;K', 'SAVE50', 'pay_X1', '₹649.99',
                         'Six Hundred And Forty-Nine Rupees And Ninety-Nine Paise Only'):
                self.assertContains(page, text)
            self.assertNotContains(page, 'password')
            self.assertNotContains(page, 'Tax Invoice')
        self.assertContains(hub, 'Ring the bell')
        self.assertNotContains(mine, 'Ring the bell')
        self.assertNotContains(mine, 'window.addEventListener')
        self.assertContains(self.client.get(f'/my-orders/{o.order_id}/download/'), 'window.addEventListener')
        self.assertEqual(Client().get(f'/my-orders/{o.order_id}/download/').status_code, 302)      # to sign-in

    def test_label(self):
        o = self.order(courier='Delhivery', tracking_number='1490812345678901', data={'selected_size': 'Large'})
        page = self.hub.get(f'/manage/orders/{o.order_id}/printing-invoice/')
        for text in ('PREPAID', 'Delhivery', 'aria-label="Barcode 1490812345678901"', '600001', '12 Beach St', '1 Mill Rd', '3 items', '<span>(Large) Lamp 0</span>'):
            self.assertContains(page, text)
        self.assertNotContains(page, 'No tracking number yet')
        self.assertNotContains(page, 'class="nobill"')
        o = self.order(gift='99')
        page = self.hub.get(f'/manage/orders/{o.order_id}/printing-invoice/')
        self.assertContains(page, 'class="nobill"')               # a gift does not show its price
        self.assertContains(page, f'Barcode {o.order_id}')
        for status, pay, word in (('cancelled', 'refunded', 'REFUNDED'), ('cancelled', 'paid', 'CANCELLED'), ('awaiting_payment', 'pending', 'NOT PAID')):
            o = self.order(status=status, payment_status=pay)
            page = self.hub.get(f'/manage/orders/{o.order_id}/printing-invoice/')
            self.assertContains(page, word)
            self.assertContains(page, 'Do not ship')
            self.assertNotContains(page, 'PREPAID')

    def test_works_before_any_settings_are_saved(self):
        o = self.order()
        StoreSettings.objects.all().delete()
        for url in (f'/manage/orders/{o.order_id}/invoice/', f'/manage/orders/{o.order_id}/printing-invoice/'):
            self.assertEqual(self.hub.get(url).status_code, 200)

    def test_barcode_text(self):
        self.assertEqual([barcode.svg(x) for x in ('', None, 'é', 'x' * 33)], [''] * 4)
        self.assertIn('Barcode A&lt;1', barcode.svg('A<1'))
        self.assertEqual(barcode._codes('CX12345678')[0], 104)
        self.assertEqual(barcode._codes('123456'), [105, 12, 34, 56, (105 + 12 + 34 * 2 + 56 * 3) % 103, 106])

    def test_strip_colours_and_tax_settings(self):
        form = {'store_name': 'S', 'announcement_bar_enabled': 'on', 'announcement_bar_text': 'Christmas sale', 'gift_wrap_price': '99',
                'announcement_bg_color': '#b3261e', 'announcement_text_color': '#ffffff', 'gst_rate': '12', 'hsn_code': '9405'}
        self.assertContains(self.hub.get('/manage/settings/'), 'id="stSw"')
        self.hub.post('/manage/settings/', form)
        self.s.refresh_from_db()
        self.assertEqual((self.s.announcement_bg_color, self.s.gst_rate, self.s.hsn_code), ('#B3261E', D('12'), '9405'))
        self.assertContains(self.client.get('/'), 'style="background:#B3261E;color:#FFFFFF"')
        for bad in ('red;}', '#12', 'url(x)', '#GGGGGG'):
            self.hub.post('/manage/settings/', {**form, 'announcement_bg_color': bad, 'gst_rate': '900', 'hsn_code': 'abc'})
            self.s.refresh_from_db()
            self.assertEqual((self.s.announcement_bg_color, self.s.gst_rate, self.s.hsn_code), ('#B3261E', D('12'), '9405'))
