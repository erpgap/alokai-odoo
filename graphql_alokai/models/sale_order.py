# -*- coding: utf-8 -*-
# Copyright 2024 ERPGAP/PROMPTEQUATION LDA
# License LGPL-3.0 or later (http://www.gnu.org/licenses/lgpl).
from odoo import models

class SaleOrder(models.Model):
    _inherit = "sale.order"

    def action_preview_sale_order(self):
        action = super().action_preview_sale_order()
        action['url'] = self.get_portal_url()
        return action

    def _alokai_is_paid_by_rewards(self):
        """Whether a gift card or coupon is what leaves nothing to pay on this
        order: it has products, and at least one reward line."""
        self.ensure_one()
        lines = self.order_line.filtered(lambda line: not line.display_type)
        products = lines.filtered(
            lambda line: not line.reward_id and not line.is_delivery and line.product_uom_qty > 0)
        return bool(products) and bool(lines.filtered('reward_id'))
