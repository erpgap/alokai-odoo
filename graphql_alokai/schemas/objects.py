# -*- coding: utf-8 -*-
# Copyright 2024 ERPGAP/PROMPTEQUATION LDA
# License LGPL-3.0 or later (http://www.gnu.org/licenses/lgpl).

import graphene
from graphene.types import generic
from graphql import GraphQLError
from odoo import SUPERUSER_ID, _

from odoo.addons.graphql_base import OdooObjectType
from odoo.exceptions import AccessError
from odoo.tools.misc import get_lang
from odoo.http import request
from odoo.addons.auth_totp.controllers.home import TRUSTED_DEVICE_COOKIE
from odoo.addons.graphql_alokai.graphql.registry import type_registry
from odoo.addons.graphql_alokai.schemas.request_cache import (
    current_website, first_variant_with_image, get_pricing_info, get_template_pricing_info,
    is_in_wishlist, rating_stats, redis_stock_qty)
from odoo.addons.website_sale.models.website import (
    PRICELIST_SESSION_CACHE_KEY,
)
# --------------------- #
#       ENUMS           #
# --------------------- #

AddressType = graphene.Enum('AddressType', [('Contact', 'contact'), ('InvoiceAddress', 'invoice'),
                                            ('DeliveryAddress', 'delivery'), ('OtherAddress', 'other'),
                                            ('PrivateAddress', 'private')])

VariantCreateMode = graphene.Enum('VariantCreateMode', [('Instantly', 'always'), ('Dynamically', 'dynamically'),
                                                        ('NeverOption', 'no_variant')])

FilterVisibility = graphene.Enum('FilterVisibility', [('Visible', 'visible'), ('Hidden', 'hidden')])

OrderStage = graphene.Enum('OrderStage', [('Quotation', 'draft'), ('QuotationSent', 'sent'),
                                          ('SalesOrder', 'sale'), ('Locked', 'done'), ('Cancelled', 'cancel')])

InvoiceStatus = graphene.Enum('InvoiceStatus', [('UpsellingOpportunity', 'upselling'), ('FullyInvoiced', 'invoiced'),
                                                ('ToInvoice', 'to invoice'), ('NothingtoInvoice', 'no')])

InvoiceState = graphene.Enum('InvoiceState', [('Draft', 'draft'), ('Posted', 'posted'), ('Cancelled', 'cancel')])

PaymentTransactionState = graphene.Enum('PaymentTransactionState', [('Draft', 'draft'), ('Pending', 'pending'),
                                                               ('Authorized', 'authorized'), ('Confirmed', 'done'),
                                                               ('Canceled', 'cancel'), ('Error', 'error')])


def _taxes_info(taxes):
    """ The taxes of a combination info: one tax as `{id, name}`, several as a list of them. """
    if not taxes:
        return None
    values = [{'id': tax.id, 'name': tax.name} for tax in taxes]
    return values[0] if len(values) == 1 else values


class PageTypeEnum(graphene.Enum):
    STATIC = 'static'
    PRODUCTS = 'products'


class SortEnum(graphene.Enum):
    ASC = 'ASC'
    DESC = 'DESC'


# --------------------- #
#      Functions        #
# --------------------- #

def get_document_with_check_access(model, domain=[], order=None, limit=20, offset=0, access_token=None,
                                   error_msg='This document does not exist.'):
    if access_token:
        model = model.sudo()
        domain = [('access_token', '=', access_token)]
    document = model.search(domain, order=order, limit=limit, offset=offset)
    document_sudo = document.with_user(SUPERUSER_ID).exists()
    if document and not document_sudo:
        raise GraphQLError(_(error_msg))
    try:
        document.check_access('read')
    except AccessError:
        return []
    return document_sudo


def get_document_count_with_check_access(model, domain):
    try:
        model.check_access('read')
    except AccessError:
        return 0
    return model.search_count(domain)


def get_image_filename(object, name='name'):
    """
    Uses write_date timestamp as an unique identifier on the asset. This will make sure we keep it on cache (CDN,
    browser) until it changes.
    """
    image_name = object.env['ir.http']._slugify(getattr(object, name, '') or '')

    try:
        timestamp = int(object.write_date.timestamp())
    except ValueError as e:
        return 'image'

    # Remove '0x' prefix
    unique_id = hex(timestamp)[2:]

    if image_name:
        return f'{unique_id}_{image_name}'
    return unique_id


def get_image_url(object, field_name='image'):
    return f'/web/image/{object._name}/{object.id}/{field_name}'


def get_image_url_template(object, field_name='image'):
    """
    Returns a templated image URL with {width}/{height} placeholders that the
    frontend swaps for the size it needs, e.g.:
        /web/image/product.template/17/image_1920/{width}x{height}/69b4146c_shop-hobby-plus

    The Nuxt site replaces the tokens before rendering:
        url.replace('{width}', w).replace('{height}', h)

    The filename suffix is kept in the path so CDNs (Cloudflare, CloudFront, ...)
    cache each variant correctly. This combines `image` + `image_filename` into a
    single field so the website team can't forget to add the size or the filename.
    """
    base = get_image_url(object, field_name=field_name)
    filename = get_image_filename(object)
    return f'{base}/{{width}}x{{height}}/{filename}'

def get_parent_company(partner):
    if partner.parent_id:
        return get_parent_company(partner.parent_id)
    if partner.is_company:
        return partner
    return None


def format_tax_totals(tax_totals, currency):
    """``tax_totals`` with a ``formatted_<key>`` beside each amount in the
    document's currency (``*amount_currency``), in its subtotals and tax groups."""
    if not tax_totals:
        return None

    def with_formatted(values):
        return dict(values, **{'formatted_' + key: currency.format(value)
                               for key, value in values.items() if key.endswith('amount_currency')})

    return dict(with_formatted(tax_totals), subtotals=[
        dict(with_formatted(subtotal), tax_groups=[with_formatted(group) for group in subtotal['tax_groups']])
        for subtotal in tax_totals['subtotals']])


# --------------------- #
#       Objects         #
# --------------------- #

class Lead(OdooObjectType):
    id = graphene.Int(required=True)
    name = graphene.String()
    email = graphene.String()
    phone = graphene.String()
    company = graphene.String()
    subject = graphene.String()
    message = graphene.String()

    def resolve_name(self, info):
        return self.contact_name

    def resolve_email(self, info):
        return self.email_from

    def resolve_company(self, info):
        return self.partner_name

    def resolve_subject(self, info):
        return self.name

    def resolve_message(self, info):
        return self.description


