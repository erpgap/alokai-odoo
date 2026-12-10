# -*- coding: utf-8 -*-
# Copyright 2026 ERPGAP/PROMPTEQUATION LDA
# License LGPL-3.0 or later (http://www.gnu.org/licenses/lgpl).

from odoo import models

from odoo.addons.payment_adyen import const as adyen_const

# Adyen codes of the wallets, alone ('applepay') or after the card brand ('mc_applepay'),
# and the Odoo payment method of each.
ADYEN_WALLETS = {
    'applepay': 'apple_pay',
    'googlepay': 'google_pay',
    'paywithgoogle': 'google_pay',
}


class PaymentTransaction(models.Model):
    _inherit = 'payment.transaction'

    def _adyen_alokai_get_payment_method(self, payment_method_data):
        """Odoo payment method of an Adyen ``paymentMethod``, an empty recordset when unknown.

        ``payment_method_data`` is a dict when it comes from the shopper or the API
        (``{'type': 'scheme', 'brand': 'visa'}``) and a code in a webhook (``'visa'``).
        Unlike core, a wallet code is known: 'mc_applepay' gives Apple Pay when Odoo has
        that method, else the card brand (Mastercard), and a card without its brand
        gives Card.
        """
        PaymentMethod = self.env['payment.method']
        is_card = False
        if isinstance(payment_method_data, dict):
            payment_method_type = payment_method_data.get('type') or ''
            is_card = payment_method_type == 'scheme'
            code = (payment_method_data.get('brand') or 'card') if is_card else payment_method_type
        else:
            code = payment_method_data or ''
        if not code:
            return PaymentMethod

        brand, _sep, wallet = code.rpartition('_')
        if code in ADYEN_WALLETS:
            brand, wallet = '', code
        elif wallet not in ADYEN_WALLETS:
            brand, wallet = code, ''

        if wallet:
            payment_method = PaymentMethod.search([('code', '=', ADYEN_WALLETS[wallet])], limit=1)
            if payment_method:
                return payment_method
        if brand:
            payment_method = PaymentMethod._get_from_code(
                brand, mapping=adyen_const.PAYMENT_METHODS_MAPPING
            )
            if payment_method:
                return payment_method
        if is_card:  # A brand Odoo does not have.
            return PaymentMethod.search([('code', '=', 'card')], limit=1)
        return PaymentMethod

    def _apply_updates(self, payment_data):
        """Override to know the payment method of the Adyen wallets.

        Core looks the code up as it comes, so a wallet payment ('mc_applepay',
        'visa_googlepay', ...) kept the payment method the transaction was opened with.
        The code is replaced by the Odoo one before core reads it; everything else in
        the data is left as it is.
        """
        if self.provider_code == 'adyen' and payment_data.get('paymentMethod'):
            payment_method = self._adyen_alokai_get_payment_method(payment_data['paymentMethod'])
            if payment_method:
                payment_data = dict(payment_data, paymentMethod=payment_method.code)
        return super()._apply_updates(payment_data)
