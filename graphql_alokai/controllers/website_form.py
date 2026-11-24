# -*- coding: utf-8 -*-
# Copyright 2026 ERPGAP/PROMPTEQUATION LDA
# License LGPL-3.0 or later (http://www.gnu.org/licenses/lgpl).

from werkzeug.exceptions import NotFound

from odoo import http
from odoo.http import request

from odoo.addons.website.controllers.form import WebsiteForm


class AlokaiWebsiteForm(WebsiteForm):
    """The shop runs on the Alokai storefront: Odoo's public website forms are closed.

    Anyone can post them without logging in and create records (tasks, leads,
    tickets, contacts...) as the system user. A shop that uses them sets the
    system parameter `alokai_website_forms` to True.
    """

    @http.route()
    def website_form(self, model_name, **kwargs):
        if not request.env['ir.config_parameter'].sudo().get_param('alokai_website_forms'):
            raise NotFound()
        return super().website_form(model_name, **kwargs)