class State(OdooObjectType):
    id = graphene.Int(required=True)
    name = graphene.String(required=True)
    code = graphene.String(required=True)


class Country(OdooObjectType):
    id = graphene.Int(required=True)
    name = graphene.String(required=True)
    code = graphene.String(required=True)
    states = graphene.List(graphene.NonNull(lambda: State))

    def resolve_states(self, info):
        return self.state_ids.sorted('name') or None


class Company(OdooObjectType):
    id = graphene.Int(required=True)
    name = graphene.String()
    street = graphene.String()
    street2 = graphene.String()
    city = graphene.String()
    country = graphene.Field(lambda: Country)
    state = graphene.Field(lambda: State)
    zip = graphene.String()
    email = graphene.String()
    phone = graphene.String()
    image = graphene.String()
    image_filename = graphene.String()
    image_url = graphene.String()
    vat = graphene.String()
    social_twitter = graphene.String()
    social_facebook = graphene.String()
    social_github = graphene.String()
    social_linkedin = graphene.String()
    social_youtube = graphene.String()
    social_instagram = graphene.String()

    def resolve_country(self, info):
        return self.country_id or None

    def resolve_state(self, info):
        return self.state_id or None

    def resolve_image(self, info):
        return get_image_url(self, field_name='image_1920')

    def resolve_image_filename(self, info):
        return get_image_filename(self)

    def resolve_image_url(self, info):
        return get_image_url_template(self, field_name='image_1920')


class Pricelist(OdooObjectType):
    id = graphene.Int()
    name = graphene.String()
    currency = graphene.Field(lambda: Currency)

    def resolve_currency(self, info):
        return self.currency_id or None


class Partner(OdooObjectType):
    id = graphene.Int(required=True)
    name = graphene.String()
    street = graphene.String()
    street2 = graphene.String()
    city = graphene.String()
    country = graphene.Field(lambda: Country)
    state = graphene.Field(lambda: State)
    zip = graphene.String()
    email = graphene.String()
    phone = graphene.String()
    address_type = AddressType()
    billing_address = graphene.Field(lambda: Partner)
    shipping_address = graphene.Field(lambda: Partner)
    is_company = graphene.Boolean(required=True)
    company = graphene.Field(lambda: Partner)
    contacts = graphene.List(graphene.NonNull(lambda: Partner))
    parent_id = graphene.Field(lambda: Partner)
    image = graphene.String()
    image_filename = graphene.String()
    image_url = graphene.String()
    vat = graphene.String()
    public_pricelist = graphene.Field(lambda: Pricelist)
    current_pricelist = graphene.Field(lambda: Pricelist)
    is_public = graphene.Boolean()
    company_name = graphene.String()
    company_reg_no = graphene.String()

    def resolve_country(self, info):
        return self.country_id or None

    def resolve_state(self, info):
        return self.state_id or None

    def resolve_address_type(self, info):
        return self.type or None

    def resolve_billing_address(self, info):
        billing_address = self.child_ids.filtered(lambda a: a.type and a.type == 'invoice')
        return billing_address and billing_address[0] or None

    def resolve_shipping_address(self, info):
        shipping_address = self.child_ids.filtered(lambda a: a.type and a.type == 'delivery')
        return shipping_address and shipping_address[0] or None

    def resolve_company(self, info):
        return self.company_id.partner_id or None

    def resolve_contacts(self, info):
        return self.child_ids or None

    def resolve_parent_id(self, info):
        return self.parent_id or None

    def resolve_image(self, info):
        return get_image_url(self, field_name='image_1920')

    def resolve_image_filename(self, info):
        return get_image_filename(self)

    def resolve_image_url(self, info):
        return get_image_url_template(self, field_name='image_1920')

    def resolve_public_pricelist(self, info):
        website = current_website(info)
        partner = website.user_id.sudo().partner_id

        # Get current cart if exists
        cart = website._get_and_cache_current_cart()

        return cart.pricelist_id if cart else partner.property_product_pricelist

    def resolve_current_pricelist(self, info):
        website = current_website(info)
        if not self._alokai_is_public() and self.property_product_pricelist:
            request.session[PRICELIST_SESSION_CACHE_KEY] = self.property_product_pricelist.id
        return website._get_and_cache_current_pricelist()

    def resolve_is_public(self, info):
        return not self or self._alokai_is_public()

    def resolve_company_name(self, info):
        company = get_parent_company(self)
        if company:
            return company.name
        return None

    def resolve_company_reg_no(self, info):
        company = get_parent_company(self)
        if company:
            return company.company_registry or ''
        return None


class WishlistItem(OdooObjectType):
    id = graphene.Int(required=True)
    partner = graphene.Field(lambda: Partner)
    product = graphene.Field(lambda: Product)

    def resolve_partner(self, info):
        return self.partner_id or None

    def resolve_product(self, info):
        return self.product_id or None


class User(OdooObjectType):
    id = graphene.Int(required=True)
    name = graphene.String(required=True)
    email = graphene.String(required=True)
    partner = graphene.Field(lambda: Partner)
    totp_required = graphene.Boolean()

    # alokai_limited_user: the session isn't logged in as this user (resetPassword,
    # login pending its second factor), so only the login and id are returned.
    def resolve_name(self, info):
        if self.env.context.get('alokai_limited_user'):
            return self.login
        return self.name

    def resolve_email(self, info):
        return self.login or None

    def resolve_partner(self, info):
        if self.env.context.get('alokai_limited_user'):
            return None
        return self.partner_id or None

    def resolve_totp_required(self, info):
        if bool(self._mfa_type()):
            cookies = request.httprequest.cookies
            key = cookies.get(TRUSTED_DEVICE_COOKIE)

            if key:
                user_match = request.env['auth_totp.device']._check_credentials_for_uid(
                    scope="browser", key=key, uid=self.id)
                if user_match:
                    return False
            return True

        return False


