# -*- coding: utf-8 -*-
# Copyright 2026 ERPGAP/PROMPTEQUATION LDA
# License LGPL-3.0 or later (http://www.gnu.org/licenses/lgpl).
import json

from odoo.tests.common import HttpCase, tagged

from odoo.addons.website_sale.tests.common import MockRequest


@tagged('post_install', '-at_install')
class TestProductBackend(HttpCase):
    """The product form of the backend shows the product's JSON-LD. The
    backend's requests are not website requests: there is no website on them."""

    def setUp(self):
        super().setUp()
        self.authenticate('admin', 'admin')

    def _call_kw(self, model, method, args, kwargs=None):
        response = self.url_open(
            f'/web/dataset/call_kw/{model}/{method}',
            data=json.dumps({'params': {
                'model': model, 'method': method, 'args': args, 'kwargs': kwargs or {},
            }}),
            headers={'Content-Type': 'application/json'},
        )
        body = response.json()
        self.assertNotIn('error', body, body.get('error', {}).get('data', {}).get('message'))
        return body['result']

    def test_a_new_product_form_opens(self):
        result = self._call_kw('product.template', 'onchange', [[], {}, [], {
            'name': {}, 'list_price': {}, 'pprint_json_ld': {},
        }])
        self.assertIn('value', result)

    def test_a_product_form_shows_the_visitor_price(self):
        """The backend prices the JSON-LD as the website prices it for a
        visitor: its pricelist and fiscal position, with the product's taxes."""
        product = self.env['product.template'].create({'name': 'Backend form', 'list_price': 12.5})
        website = self.env['website'].get_current_website()
        visitor_env = self.env(user=website.user_id, su=True)
        with MockRequest(visitor_env, website=website):
            shown = product.product_variant_id.with_env(visitor_env)._get_combination_info_variant()['price']

        [record] = self._call_kw('product.template', 'web_read', [[product.id]], {
            'specification': {'json_ld': {}},
        })
        self.assertEqual(json.loads(record['json_ld'])['offers']['price'], f'{shown:.2f}')
