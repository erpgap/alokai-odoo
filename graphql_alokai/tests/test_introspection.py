# -*- coding: utf-8 -*-
# Copyright 2024 ERPGAP/PROMPTEQUATION LDA
# License LGPL-3.0 or later (http://www.gnu.org/licenses/lgpl).
"""The API map (__schema, __type) is only readable in debug mode or by staff."""

import json

from odoo.tests import tagged
from odoo.tests.common import new_test_user

from .common import AlokaiGraphQLCommon

SCHEMA = '{ __schema { queryType { name } } }'


@tagged('post_install', '-at_install', 'alokai')
class TestIntrospection(AlokaiGraphQLCommon):

    def _post(self, query):
        response = self.url_open('/graphql/alokai', data=json.dumps({'query': query}),
                                 headers={'Content-Type': 'application/json'})
        return response.status_code, response.json()

    def test_visitor_cannot_read_the_schema(self):
        self.env['ir.config_parameter'].sudo().set_param('alokai_debug_mode', False)
        for query in (SCHEMA, '{ __type(name: "Mutation") { name } }'):
            with self.subTest(query=query):
                status, body = self._post(query)
                self.assertEqual(status, 400)
                self.assertEqual(body['errors'][0]['message'], 'GraphQL introspection is disabled.')

    def test_normal_queries_still_work(self):
        self.env['ir.config_parameter'].sudo().set_param('alokai_debug_mode', False)
        self._gql('{ __typename }')

    def test_debug_mode_and_staff_can(self):
        ICP = self.env['ir.config_parameter'].sudo()
        ICP.set_param('alokai_debug_mode', True)
        self.assertEqual(self._post(SCHEMA)[0], 200)
        ICP.set_param('alokai_debug_mode', False)
        new_test_user(self.env, login='alokai_introspection_staff', password='staff-pw-123',
                      groups='base.group_user')
        self.authenticate('alokai_introspection_staff', 'staff-pw-123')
        self.assertEqual(self._post(SCHEMA)[0], 200)