class Currency(OdooObjectType):
    id = graphene.Int(required=True)
    name = graphene.String()
    symbol = graphene.String()
    position = graphene.String(description="Where the symbol goes: 'before' or 'after' the amount")
    decimal_places = graphene.Int()
    rounding = graphene.Float()
    decimal_separator = graphene.String(description="The shop language's decimal separator")
    thousands_separator = graphene.String(description="The shop language's thousands separator")

    def resolve_decimal_separator(self, info):
        return get_lang(self.env).decimal_point

    def resolve_thousands_separator(self, info):
        return get_lang(self.env).thousands_sep


class Category(OdooObjectType):
    id = graphene.Int(required=True)
    name = graphene.String()
    image = graphene.String()
    image_filename = graphene.String()
    image_url = graphene.String()
    parent = graphene.Field(lambda: Category)
    childs = graphene.List(graphene.NonNull(lambda: Category))
    slug = graphene.String()
    json_ld = generic.GenericScalar()
    meta_title = graphene.String()
    meta_keyword = graphene.String()
    meta_description = graphene.String()
    meta_image = graphene.String()
    breadcrumb = generic.GenericScalar()

    def resolve_image(self, info):
        return get_image_url(self, field_name='image_1920')

    def resolve_image_filename(self, info):
        return get_image_filename(self)

    def resolve_image_url(self, info):
        return get_image_url_template(self, field_name='image_1920')

    def resolve_parent(self, info):
        return self.parent_id or None

    def resolve_childs(self, info):
        return self.child_id or None

    def resolve_slug(self, info):
        return self.website_slug

    def resolve_meta_title(self, info):
        return self.website_meta_title or None

    def resolve_meta_keyword(self, info):
        return self.website_meta_keywords or None

    def resolve_meta_description(self, info):
        return self.website_meta_description or None

    def resolve_meta_image(self, info):
        return get_image_url(self, field_name='website_meta_img')


class AttributeValue(OdooObjectType):
    id = graphene.Int(required=True)
    name = graphene.String()
    display_type = graphene.String()
    html_color = graphene.String()
    search = graphene.String()
    price_extra = graphene.Float(description='Not use in the return Attributes List of the Products Query')
    formatted_price_extra = graphene.String()
    attribute = graphene.Field(lambda: Attribute)

    def resolve_id(self, info):
        return self.id or None

    def resolve_search(self, info):
        attribute_id = self.attribute_id.id
        attribute_value_id = self.id
        return '{}-{}'.format(attribute_id, attribute_value_id) or None

    def resolve_price_extra(self, info):
        return getattr(self, 'price_extra', None)

    def resolve_attribute(self, info):
        return self.attribute_id or None

    def resolve_formatted_price_extra(self, info):
        # Only a product's own attribute values have an extra price.
        if self._name != 'product.template.attribute.value':
            return None
        return self.currency_id.format(self.price_extra)


class Attribute(OdooObjectType):
    id = graphene.Int(required=True)
    name = graphene.String()
    display_type = graphene.String()
    variant_create_mode = VariantCreateMode()
    filter_visibility = FilterVisibility()
    values = graphene.List(graphene.NonNull(lambda: AttributeValue))

    def resolve_variant_create_mode(self, info):
        return self.create_variant or None

    def resolve_filter_visibility(self, info):
        return self.visibility or None

    def resolve_values(self, info):
        return self.value_ids or None


class ProductImage(OdooObjectType):
    id = graphene.Int(required=True)
    name = graphene.String()
    image = graphene.String()
    image_filename = graphene.String()
    image_url = graphene.String()
    video = graphene.String()

    def resolve_id(self, info):
        return self.id or None

    def resolve_image(self, info):
        return get_image_url(self, field_name='image_1920')

    def resolve_image_filename(self, info):
        return get_image_filename(self)

    def resolve_image_url(self, info):
        return get_image_url_template(self, field_name='image_1920')

    def resolve_video(self, info):
        return self.video_url or None


class Ribbon(OdooObjectType):
    id = graphene.Int(required=True)
    html = graphene.String()
    text_color = graphene.String()
    html_class = graphene.String()
    bg_color = graphene.String()
    display_name = graphene.String()


class ProductTag(OdooObjectType):
    name = graphene.String()
    color = graphene.String()
    background_color = graphene.String()
    visible_on_ecommerce = graphene.Boolean()
    image = graphene.String()
    image_filename = graphene.String()
    image_url = graphene.String()

    def resolve_image(self, info):
        return get_image_url(self, field_name='image')

    def resolve_image_filename(self, info):
        return get_image_filename(self)

    def resolve_image_url(self, info):
        return get_image_url_template(self)


