# -*- coding: utf-8 -*-
# Copyright 2026 ERPGAP/PROMPTEQUATION LDA
# License LGPL-3.0 or later (http://www.gnu.org/licenses/lgpl).
"""The payment method and the 3DS origin of storefront Adyen payments, with Adyen mocked."""

from unittest.mock import patch

from odoo.tests import tagged

from odoo.addons.graphql_alokai.tests.common import AlokaiGraphQLCommon

PAY_MUTATION = """
    mutation ($id: Int!, $ref: String!, $token: String!, $pm: GenericScalar!, $bi: GenericScalar!) {
      adyenPayments(providerId: $id, transactionReference: $ref, accessToken: $token,
                    paymentMethod: $pm, browserInfo: $bi) { adyenPayments }
    }
"""


@tagged('post_install', '-at_install', 'alokai')
class TestAdyenPaymentMethod(AlokaiGraphQLCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        cls.adyen = env['payment.provider'].search([('code', '=', 'adyen')], limit=1)
        cls.ideal = env.ref('payment.payment_method_ideal')
        cls.card = env.ref('payment.payment_method_card')
        cls.mastercard = env.ref('payment.payment_method_mastercard')
        cls.visa = env.ref('payment.payment_method_visa')
        if cls.adyen:
            cls.adyen.write({
                'state': 'test',
                'is_published': True,
                'adyen_merchant_account': 'AlokaiTest',
                'adyen_api_key': 'api-key',
                'adyen_client_key': 'test_client_key',
                'adyen_hmac_key': '0123456789ABCDEF',
                'adyen_api_url_prefix': 'test',
                # The storefront transaction is opened with the first one: iDEAL.
                'payment_method_ids': [(6, 0, (cls.ideal | cls.card | cls.mastercard).ids)],
            })
            # Odoo ships most payment methods archived; the lookups (core's too) skip those.
            (cls.ideal | cls.card | cls.mastercard | cls.visa).active = True
            cls.website.alokai_domain = 'shop.example.com'
        env.flush_all()

    def setUp(self):
        super().setUp()
        if not self.adyen:
            self.skipTest("No Adyen payment provider available")

    def _tx(self, reference='ALOKAI-ADYEN-PM', payment_method=None):
        return self.env['payment.transaction'].create({
            'provider_id': self.adyen.id,
            'payment_method_id': (payment_method or self.ideal).id,
            'amount': 10.0,
            'currency_id': self.sale_order.currency_id.id,
            'partner_id': self.partner.id,
            'reference': reference,
        })

    # ------------------------------------------------------------------ #
    #  Reading Adyen's payment method                                     #
    # ------------------------------------------------------------------ #
    def test_payment_method_codes(self):
        tx = self._tx()
        cases = [
            ({'type': 'scheme', 'brand': 'mc'}, self.mastercard),
            ({'type': 'scheme'}, self.card),
            ({'type': 'scheme', 'brand': 'brand_odoo_lacks'}, self.card),
            ({'type': 'ideal', 'issuer': '1121'}, self.ideal),
            ('visa', self.visa),
            ('mc_applepay', self.mastercard),
            ('visa_googlepay', self.visa),
        ]
        for data, expected in cases:
            with self.subTest(data=data):
                self.assertEqual(tx._adyen_alokai_get_payment_method(data), expected)
        for data in ('', None, {}, 'unknown_method_code'):
            with self.subTest(data=data):
                self.assertFalse(tx._adyen_alokai_get_payment_method(data))

    def test_wallet_method_wins_when_odoo_has_it(self):
        apple_pay = self.env['payment.method'].search([('code', '=', 'apple_pay')], limit=1)
        if not apple_pay:
            apple_pay = self.env['payment.method'].create({'name': 'Apple Pay', 'code': 'apple_pay'})
        tx = self._tx()
        self.assertEqual(tx._adyen_alokai_get_payment_method('mc_applepay'), apple_pay)
        self.assertEqual(tx._adyen_alokai_get_payment_method({'type': 'applepay'}), apple_pay)

    def test_webhook_wallet_payment_gets_the_card_brand(self):
        """An Apple Pay authorisation no longer keeps the method the tx was opened with."""
        tx = self._tx()
        tx._apply_updates({
            'merchantReference': tx.reference,
            'pspReference': 'PSP-WALLET',
            'eventCode': 'AUTHORISATION',
            'paymentMethod': 'mc_applepay',
            'resultCode': 'Authorised',
        })
        self.assertEqual(tx.payment_method_id, self.mastercard)
        self.assertEqual(tx.state, 'done')

    # ------------------------------------------------------------------ #
    #  The storefront /payments request                                   #
    # ------------------------------------------------------------------ #
    def _pay(self, payment_method, adyen_response):
        """Open a storefront transaction and pay it; return the tx and the request sent."""
        self._login()
        self.product.product_variant_id.sudo().write({'is_published': True})
        self._gql("""
            mutation ($p: [ProductInput!]!) {
              cartAddMultipleItems(products: $p) { order { id } }
            }
        """, {'p': [{'id': self.product.product_variant_id.id, 'quantity': 1}]})
        if not self.carrier:
            self.skipTest("No delivery carrier available to ready the cart")
        self._gql("""
            mutation ($id: Int!) { setShippingMethod(shippingMethodId: $id) { order { id } } }
        """, {'id': self.carrier.id})
        opened = self._gql("""
            mutation ($id: Int!) { adyenTransaction(providerId: $id) { transaction } }
        """, {'id': self.adyen.id})['data']['adyenTransaction']['transaction']
        tx = self.env['payment.transaction'].sudo().search(
            [('reference', '=', opened['reference'])], limit=1)
        # As in production: opened with the provider's first method, which is not what the
        # shopper pays with.
        tx.payment_method_id = self.ideal
        tx.flush_recordset()

        sent = {}

        def fake_send(provider_self, method, endpoint, **kwargs):
            sent.update(kwargs.get('json') or {})
            return dict(adyen_response, merchantReference=opened['reference'])

        with patch.object(type(self.env['payment.provider']), '_send_api_request', fake_send):
            self._gql(PAY_MUTATION, {
                'id': self.adyen.id,
                'ref': opened['reference'],
                'token': opened['access_token'],
                'pm': payment_method,
                'bi': {'userAgent': 'test'},
            })
        tx.invalidate_recordset()
        return tx, sent

    def test_storefront_card_payment_stuck_in_3ds(self):
        """A card payment waiting on 3DS is recorded as a card, and Adyen gets the shop origin."""
        tx, sent = self._pay(
            {'type': 'scheme', 'brand': 'mc', 'encryptedCardNumber': 'x'},
            {'resultCode': 'IdentifyShopper', 'action': {'type': 'threeDS2'}},
        )
        self.assertEqual(tx.payment_method_id, self.mastercard)
        # graphql_alokai keeps a storefront transaction waiting on the shopper in draft.
        self.assertEqual(tx.state, 'draft')
        self.assertEqual(sent['origin'], 'https://shop.example.com')

    def test_storefront_payment_method_without_brand(self):
        tx, _sent = self._pay(
            {'type': 'scheme', 'encryptedCardNumber': 'x'},
            {'resultCode': 'Refused', 'refusalReason': 'Refused', 'pspReference': 'PSP-REFUSED'},
        )
        self.assertEqual(tx.payment_method_id, self.card)
