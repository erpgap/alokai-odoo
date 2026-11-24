# -*- coding: utf-8 -*-
# Copyright 2026 ERPGAP/PROMPTEQUATION LDA
# License LGPL-3.0 or later (http://www.gnu.org/licenses/lgpl).
"""Odoo's public website forms are closed unless the shop turns them on."""

from odoo.tests import HttpCase, tagged


@tagged('post_install', '-at_install', 'alokai')
class TestWebsiteForm(HttpCase):

    def _post(self, email):
        return self.url_open('/website/form/res.partner', data={'name': 'Form probe', 'email': email})

    def test_closed_by_default(self):
        self.env['ir.config_parameter'].sudo().set_param('alokai_website_forms', False)
        self.assertEqual(self._post('closed@example.com').status_code, 404)
        self.assertFalse(self.env['res.partner'].sudo().search([('email', '=', 'closed@example.com')]))

    def test_can_be_turned_on(self):
        self.env['ir.config_parameter'].sudo().set_param('alokai_website_forms', True)
        self.assertNotEqual(self._post('open@example.com').status_code, 404)