class Product(OdooObjectType):
    id = graphene.Int(required=True)
    type_id = graphene.String()
    visibility = graphene.Int()
    status = graphene.Int()
    name = graphene.String()
    display_name = graphene.String()
    sku = graphene.String()
    barcode = graphene.String()
    description = graphene.String()
    website_description = graphene.String()
    currency = graphene.Field(lambda: Currency)
    weight = graphene.Float()
    meta_title = graphene.String()
    meta_keyword = graphene.String()
    meta_description = graphene.String()
    meta_image = graphene.String()
    image = graphene.String()
    small_image = graphene.String()
    image_filename = graphene.String()
    image_url = graphene.String()
    thumbnail = graphene.String()
    categories = graphene.List(graphene.NonNull(lambda: Category))
    allow_out_of_stock = graphene.Boolean()
    show_available_qty = graphene.Boolean()
    out_of_stock_message = graphene.String()
    ribbon = graphene.Field(lambda: Ribbon)
    is_in_stock = graphene.Boolean()
    is_in_wishlist = graphene.Boolean()
    media_gallery = graphene.List(graphene.NonNull(lambda: ProductImage))
    qty = graphene.Float()
    slug = graphene.String()
    alternative_products = graphene.List(graphene.NonNull(lambda: Product))
    accessory_products = graphene.List(graphene.NonNull(lambda: Product))
    frequently_bought_together = graphene.List(graphene.NonNull(lambda: Product))
    # Specific to use in Product Variant
    combination_info_variant = generic.GenericScalar(description='Specific to Product Variant')
    variant_price = graphene.Float(description='Specific to Product Variant')
    variant_price_after_discount = graphene.Float(description='Specific to Product Variant')
    formatted_variant_price = graphene.String()
    formatted_variant_price_after_discount = graphene.String()
    variant_has_discounted_price = graphene.Boolean(description='Specific to Product Variant')
    is_variant_possible = graphene.Boolean(description='Specific to Product Variant')
    variant_attribute_values = graphene.List(graphene.NonNull(lambda: AttributeValue),
                                             description='Specific to Product Variant')
    product_template = graphene.Field((lambda: Product), description='Specific to Product Variant')
    # Specific to use in Product Template
    combination_info = generic.GenericScalar(description='Specific to Product Template')
    price = graphene.Float(description='Specific to Product Template')
    formatted_price = graphene.String()
    attribute_values = graphene.List(graphene.NonNull(lambda: AttributeValue),
                                     description='Specific to Product Template')
    product_variants = graphene.List(graphene.NonNull(lambda: Product), description='Specific to Product Template')
    first_variant = graphene.Field((lambda: Product), description='Specific to use in Product Template')
    json_ld = generic.GenericScalar()
    tags = graphene.List(graphene.NonNull(lambda: ProductTag))
    alokai_pages = graphene.List(graphene.NonNull(lambda: WebsitePage))
    breadcrumb = generic.GenericScalar()
    json_ld_breadcrumb = generic.GenericScalar()
    # Customer reviews (variants inherit their template's rating)
    rating_count = graphene.Int(description="Total number of customer reviews")
    rating_avg = graphene.Float(description="Average customer rating (0-5)")

    def resolve_type_id(self, info):
        if self.type == 'consu':
            return 'simple'
        else:
            return 'configurable'

    def resolve_visibility(self, info):
        return int(self.is_published)

    def resolve_status(self, info):
        # Serve the website-scoped, Redis-backed stock flag (same source as
        # is_in_stock) instead of a live free_qty aggregation per product.
        return 1 if self.has_stock else 0

    def resolve_sku(self, info):
        return self.default_code or None

    def resolve_description(self, info):
        return self.description_sale or None

    def resolve_currency(self, info):
        return self.currency_id or None

    def resolve_meta_title(self, info):
        return self.website_meta_title or None

    def resolve_meta_keyword(self, info):
        return self.website_meta_keywords or None

    def resolve_meta_description(self, info):
        return self.website_meta_description or None

    def resolve_meta_image(self, info):
        return get_image_url(self, field_name='website_meta_img')

    def resolve_image(self, info):
        first = first_variant_with_image(info, self)
        if first:
            return get_image_url(first, field_name='image_variant_1920')
        return get_image_url(self, field_name='image_1920')

    def resolve_small_image(self, info):
        return get_image_url(self, field_name='image_128')

    def resolve_image_filename(self, info):
        return get_image_filename(self)

    def resolve_image_url(self, info):
        first = first_variant_with_image(info, self)
        if first:
            return get_image_url_template(first, field_name='image_variant_1920')
        return get_image_url_template(self, field_name='image_1920')

    def resolve_thumbnail(self, info):
        first = first_variant_with_image(info, self)
        if first:
            return get_image_url(first, field_name='image_variant_1920')
        return get_image_url(self, field_name='image_512')

    def resolve_categories(self, info):
        website = current_website(info)
        if website:
            return self.public_categ_ids.filtered(
                lambda c: not c.website_id or c.website_id and c.website_id.id == website.id) or None
        return self.public_categ_ids or None

    def resolve_allow_out_of_stock(self, info):
        return self.allow_out_of_stock_order or None

    def resolve_show_available_qty(self, info):
        return self.show_availability or None

    def resolve_ribbon(self, info):
        return self.website_ribbon_id or None

    def resolve_is_in_stock(self, info):
        return self.has_stock

    # TODO: check request object does not contain website
    def resolve_is_in_wishlist(self, info):
        return is_in_wishlist(info, self)

    def resolve_media_gallery(self, info):
        if self._name == 'product.template':
            return self.product_template_image_ids or None
        else:
            return self.product_template_image_ids + self.product_variant_image_ids or None

    def resolve_qty(self, info):
        # Website-scoped Redis stock quantity, read once per request, instead of
        # a live free_qty aggregation per product.
        return redis_stock_qty(info, self)

    def resolve_slug(self, info):
        return self.website_slug

    def resolve_alternative_products(self, info):
        return self.alternative_product_ids.filtered(lambda p: p.is_published) or None

    def resolve_accessory_products(self, info):
        return self.accessory_product_ids.filtered(lambda p: p.is_published) or None

    def resolve_frequently_bought_together(self, info):
        if self.frequently_bought_together_ids:
            fbt = self.frequently_bought_together_ids.sorted(key=lambda r: r.qty, reverse=True)
            return fbt.mapped('related_product_id').filtered(lambda p: p.is_published)[:12]
        return None

    # Specific to use in Product Variant
    def resolve_combination_info_variant(self, info):
        # Copy the cached dict: this resolver rewrites keys for serialisation.
        pricing_info = dict(get_pricing_info(info, self))
        if pricing_info.get('currency', False) and pricing_info['currency'].id:
            pricing_info['formatted_price'] = pricing_info['currency'].format(pricing_info['price'])
            pricing_info['formatted_list_price'] = pricing_info['currency'].format(pricing_info['list_price'])
            pricing_info['formatted_discount'] = pricing_info['currency'].format(pricing_info.get('discount', 0))
            pricing_info['currency'] = {
                'id': pricing_info['currency'].id,
                'name': pricing_info['currency'].name,
                'symbol': pricing_info['currency'].symbol
            }
        else:
            pricing_info['currency'] = None
        if pricing_info.get('date', False):
            pricing_info['date'] = '%s' % pricing_info['date']
        # Dates can't be sent as JSON, Odoo's own shop removes them too
        pricing_info.pop('discount_start_date', None)
        pricing_info.pop('discount_end_date', None)
        pricing_info['product_taxes'] = _taxes_info(pricing_info.get('product_taxes'))
        pricing_info['taxes'] = _taxes_info(pricing_info.get('taxes'))
        if pricing_info.get('combination', False) and pricing_info['combination'].ids:
            pricing_info['combination'] = [{
                'id': attribute_value.id,
                'name': attribute_value.name,
                'display_type': attribute_value.display_type,
                'html_color': attribute_value.html_color,
                'search': '{}-{}'.format(attribute_value.attribute_id.id, attribute_value.id) or None,
                'price_extra': attribute_value.price_extra,
                'formatted_price_extra': attribute_value.currency_id.format(attribute_value.price_extra),
                'attribute': [{
                    'id': attribute_value.attribute_id.id,
                    'name': attribute_value.attribute_id.name,
                    'display_type': attribute_value.attribute_id.display_type,
                    'variant_create_mode': attribute_value.attribute_id.create_variant or None,
                    'filter_visibility': attribute_value.attribute_id.visibility or None
                }]

            } for attribute_value in pricing_info['combination']]
        else:
            pricing_info['combination'] = None
        return pricing_info or None

    def resolve_variant_price(self, info):
        pricing_info = get_pricing_info(info, self)
        return pricing_info['list_price'] or None

    def resolve_variant_price_after_discount(self, info):
        pricing_info = get_pricing_info(info, self)
        return pricing_info['price'] or None

    def resolve_variant_has_discounted_price(self, info):
        pricing_info = get_pricing_info(info, self)
        return pricing_info['has_discounted_price']

    def resolve_is_variant_possible(self, info):
        if self._name == 'product.template':
            return self.product_variant_id._is_variant_possible()
        return self._is_variant_possible()

    def resolve_variant_attribute_values(self, info):
        if self._name == 'product.template':
            return self.product_variant_id.product_template_attribute_value_ids or None
        return self.product_template_attribute_value_ids or None

    def resolve_product_template(self, info):
        if self._name == 'product.template':
            return None
        return self.product_tmpl_id or None

    # Specific to use in Product Template
    def resolve_combination_info(self, info):
        pricing_info = get_template_pricing_info(info, self)
        if not pricing_info:
            return None
        # Copy the cached dict: this resolver rewrites keys for serialisation.
        pricing_info = dict(pricing_info)
        if pricing_info.get('currency', False) and pricing_info['currency'].id:
            pricing_info['formatted_price'] = pricing_info['currency'].format(pricing_info['price'])
            pricing_info['formatted_list_price'] = pricing_info['currency'].format(pricing_info['list_price'])
            pricing_info['formatted_discount'] = pricing_info['currency'].format(pricing_info.get('discount', 0))
            pricing_info['currency'] = {
                'id': pricing_info['currency'].id,
                'name': pricing_info['currency'].name,
                'symbol': pricing_info['currency'].symbol
            }
        else:
            pricing_info['currency'] = None
        if pricing_info.get('date', False):
            pricing_info['date'] = '%s' % pricing_info['date']
        # Dates can't be sent as JSON, Odoo's own shop removes them too
        pricing_info.pop('discount_start_date', None)
        pricing_info.pop('discount_end_date', None)
        pricing_info['product_taxes'] = _taxes_info(pricing_info.get('product_taxes'))
        pricing_info['taxes'] = _taxes_info(pricing_info.get('taxes'))
        if pricing_info.get('combination', False) and pricing_info['combination'].ids:
            pricing_info['combination'] = [{
                'id': attribute_value.id,
                'name': attribute_value.name,
                'display_type': attribute_value.display_type,
                'html_color': attribute_value.html_color,
                'search': '{}-{}'.format(attribute_value.attribute_id.id, attribute_value.id) or None,
                'price_extra': attribute_value.price_extra,
                'formatted_price_extra': attribute_value.currency_id.format(attribute_value.price_extra),
                'attribute': [{
                    'id': attribute_value.attribute_id.id,
                    'name': attribute_value.attribute_id.name,
                    'display_type': attribute_value.attribute_id.display_type,
                    'variant_create_mode': attribute_value.attribute_id.create_variant or None,
                    'filter_visibility': attribute_value.attribute_id.visibility or None
                }]

            } for attribute_value in pricing_info['combination']]
        else:
            pricing_info['combination'] = None
        return pricing_info or None

    def resolve_price(self, info):
        pricing_info = get_pricing_info(info, self.sudo())
        return (pricing_info or {}).get('list_price') or None

    def resolve_attribute_values(self, info):
        return self.attribute_line_ids.product_template_value_ids or None

    def resolve_product_variants(self, info):
        return self.product_variant_ids or None

    def resolve_first_variant(self, info):
        return self.product_variant_id or None

    def resolve_tags(self, info):
        return self.product_tag_ids.filtered(lambda t: t.visible_on_ecommerce) or None

    def resolve_alokai_pages(self, info):
        return self.alokai_page_ids or None

    def resolve_json_ld_breadcrumb(self, info):
        return self and self.get_json_ld_breadcrumb() or None

    def resolve_rating_count(self, info):
        """Return the number of customer reviews. Variants share their template's ratings."""
        return rating_stats(info, self)[0]

    def resolve_rating_avg(self, info):
        """Return the average customer rating (0-5). Variants share their template's ratings."""
        return rating_stats(info, self)[1]

    def resolve_formatted_variant_price(self, info):
        pricing_info = get_pricing_info(info, self)
        return pricing_info['currency'].format(pricing_info['list_price'])

    def resolve_formatted_variant_price_after_discount(self, info):
        pricing_info = get_pricing_info(info, self)
        return pricing_info['currency'].format(pricing_info['price'])

    def resolve_formatted_price(self, info):
        pricing_info = get_pricing_info(info, self.sudo())
        return pricing_info['currency'].format(pricing_info['list_price'])


