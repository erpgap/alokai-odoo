# -*- coding: utf-8 -*-
# Copyright 2024 ERPGAP/PROMPTEQUATION LDA
# License LGPL-3.0 or later (http://www.gnu.org/licenses/lgpl).

from odoo.tests import tagged

from .common import AlokaiGraphQLCommon


@tagged('post_install', '-at_install', 'alokai')
class TestGiftCardPayment(AlokaiGraphQLCommon):
    """`makeGiftCardPayment` confirms a cart with nothing to pay: only a gift
    card or coupon may be the reason. The shopper is logged in with a full
    address, so the customer details check never refuses them here."""

    def _cart(self):
        self._login()
        mutation = """
            mutation ($products: [ProductInput!]!) {
              cartAddMultipleItems(products: $products) { order { id } }
            }
        """
        variant = self.product.product_variant_id
        body = self._gql(mutation, {'products': [{'id': variant.id, 'quantity': 1}]})
        order_id = body['data']['cartAddMultipleItems']['order']['id']
        return self.env['sale.order'].sudo().browse(order_id)

    def _pay_with_gift_card(self, order):
        done = self._gql("mutation { makeGiftCardPayment { done } }")['data']['makeGiftCardPayment']['done']
        self.env.invalidate_all()
        return done

    def test_empty_cart_is_not_confirmed(self):
        order = self._cart()
        order.order_line.unlink()
        self.assertFalse(order.amount_total)

        self.assertFalse(self._pay_with_gift_card(order))
        self.assertEqual(order.state, 'draft')

    def test_free_cart_without_gift_card_is_not_confirmed(self):
        order = self._cart()
        order.order_line.write({'price_unit': 0.0})
        self.assertFalse(order.amount_total)

        self.assertFalse(self._pay_with_gift_card(order))
        self.assertEqual(order.state, 'draft')

    def test_cart_paid_by_gift_card_is_confirmed(self):
        program = self.env['loyalty.program'].sudo().create({
            'name': 'Alokai Gift Cards',
            'program_type': 'gift_card',
            'applies_on': 'future',
            'trigger': 'auto',
            'company_id': self.website.company_id.id,
            'rule_ids': [(0, 0, {
                'reward_point_amount': 1,
                'reward_point_mode': 'money',
                'reward_point_split': True,
            })],
            'reward_ids': [(0, 0, {
                'reward_type': 'discount',
                'discount': 1,
                'discount_mode': 'per_point',
                'discount_applicability': 'order',
            })],
        })
        card = self.env['loyalty.card'].sudo().create({'program_id': program.id, 'points': 100000})
        order = self._cart()

        body = self._gql('mutation { applyGiftCard(promo: "%s") { error } }' % card.code)
        self.assertFalse(body['data']['applyGiftCard']['error'])
        self.env.invalidate_all()
        self.assertFalse(order.amount_total, "the gift card pays the whole order")

        self.assertTrue(self._pay_with_gift_card(order))
        self.assertEqual(order.state, 'sale')
