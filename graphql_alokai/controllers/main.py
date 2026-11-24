# -*- coding: utf-8 -*-
# Copyright 2024 ERPGAP/PROMPTEQUATION LDA
# License LGPL-3.0 or later (http://www.gnu.org/licenses/lgpl).

import os
import json
import logging
import hashlib
from graphql import parse, print_ast, validate
from graphql.error import GraphQLSyntaxError
from graphql.validation import NoSchemaIntrospectionCustomRule

from odoo import http
from odoo.addons.web.controllers.binary import Binary
from odoo.addons.graphql_base import GraphQLControllerMixin
from odoo.http import request, Response
from odoo.tools.func import lazy
from odoo.tools.image import image_guess_size_from_field_name, image_process
from urllib.parse import urlparse
from werkzeug.exceptions import Forbidden


_logger = logging.getLogger(__name__)


from ..graphql.registry import build_alokai_schema


# Models with their own branded placeholder, used instead of Odoo's generic
# web.image_placeholder when the requested record doesn't exist (e.g. stale
# IDs from search engines, deleted products, ...).
PRODUCT_PLACEHOLDER_MODELS = ('product.template', 'product.product')

# Catalogue images whose URL carries the record's last change (the
# `<hex write_date>_<name>` filename the storefront gets, see
# schemas.objects.get_image_filename): a changed image has a new URL, so the
# current one is kept 30 days, the CDN's rule for images. Public catalogue
# only: never a customer's or anyone's private image.
VERSIONED_IMAGE_MODELS = (
    'product.template', 'product.product', 'product.public.category', 'product.image', 'product.tag',
)
VERSIONED_IMAGE_MAX_AGE = 60 * 60 * 24 * 30


def _is_current_version(model, id, filename):
    """Whether `filename` names the record's current version: its leading
    hex timestamp is the record's write_date. An old URL (the record changed
    since) is not, and keeps Odoo's own caching."""
    if model not in VERSIONED_IMAGE_MODELS or not id or not filename:
        return False
    version = filename.split('_', 1)[0]
    record = request.env[model].sudo().browse(int(id)).exists()
    if not record or not record.write_date:
        return False
    return version == hex(int(record.write_date.timestamp()))[2:]


class AlokaiBinary(Binary):
    @http.route(['/web/image',
                 '/web/image/<string:xmlid>',
                 '/web/image/<string:xmlid>/<string:filename>',
                 '/web/image/<string:xmlid>/<int:width>x<int:height>',
                 '/web/image/<string:xmlid>/<int:width>x<int:height>/<string:filename>',
                 '/web/image/<string:model>/<int:id>/<string:field>',
                 '/web/image/<string:model>/<int:id>/<string:field>/<string:filename>',
                 '/web/image/<string:model>/<int:id>/<string:field>/<int:width>x<int:height>',
                 '/web/image/<string:model>/<int:id>/<string:field>/<int:width>x<int:height>/<string:filename>',
                 '/web/image/<int:id>',
                 '/web/image/<int:id>/<string:filename>',
                 '/web/image/<int:id>/<int:width>x<int:height>',
                 '/web/image/<int:id>/<int:width>x<int:height>/<string:filename>',
                 '/web/image/<int:id>-<string:unique>',
                 '/web/image/<int:id>-<string:unique>/<string:filename>',
                 '/web/image/<int:id>-<string:unique>/<int:width>x<int:height>',
                 '/web/image/<int:id>-<string:unique>/<int:width>x<int:height>/<string:filename>'], type='http',
                auth="public")
    def content_image(self, xmlid=None, model='ir.attachment', id=None, field='raw',
                    filename_field='name', filename=None, mimetype=None, unique=False,
                    download=False, width=0, height=0, crop=False, access_token=None,
                    nocache=False):
        """ Validate width and height """
        try:
            ICP = request.env['ir.config_parameter'].sudo()
            alokai_image_resize_limit = int(ICP.get_param('alokai_image_resize_limit', 1920))
        except Exception:
            raise request.not_found()

        if width > alokai_image_resize_limit or height > alokai_image_resize_limit:
            raise request.not_found()

        # Core falls back to the generic web.image_placeholder for ANY missing
        # record, regardless of model. Short-circuit just that case so a
        # deleted/unknown product shows our branded placeholder instead;
        # everything else (existing records, other models, downloads) is left
        # to the original behavior.
        if model in PRODUCT_PLACEHOLDER_MODELS and id and not download \
                and not request.env[model].sudo().browse(int(id)).exists():
            if (int(width), int(height)) == (0, 0):
                width, height = image_guess_size_from_field_name(field)
            placeholder_path = request.env[model]._get_product_placeholder_filename()
            stream = request.env['ir.binary']._get_placeholder_stream(placeholder_path)
            if width or height or crop:
                raw = stream.read()
                stream.type = 'data'
                stream.path = None
                stream.data = image_process(raw, size=(int(width), int(height)), crop=crop)
                stream.size = len(stream.data)
            stream.public = False
            return stream.get_response(as_attachment=False)

        response = super(AlokaiBinary, self).content_image(
            xmlid=xmlid, model=model, id=id, field=field, filename_field=filename_field, filename=filename,
            mimetype=mimetype, unique=unique, download=download, width=width, height=height, crop=crop,
            access_token=access_token, nocache=nocache)
        if not nocache and response.status_code == 200 and _is_current_version(model, id, filename):
            response.headers['Cache-Control'] = f'public, max-age={VERSIONED_IMAGE_MAX_AGE}'
        return response