class Payment(OdooObjectType):
    id = graphene.Int()
    name = graphene.String()
    amount = graphene.Float()
    formatted_amount = graphene.String()
    payment_reference = graphene.String()

    def resolve_formatted_amount(self, info):
        return self.currency_id.format(self.amount)


class PaymentTransaction(OdooObjectType):
    id = graphene.Int()
    reference = graphene.String()
    payment = graphene.Field(lambda: Payment)
    amount = graphene.Float()
    formatted_amount = graphene.String()
    currency = graphene.Field(lambda: Currency)
    provider = graphene.String()
    provider_reference = graphene.String()
    company = graphene.Field(lambda: Partner)
    customer = graphene.Field(lambda: Partner)
    state = PaymentTransactionState()

    def resolve_payment(self, info):
        return self.payment_id or None

    def resolve_currency(self, info):
        return self.currency_id or None

    def resolve_provider(self, info):
        return self.provider_id.name or None

    def resolve_company(self, info):
        # Field is typed as Partner: return the company's partner record.
        return self.company_id.partner_id or None

    def resolve_customer(self, info):
        return self.partner_id or None

    def resolve_formatted_amount(self, info):
        return self.currency_id.format(self.amount)


class OrderLine(OdooObjectType):
    id = graphene.Int(required=True)
    name = graphene.String()
    product = graphene.Field(lambda: Product)
    quantity = graphene.Float()
    price_unit = graphene.Float()
    price_subtotal = graphene.Float()
    price_total = graphene.Float()
    price_tax = graphene.Float()
    formatted_price_unit = graphene.String()
    formatted_price_subtotal = graphene.String()
    formatted_price_total = graphene.String()
    formatted_price_tax = graphene.String()
    formatted_cart_price = graphene.String(
        description="The line's price as Odoo's cart shows it: with or without taxes, per the website's setting")
    formatted_price_before_discount = graphene.String(
        description="The line's price before its discount (Odoo's cart strikethrough price), when it has one")
    formatted_discount_amount = graphene.String(
        description='What the discount takes off the line, when it has one')
    shop_warning = graphene.String()
    gift_card = graphene.Field(lambda: GiftCard)
    coupon = graphene.Field(lambda: Coupon)

    def resolve_product(self, info):
        return self.product_id or None

    def resolve_quantity(self, info):
        return self.product_uom_qty or None

    def resolve_gift_card(self, info):
        gift_card = None
        if self.coupon_id and self.coupon_id.program_type and self.coupon_id.program_type == 'gift_card':
            gift_card = self.coupon_id
        return gift_card

    def resolve_coupon(self, info):
        coupon = None
        if self.coupon_id and self.coupon_id.program_type and self.coupon_id.program_type == 'coupons':
            coupon = self.coupon_id
        return coupon

    def resolve_formatted_price_unit(self, info):
        return self.currency_id.format(self.price_unit)

    def resolve_formatted_price_subtotal(self, info):
        return self.currency_id.format(self.price_subtotal)

    def resolve_formatted_price_total(self, info):
        return self.currency_id.format(self.price_total)

    def resolve_formatted_price_tax(self, info):
        return self.currency_id.format(self.price_tax)

    def resolve_formatted_cart_price(self, info):
        return self.currency_id.format(self._get_cart_display_price())

    def resolve_formatted_price_before_discount(self, info):
        if not self._should_show_strikethrough_price():
            return None
        return self.currency_id.format(self._get_displayed_unit_price() * self.product_uom_qty)

    def resolve_formatted_discount_amount(self, info):
        if not self._should_show_strikethrough_price():
            return None
        before = self.currency_id.round(self._get_displayed_unit_price() * self.product_uom_qty)
        return self.currency_id.format(before - self.currency_id.round(self._get_cart_display_price()))


