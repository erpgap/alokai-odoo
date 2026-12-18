# -*- coding: utf-8 -*-
# Copyright 2026 ERPGAP/PROMPTEQUATION LDA
# License LGPL-3.0 or later (http://www.gnu.org/licenses/lgpl).

{
    # Application Information
    'name': 'Adyen Payment Acquirer to Alokai',
    'category': 'Accounting/Payment Acquirers',
    'version': '19.0.1.0.0',
    'summary': 'Adyen Payment Acquirer: Adapting Adyen to Alokai',

    # Author
    'author': "ERPGAP",
    'website': "https://www.erpgap.com/",
    'maintainer': 'ERPGAP',
    'license': 'LGPL-3',

    # Dependencies
    'depends': [
        'payment',
        'payment_adyen',
        'graphql_alokai',
    ],

    # Views
    'data': [
        'data/payment_method_data.xml',
    ],
    'assets': {
        'web.assets_frontend': [
            'payment_adyen_alokai/static/src/interactions/payment_form.js',
        ],
    },

    # Technical
    'installable': True,
    'application': False,
    'auto_install': False,
}