class GraphQLController(http.Controller, GraphQLControllerMixin):

    _graphql_schema = False

    def __init__(self):
        super(GraphQLController, self).__init__()
        self._graphql_schema = build_alokai_schema().graphql_schema

    def _process_request(self, schema, data):
        # Set the alokai_debug_mode value that exist in the settings
        env = http.request.env

        ICP = env['ir.config_parameter'].sudo()
        if ICP.get_param('alokai_debug_mode', False):
            request = http.request.httprequest

            # Headers
            headers = request.headers.environ and dict(request.headers.environ) or {}
            headers = json.dumps(headers, indent=2)

            # Query / Mutation
            try:
                query = parse(data.get('query') or '')
                query = print_ast(query)
            except Exception:
                query = data.get('query') or ''

            variables = data.get('variables') or '{}'
            if isinstance(variables, str):
                variables = json.loads(variables)
            variables = json.dumps(variables, indent=2)

            query_hash = hashlib.sha256((query + variables).encode('utf-8')).hexdigest()

            try:
                def log_section(title, content):
                    separator = '-' * 100
                    _logger.info(separator)
                    _logger.info(f'{title:^100}')  # Centered title in chars width
                    _logger.info(separator)
                    if content:
                        _logger.info(content)

                log_section(f'GRAPHQL DEBUG: {query_hash}', '')
                log_section('HEADERS', headers)
                log_section('QUERY / MUTATION', query)
                log_section('VARIABLES', f"{variables}")
            except:
                pass
        return super(GraphQLController, self)._process_request(schema, data)

    def _set_website_context(self):
        """Set website context from the storefront request host."""
        host = request.httprequest.headers.environ.get('HTTP_REQUEST_HOST')
        website = request.env['website']._alokai_resolve_by_host(host)

        request.update_context(
            website_id=website.id,
            lang=website.default_lang_id.code,
        )
        request.website = website

        request_uid = request.env.uid
        website_uid = website.sudo().user_id.id

        if request_uid != website_uid \
                and request.env['res.users'].sudo().browse(request_uid).has_group('base.group_public'):
            request.update_env(user=website_uid)

        # env.company otherwise falls back to the user's default company, and
        # prices (taxes), stock and currency rates depend on it. Pin it to the
        # website's company, as website's ir_http does for its own routes, and
        # before the cart/fiscal position/pricelist below are resolved.
        if website.company_id.id in request.env.user._get_company_ids():
            request.update_context(allowed_company_ids=website.company_id.ids)

        # Initialize cart, fiscal position and pricelist for Odoo v19
        # compatibility (mirrors website_sale's ir_http request setup, which
        # the GraphQL routes bypass).
        if not hasattr(request, 'cart'):
            request.cart = lazy(website._get_and_cache_current_cart)
        if not hasattr(request, 'fiscal_position'):
            request.fiscal_position = lazy(website._get_and_cache_current_fiscal_position)
        if not hasattr(request, 'pricelist'):
            request.pricelist = lazy(website._get_and_cache_current_pricelist)

    # The GraphiQL route, providing an IDE for developers
    @http.route(["/graphiql/alokai", "/graphiql/vsf"], auth="public")
    def graphiql(self, **kwargs):
        self._set_website_context()

        # If debug mode is active, we can access with public user which is useful for testing
        ICP = http.request.env['ir.config_parameter'].sudo()
        alokai_debug_mode = ICP.get_param('alokai_debug_mode', False)
        if not alokai_debug_mode:
            # Check if the current user belongs to the internal user group
            if not request.env.user.has_group('base.group_user'):
                raise Forbidden()

        return self._handle_graphiql_request(self._graphql_schema)

    # The graphql route, for applications.
    # Note csrf=False: you may want to apply extra security
    # (such as origin restrictions) to this route.
    @http.route(["/graphql/alokai", "/graphql/vsf"], auth="public", csrf=False)
    def graphql(self, **kwargs):
        self._set_website_context()
        return self._refuse_introspection() or self._handle_graphql_request(self._graphql_schema)

    def _refuse_introspection(self):
        """Refuse __schema / __type queries outside debug mode: the full map of the API
        only helps attackers find calls to abuse, and the storefront doesn't need it to
        run. Staff, and servers in debug mode (dev, the storefront's code generator),
        can still read it."""
        ICP = request.env['ir.config_parameter'].sudo()
        if ICP.get_param('alokai_debug_mode', False) or request.env.user._is_internal():
            return None
        data = self._parse_body()
        queries = [item.get('query') for item in (data if isinstance(data, list) else [data])
                   if isinstance(item, dict)] + [request.httprequest.args.get('query')]
        for query in filter(None, queries):
            try:
                document = parse(query)
            except GraphQLSyntaxError:
                continue  # reported by the normal handling
            if validate(self._graphql_schema, document, [NoSchemaIntrospectionCustomRule]):
                response = request.make_response(
                    json.dumps({'errors': [{'message': 'GraphQL introspection is disabled.'}]}),
                    headers={'Content-Type': 'application/json'})
                response.status_code = 400
                return response
        return None

    @http.route('/checkout-redirect', type='http', auth='none', csrf=False)
    def checkout_redirect(self, access_token=None, **kwargs):
        """Replace the Odoo session ID with the provided one, used to redirect Alokai to Odoo checkout"""
        if access_token:
            redis_client = request.env['website']._redis_connect()
            if not redis_client:
                return request.redirect('/shop/checkout')
            session_id = redis_client.get(access_token)
            if session_id:
                try:
                    session = http.root.session_store.get(session_id)
                    if session and session.get('sale_order_id'):
                        sale_order_id = session.get('sale_order_id')
                        request.session = session
                        request.session.sid = session_id
                        request.session.modified = True
                        request.session.sale_order_id = sale_order_id
                        SaleOrder = request.env['sale.order'].sudo()
                        order_sudo = SaleOrder.browse(sale_order_id).exists()
                        request.session.website_sale_cart_quantity = order_sudo.cart_quantity
                        response = request.env['ir.http']._dispatch('/shop/checkout', request.httprequest.method)
                        response.set_cookie(
                            'session_id',
                            session_id,
                            path='/',
                            httponly=True,
                            samesite='None',
                            secure=True
                        )
                        return response
                except:
                    pass

        return request.redirect('/shop/checkout')