class Coupon(OdooObjectType):
    id = graphene.Int(required=True)
    code = graphene.String()


class GiftCard(OdooObjectType):
    id = graphene.Int(required=True)
    code = graphene.String()


class ShippingMethod(OdooObjectType):
    id = graphene.Int(required=True)
    name = graphene.String()
    price = graphene.Float()
    formatted_price = graphene.String()
    product = graphene.Field(lambda: Product)

    def resolve_price(self, info):
        website = current_website(info)
        order = website._get_and_cache_current_cart() or website._create_cart()
        return self.rate_shipment(order)['price'] if self.free_over else self.fixed_price

    def resolve_product(self, info):
        return self.product_id or None

    def resolve_formatted_price(self, info):
        # A rated price is in the cart's (pricelist) currency.
        cart = current_website(info)._get_and_cache_current_cart()
        currency = self.free_over and cart.currency_id or self.currency_id
        return currency.format(ShippingMethod.resolve_price(self, info))


class Order(OdooObjectType):
    id = graphene.Int(required=True)
    name = graphene.String()
    partner = graphene.Field(lambda: Partner)
    partner_shipping = graphene.Field(lambda: Partner)
    partner_invoice = graphene.Field(lambda: Partner)
    date_order = graphene.String()
    tax_totals = generic.GenericScalar()
    amount_untaxed = graphene.Float()
    amount_tax = graphene.Float()
    amount_total = graphene.Float()
    amount_delivery = graphene.Float()
    amount_subtotal = graphene.Float()
    amount_discounts = graphene.Float()
    amount_gift_cards = graphene.Float()
    formatted_amount_untaxed = graphene.String()
    formatted_amount_tax = graphene.String()
    formatted_amount_total = graphene.String()
    formatted_amount_delivery = graphene.String()
    formatted_amount_subtotal = graphene.String()
    formatted_amount_discounts = graphene.String()
    formatted_amount_gift_cards = graphene.String()
    currency_rate = graphene.String()
    shipping_method = graphene.Field(lambda: ShippingMethod)
    currency = graphene.Field(lambda: Currency)
    order_lines = graphene.List(graphene.NonNull(lambda: OrderLine))
    website_order_line = graphene.List(graphene.NonNull(lambda: OrderLine))
    stage = OrderStage()
    order_url = graphene.String()
    transactions = graphene.List(graphene.NonNull(lambda: PaymentTransaction))
    last_transaction = graphene.Field(lambda: PaymentTransaction)
    client_order_ref = graphene.String()
    invoice_status = InvoiceStatus()
    invoice_count = graphene.Int()
    coupons = graphene.List(graphene.NonNull(lambda: Coupon))
    gift_cards = graphene.List(graphene.NonNull(lambda: GiftCard))
    confirmation_email = graphene.String(
        description="Whether the customer's emails about this order went out: "
                    "'sent', 'failed', or 'pending' (queued, or none sent yet)")
    cart_quantity = graphene.Int()
    report_order_line = graphene.List(graphene.NonNull(lambda: OrderLine))

    def resolve_partner(self, info):
        return self.partner_id or None

    def resolve_partner_shipping(self, info):
        return self.partner_shipping_id or None

    def resolve_partner_invoice(self, info):
        return self.partner_invoice_id or None

    def resolve_date_order(self, info):
        return self.date_order or None

    def resolve_tax_totals(self, info):
        return format_tax_totals(self.tax_totals, self.currency_id)

    def resolve_shipping_method(self, info):
        return self.carrier_id or None

    def resolve_currency(self, info):
        return self.currency_id or None

    def resolve_order_lines(self, info):
        return self.order_line or None

    def resolve_website_order_line(self, info):
        return self.website_order_line.filtered(lambda l: l.id and l.product_id) or None

    def resolve_stage(self, info):
        return self.state or None

    def resolve_order_url(self, info):
        return self.get_portal_url() or None

    def resolve_transactions(self, info):
        return self.transaction_ids or None

    def resolve_last_transaction(self, info):
        if self.transaction_ids:
            return self.transaction_ids.sorted(key=lambda r: r.create_date, reverse=True)[0]
        return None

    def resolve_amount_subtotal(self, info):
        subtotal_lines = self.order_line.filtered(lambda l: not l.is_reward_line)
        return sum(subtotal_lines.mapped('price_total')) - self.amount_delivery

    def resolve_amount_discounts(self, info):
        return sum(self.order_line.filtered(
            lambda l: l.coupon_id and l.coupon_id.program_type and
                      l.coupon_id.program_type != 'gift_card').mapped('price_total'))

    def resolve_amount_gift_cards(self, info):
        return sum(self.order_line.filtered(
            lambda l: l.coupon_id and l.coupon_id.program_type and
                      l.coupon_id.program_type == 'gift_card').mapped('price_total'))

    def resolve_coupons(self, info):
        return self.applied_coupon_ids.filtered(lambda c: c.program_type == 'coupons') or None

    def resolve_gift_cards(self, info):
        return self.applied_coupon_ids.filtered(lambda c: c.program_type == 'gift_card') or None

    def resolve_confirmation_email(self, info):
        order = self.sudo()
        # sale.async_emails queues it for a cron instead of sending it now.
        if order.pending_email_template_id:
            return 'pending'
        notifications = order.env['mail.notification'].search([
            ('mail_message_id.model', '=', 'sale.order'),
            ('mail_message_id.res_id', '=', order.id),
            ('res_partner_id', '=', order.partner_id.id),
            ('notification_type', '=', 'email'),
        ])
        statuses = set(notifications.mapped('notification_status'))
        if 'sent' in statuses:
            return 'sent'
        if statuses & {'exception', 'bounce'}:
            return 'failed'
        return 'pending'

    def resolve_cart_quantity(self, info):
        return self.cart_quantity or None

    def resolve_report_order_line(self, info):
        report_order_line = self._get_order_lines_to_report()
        return report_order_line.filtered(lambda rec:not rec.is_delivery) or None

    def resolve_formatted_amount_untaxed(self, info):
        return self.currency_id.format(self.amount_untaxed)

    def resolve_formatted_amount_tax(self, info):
        return self.currency_id.format(self.amount_tax)

    def resolve_formatted_amount_total(self, info):
        return self.currency_id.format(self.amount_total)

    def resolve_formatted_amount_delivery(self, info):
        return self.currency_id.format(self.amount_delivery)

    def resolve_formatted_amount_subtotal(self, info):
        return self.currency_id.format(Order.resolve_amount_subtotal(self, info))

    def resolve_formatted_amount_discounts(self, info):
        return self.currency_id.format(Order.resolve_amount_discounts(self, info))

    def resolve_formatted_amount_gift_cards(self, info):
        return self.currency_id.format(Order.resolve_amount_gift_cards(self, info))


class InvoiceLine(OdooObjectType):
    id = graphene.Int(required=True)
    name = graphene.String()
    product = graphene.Field(lambda: Product)
    quantity = graphene.Float()
    price_unit = graphene.Float()
    price_subtotal = graphene.Float()
    price_total = graphene.Float()
    formatted_price_unit = graphene.String()
    formatted_price_subtotal = graphene.String()
    formatted_price_total = graphene.String()

    def resolve_product(self, info):
        return self.product_id or None

    def resolve_formatted_price_unit(self, info):
        return self.currency_id.format(self.price_unit)

    def resolve_formatted_price_subtotal(self, info):
        return self.currency_id.format(self.price_subtotal)

    def resolve_formatted_price_total(self, info):
        return self.currency_id.format(self.price_total)


class Invoice(OdooObjectType):
    id = graphene.Int(required=True)
    name = graphene.String()
    partner = graphene.Field(lambda: Partner)
    partner_shipping = graphene.Field(lambda: Partner)
    invoice_date = graphene.String()
    invoice_date_due = graphene.String()
    tax_totals = generic.GenericScalar()
    amount_untaxed = graphene.Float()
    amount_tax = graphene.Float()
    amount_total = graphene.Float()
    amount_residual = graphene.Float()
    formatted_amount_untaxed = graphene.String()
    formatted_amount_tax = graphene.String()
    formatted_amount_total = graphene.String()
    formatted_amount_residual = graphene.String()
    currency = graphene.Field(lambda: Currency)
    invoice_lines = graphene.List(graphene.NonNull(lambda: InvoiceLine))
    state = InvoiceState()
    invoice_url = graphene.String()
    transactions = graphene.List(graphene.NonNull(lambda: PaymentTransaction))

    def resolve_partner(self, info):
        return self.partner_id or None

    def resolve_partner_shipping(self, info):
        return self.partner_shipping_id or None

    def resolve_invoice_date(self, info):
        return self.invoice_date or None

    def resolve_invoice_date_due(self, info):
        return self.invoice_date_due or None

    def resolve_tax_totals(self, info):
        return format_tax_totals(self.tax_totals, self.currency_id)

    def resolve_currency(self, info):
        return self.currency_id or None

    def resolve_invoice_lines(self, info):
        return self.invoice_line_ids or None

    def resolve_state(self, info):
        return self.state or None

    def resolve_invoice_url(self, info):
        return self.get_portal_url() or None

    def resolve_transactions(self, info):
        return self.transaction_ids or None

    def resolve_formatted_amount_untaxed(self, info):
        return self.currency_id.format(self.amount_untaxed)

    def resolve_formatted_amount_tax(self, info):
        return self.currency_id.format(self.amount_tax)

    def resolve_formatted_amount_total(self, info):
        return self.currency_id.format(self.amount_total)

    def resolve_formatted_amount_residual(self, info):
        return self.currency_id.format(self.amount_residual)