class AlokaiCmsMedia(http.Controller):
    """Image uploads for the CMS editor.

    A multipart endpoint rather than a GraphQL mutation: GraphQL cannot carry
    a file, and base64 in a JSON body would inflate every upload by a third.

    Images become ir.attachment records, which is what makes them part of the
    merchant's one media library - with ACLs, backups and reuse outside the
    CMS - rather than files on a storefront disk nobody backs up.
    """

    # An allowlist, not a denylist. SVG is deliberately absent: it can carry
    # <script>, which makes an uploaded SVG stored XSS on the storefront.
    ALLOWED_TYPES = {
        'image/jpeg': 'jpg',
        'image/png': 'png',
        'image/webp': 'webp',
        'image/avif': 'avif',
        'image/gif': 'gif',
    }
    MAX_BYTES = 8 * 1024 * 1024

    def _check_editor(self):
        if not request.env.user.has_group('graphql_alokai.group_cms_editor'):
            raise Forbidden('You do not have permission to upload content images.')

    @http.route('/alokai/cms/upload', type='http', auth='user', csrf=False, methods=['POST'])
    def cms_upload(self, **kwargs):
        self._check_editor()

        upload = request.httprequest.files.get('file')
        if not upload:
            return request.make_json_response({'error': 'No file was uploaded.'}, status=400)

        extension = self.ALLOWED_TYPES.get(upload.mimetype)
        if not extension:
            return request.make_json_response(
                {'error': 'Images only - JPG, PNG, WebP, AVIF or GIF.'}, status=415)

        data = upload.read()
        if len(data) > self.MAX_BYTES:
            return request.make_json_response(
                {'error': 'Images must be under 8 MB.'}, status=413)

        # The client filename is kept only as a readable label. The extension
        # comes from the sniffed mimetype, so a crafted name cannot control
        # what the file is served as.
        stem = os.path.splitext(upload.filename or 'image')[0][:60] or 'image'

        attachment = request.env['ir.attachment'].create({
            'name': '%s.%s' % (stem, extension),
            'raw': data,
            'mimetype': upload.mimetype,
            'res_model': 'alokai.website.page',
            'public': True,
        })

        return request.make_json_response({
            'id': attachment.id,
            'name': attachment.name,
            'size': len(data),
            'url': '/web/image/%s' % attachment.id,
        })

    @http.route('/alokai/cms/media', type='http', auth='user', csrf=False, methods=['GET'])
    def cms_media(self, limit=120, **kwargs):
        """The media library listing."""
        self._check_editor()

        attachments = request.env['ir.attachment'].search([
            ('res_model', '=', 'alokai.website.page'),
            ('mimetype', 'in', list(self.ALLOWED_TYPES)),
        ], order='create_date desc', limit=int(limit))

        return request.make_json_response([{
            'id': a.id,
            'name': a.name,
            'size': a.file_size,
            'uploadedAt': a.create_date.isoformat() if a.create_date else None,
            'url': '/web/image/%s' % a.id,
        } for a in attachments])