class PaymentMethod(OdooObjectType):
    id = graphene.Int(required=True)
    name = graphene.String()
    sequence = graphene.Int()
    code = graphene.String()
    active = graphene.Boolean()
    providers = graphene.List(graphene.NonNull(lambda: PaymentProvider))
    brands = graphene.List(graphene.NonNull(lambda: PaymentMethod))
    image = graphene.String()
    image_payment_form = graphene.String()
    image_filename = graphene.String()
    image_url = graphene.String()

    def resolve_providers(self, info):
        return self.provider_ids or None

    def resolve_brands(self, info):
        return self.brand_ids or None

    def resolve_image(self, info):
        return get_image_url(self)

    def resolve_image_payment_form(self, info):
        return get_image_url(self, field_name='image_payment_form')

    def resolve_image_filename(self, info):
        return get_image_filename(self)

    def resolve_image_url(self, info):
        return get_image_url_template(self)


class PaymentProvider(OdooObjectType):
    id = graphene.Int(required=True)
    name = graphene.String()
    code = graphene.String()
    payment_methods = graphene.List(graphene.NonNull(lambda: PaymentMethod))

    def resolve_payment_methods(self, info):
        return self.payment_method_ids or None


class MailingList(OdooObjectType):
    id = graphene.Int(required=True)
    name = graphene.String()


class MailingContactSubscription(OdooObjectType):
    id = graphene.Int(required=True)
    mailing_list = graphene.Field(lambda: MailingList)
    opt_out = graphene.Boolean()

    def resolve_mailing_list(self, info):
        return self.list_id or None


class MailingContact(OdooObjectType):
    id = graphene.Int()
    name = graphene.String()
    email = graphene.String()
    company_name = graphene.String()
    subscription_list = graphene.List(graphene.NonNull(lambda: MailingContactSubscription))

    def resolve_country(self, info):
        return self.country_id or None

    def resolve_industry(self, info):
        return self.industry_id or None

    def resolve_subscription_list(self, info):
        return self.subscription_ids or None


class Website(OdooObjectType):
    id = graphene.Int()
    name = graphene.String()
    company = graphene.Field(lambda: Company)
    public_user = graphene.Field(lambda: User)

    def resolve_company(self, info):
        return self.company_id or None

    def resolve_public_user(self, info):
        return self.user_id or None


class WebsiteMenu(OdooObjectType):
    id = graphene.Int(required=True)
    name = graphene.String()
    url = graphene.String()
    is_footer = graphene.Boolean()
    is_mega_menu = graphene.Boolean()
    sequence = graphene.Int()
    parent = graphene.Field(lambda: WebsiteMenu)
    childs = graphene.List(graphene.NonNull(lambda: WebsiteMenu))
    images = graphene.List(graphene.NonNull(lambda: WebsiteMenuImage))

    def resolve_url(self, info):
        # Odoo 19 requires a URL and stores '#' for an entry without a link,
        # where 17 stored none: the storefront still gets null for it.
        return None if self.url in (False, '', '#') else self.url

    def resolve_parent(self, info):
        return self.parent_id or None

    def resolve_childs(self, info):
        return self.child_id or None

    def resolve_images(self, info):
        return self.menu_image_ids or None


class WebsiteMenuImage(OdooObjectType):
    id = graphene.Int(required=True)
    image = graphene.String()
    image_filename = graphene.String()
    image_url = graphene.String()
    tag = graphene.String()
    title = graphene.String()
    subtitle = graphene.String()
    sequence = graphene.Int()
    text_color = graphene.String()
    button_text = graphene.String()
    button_url = graphene.String()

    def resolve_image(self, info):
        return get_image_url(self)

    def resolve_image_filename(self, info):
        return get_image_filename(self, name='title')

    def resolve_image_url(self, info):
        return get_image_url_template(self)

# ----------------------------- #
#         Website Page          #
# ----------------------------- #

class WebsitePage(OdooObjectType):
    id = graphene.Int()
    page_type = PageTypeEnum()
    name = graphene.String()
    website_url = graphene.String()
    is_published = graphene.Boolean()
    publishing_date = graphene.String()
    website = graphene.Field(lambda: Website)
    content = graphene.String()
    # Published CMS content. Empty for pages that predate the CMS, which still
    # carry their copy in `content` above.
    blocks = generic.GenericScalar()

    def resolve_blocks(self, info):
        if not self.live_revision_id:
            return []
        return self.live_revision_id.blocks or []

    def resolve_page_type(self, info):
        return self.page_type or None

    def resolve_website_url(self, info):
        return self.url or None

    def resolve_publishing_date(self, info):
        return self.date_publish or None

    def resolve_website(self, info):
        return self.website_id or None


class BlogTag(OdooObjectType):
    id = graphene.Int()
    name = graphene.String()
    slug = graphene.String()

    def resolve_slug(self, info):
        return self.website_slug


class BlogPost(OdooObjectType):
    id = graphene.Int()
    image = graphene.String()
    image_filename = graphene.String()
    image_url = graphene.String()
    name = graphene.String()
    published_date = graphene.String()
    author = graphene.Field(lambda: Partner)
    content = graphene.String()
    teaser = graphene.String()
    tags = graphene.List(graphene.NonNull(lambda: BlogTag))
    slug = graphene.String()
    json_ld = generic.GenericScalar()

    def resolve_image(self, info):
        return get_image_url(self)

    def resolve_image_filename(self, info):
        return get_image_filename(self)

    def resolve_image_url(self, info):
        return get_image_url_template(self)

    def resolve_teaser(self, info):
        if self.teaser_manual:
            return self.teaser_manual
        return self.teaser

    def resolve_slug(self, info):
        return self.website_slug

    def resolve_tags(self, info):
        return self.tag_ids or None

    def resolve_author(self, info):
        return self.author_id


type_registry.extend([
    Lead,
    State,
    Country,
    Company,
    Pricelist,
    Partner,
    WishlistItem,
    User,
    Currency,
    Category,
    AttributeValue,
    Attribute,
    ProductImage,
    Ribbon,
    ProductTag,
    Product,
    Payment,
    PaymentTransaction,
    OrderLine,
    Coupon,
    GiftCard,
    ShippingMethod,
    Order,
    InvoiceLine,
    Invoice,
    PaymentMethod,
    PaymentProvider,
    MailingList,
    MailingContactSubscription,
    MailingContact,
    Website,
    WebsiteMenu,
    WebsiteMenuImage,
    WebsitePage,
    BlogTag,
    BlogPost
])
