# -*- coding: utf-8 -*-
# Copyright 2024 ERPGAP/PROMPTEQUATION LDA
# License LGPL-3.0 or later (http://www.gnu.org/licenses/lgpl).

import graphene
from graphql import GraphQLError
import odoo
import re
import uuid
from odoo import http, _
from odoo.http import request
from odoo.exceptions import UserError, AccessDenied
from odoo.addons.auth_signup.models.res_users import SignupError
from odoo.addons.graphql_alokai.schemas.objects import User, Order, WishlistItem
from odoo.addons.website_mass_mailing.controllers.main import MassMailController
from odoo.addons.auth_totp.controllers.home import TRUSTED_DEVICE_COOKIE,TRUSTED_DEVICE_AGE_DAYS
from odoo.addons.graphql_alokai.graphql.registry import mutation_registry


class TwoFactorOutput(graphene.ObjectType):
    user = graphene.Field(lambda: User)
    key = graphene.String()
    value = graphene.String()
    max_age = graphene.Int()
    httponly = graphene.Boolean()
    samesite = graphene.String()


class LoginOutput(graphene.ObjectType):
    user = graphene.Field(lambda: User)
    cart = graphene.Field(lambda: Order)
    wishlist_items = graphene.List(WishlistItem)


class CheckoutRedirectOutput(graphene.ObjectType):
    access_token = graphene.String()


def _after_login(env, website, user, subscribe_newsletter):
    """Once the session is fully logged in: claim the cart, subscribe to the
    newsletter and return the (cart, wishlist items) to send back."""
    # Update SO
    order = getattr(user.partner_id, 'last_website_so_id', False)
    if not order or order.state != 'draft':
        request.session['sale_order_id'] = None
        order = website._get_and_cache_current_cart()
        if order:
            # Claim the cart for the logged-in partner (recomputes
            # addresses, pricelist, fiscal position, taxes and prices).
            order._update_address(user.partner_id.id, ['partner_id'])

    # Subscribe Newsletter
    if website and website.alokai_mailing_list_id and subscribe_newsletter:
        MassMailController().subscribe(website.alokai_mailing_list_id.id, user.login, 'email')

    wishlist_items = env['product.wishlist'].sudo().search([
        ('partner_id', '=', user.partner_id.id), ('website_id', '=', website.id)])
    # Evaluate publishability once per distinct template (on the shared
    # prefetched recordset) instead of re-sudoing and recomputing per
    # wishlist item.
    valid_templates = wishlist_items.product_id.product_tmpl_id.filtered(
        lambda t: t.is_published and t._can_be_added_to_cart())
    wishlist_items = wishlist_items.filtered(
        lambda wish: wish.product_id.product_tmpl_id in valid_templates)
    return order, wishlist_items


class Login(graphene.Mutation):
    class Arguments:
        email = graphene.String(required=True)
        password = graphene.String(required=True)
        subscribe_newsletter = graphene.Boolean(default_value=False)

    Output = LoginOutput

    @staticmethod
    def mutate(self, info, email, password, subscribe_newsletter):
        env = info.context['env']
        website = env['website'].get_current_website()

        # Set email in lowercase
        email = email.lower()

        try:
            credential = {'login': email, 'password': password, 'type': 'password'}
            auth_info = request.session.authenticate(request.env, credential)
            user = env['res.users'].sudo().browse(auth_info['uid'])

            if bool(user._mfa_type()):
                cookies = request.httprequest.cookies
                key = cookies.get(TRUSTED_DEVICE_COOKIE)
                if key:
                    user_match = request.env['auth_totp.device']._check_credentials_for_uid(
                        scope="browser", key=key, uid=user.id)
                    if user_match:
                        request.session.finalize(request.env)

            if not request.session.uid:
                # Second factor pending: the session isn't logged in yet.
                # totpVerification finishes the login (cart, wishlist, newsletter).
                request.session['alokai_login_newsletter'] = bool(subscribe_newsletter)
                return LoginOutput(user=user.with_context(alokai_limited_user=True),
                                   cart=None, wishlist_items=[])

            order, wishlist_items = _after_login(env, website, user, subscribe_newsletter)
            return LoginOutput(
                user=user,
                # None when empty so the non-nullable Order.id isn't resolved on it.
                cart=order or None,
                wishlist_items=wishlist_items,
            )

        except odoo.exceptions.AccessDenied as e:
            if e.args == odoo.exceptions.AccessDenied().args:
                raise GraphQLError(_('Wrong email or password.'))
            else:
                raise GraphQLError(_(e.args[0]))


class Logout(graphene.Mutation):

    Output = graphene.Boolean

    @staticmethod
    def mutate(self, info):
        request.session.logout()
        return True


class Register(graphene.Mutation):
    class Arguments:
        name = graphene.String(required=True)
        email = graphene.String(required=True)
        password = graphene.String(required=True)
        subscribe_newsletter = graphene.Boolean(default_value=False)

    Output = User

    @staticmethod
    def mutate(self, info, name, email, password, subscribe_newsletter):
        env = info.context['env']
        website = env['website'].get_current_website()

        # Set email in lowercase
        email = email.lower()

        data = {
            'name': name,
            'login': email,
            'password': password,
        }

        if env['res.users'].sudo().search([('login', '=', data['login'])], limit=1):
            raise GraphQLError(_('Another user is already registered using this email address.'))

        env['res.users'].sudo().signup(data)

        # Subscribe Newsletter
        if website and website.alokai_mailing_list_id and subscribe_newsletter:
            MassMailController().subscribe(website.alokai_mailing_list_id.id, email, 'email')

        return env['res.users'].sudo().search([('login', '=', data['login'])], limit=1)


class ResetPassword(graphene.Mutation):
    class Arguments:
        email = graphene.String(required=True)

    Output = User

    @staticmethod
    def mutate(self, info, email):
        env = info.context['env']
        ResUsers = env['res.users'].sudo()
        create_user = info.context.get('create_user', False)

        # Set email in lowercase
        email = email.lower()

        user = ResUsers.search([('login', '=', email)])
        if not user:
            user = ResUsers.search([('email', '=', email)])
        if len(user) != 1:
            raise GraphQLError(_('Invalid email.'))

        try:
            user.with_context(create_user=create_user).api_action_reset_password()
            # Return only what the caller sent.
            return user.with_context(alokai_limited_user=True)
        except UserError as e:
            raise GraphQLError(e.name or e.value)
        except SignupError:
            raise GraphQLError(_('Could not reset your password.'))
        except Exception as e:
            raise GraphQLError(str(e))


class ChangePassword(graphene.Mutation):
    class Arguments:
        token = graphene.String(required=True)
        new_password = graphene.String(required=True)

    Output = User

    @staticmethod
    def mutate(self, info, token, new_password):
        env = info.context['env']

        data = {
            'password': new_password,
        }

        ResUsers = env['res.users'].sudo()

        try:
            login, password = ResUsers.signup(data, token)
            return ResUsers.search([('login', '=', login)], limit=1)
        except UserError as e:
            raise GraphQLError(e.args[0])
        except SignupError:
            raise GraphQLError(_('Could not change your password.'))
        except Exception as e:
            raise GraphQLError(str(e))


class UpdatePassword(graphene.Mutation):
    class Arguments:
        current_password = graphene.String(required=True)
        new_password = graphene.String(required=True)

    Output = User

    @staticmethod
    def mutate(self, info, current_password, new_password):
        env = info.context['env']
        if env.uid:
            user = env['res.users'].sudo().search([('id', '=', env.uid), ('active', 'in', [True, False])], limit=1)

            # Prevent "Public User" to be Updated
            if user and user._is_public():
                raise GraphQLError(_('Partner cannot be updated.'))
            try:
                # change_password() already re-verifies current_password
                # internally via _check_credentials.
                user.change_password(current_password, new_password)
            except Exception:
                raise GraphQLError(_('Incorrect password.'))

            # password is part of the session token (see res.users
            # _get_session_token_fields), so changing it invalidates the
            # current session unless we refresh the token in place (same
            # pattern Odoo's own /my/security password change uses).
            new_token = user._compute_session_token(request.session.sid)
            request.session.session_token = new_token
            return user
        else:
            raise GraphQLError(_('You must be logged in.'))




class TotpVerification(graphene.Mutation):
    class Arguments:
        code = graphene.String(required=True)
        user_id = graphene.Int(required=True)
        remember_device = graphene.Boolean(default_value=False)

    Output = TwoFactorOutput

    @staticmethod
    def mutate(self, info, code, user_id, remember_device):
        env = info.context['env']
        website = env['website'].get_current_website()
        request.website = website
        # Verify the code for the user pending in the session, the one
        # finalize() logs in, as auth_totp's /web/login/totp.
        pre_uid = request.session.get('pre_uid')
        if not pre_uid or request.session.uid:
            raise GraphQLError(_("No login is waiting for a two-factor code."))
        if user_id != pre_uid:
            raise GraphQLError(_("Invalid authentication code."))
        user = env['res.users'].sudo().browse(pre_uid)
        key = False

        try:
            with user._assert_can_auth(user=pre_uid):
                # _totp_check no longer exists in 19.
                user._check_credentials({
                    'type': user._mfa_type(),
                    'token': int(re.sub(r'\s', '', code)),
                }, {'interactive': True})
        except AccessDenied as e:
            # auth_totp counts the failed code to rate limit guessing, and graphql_base
            # rolls back a request that returns an error: keep the count, or codes could
            # be guessed through the storefront without limit.
            env.cr.commit()
            raise GraphQLError(_(str(e)))
        except ValueError:
            raise GraphQLError(_("Invalid authentication code format."))

        request.session.finalize(request.env)
        request.update_env(user=request.session.uid)
        request.update_context(**request.session.context)
        _after_login(env, website, user, request.session.pop('alokai_login_newsletter', False))
        if remember_device:
            name = _("%(browser)s on %(platform)s",
                     browser=request.httprequest.user_agent.browser.capitalize(),
                     platform=request.httprequest.user_agent.platform.capitalize(),
                     )

            if request.geoip.city.name:
                name += f" ({request.geoip.city.name}, {request.geoip.country_name})"

            key = request.env['auth_totp.device']._generate("browser", name)

        return TwoFactorOutput(user=user,
                               key=TRUSTED_DEVICE_COOKIE,
                               value=key,
                               max_age=TRUSTED_DEVICE_AGE_DAYS,
                               httponly=True,
                               samesite='Lax')


class CheckoutRedirect(graphene.Mutation):
    class Arguments:
        session_id = graphene.String(required=True)

    Output = CheckoutRedirectOutput

    @staticmethod
    def mutate(self, info, session_id=None):
        # Always return an access token regardless of session validity
        # to avoid exposing whether a given session_id exists (prevents session probing)
        access_token = str(uuid.uuid4())

        if session_id:
            try:
                session = http.root.session_store.get(session_id)
                if session and session.get('sale_order_id'):
                    redis_client = info.context['env']['website']._redis_connect()
                    if redis_client:
                        pipe = redis_client.pipeline()
                        pipe.set(access_token, session_id, ex=60)  # 60-second TTL
                        pipe.execute()
            except:
                pass

        return CheckoutRedirectOutput(access_token=access_token)


class SignMutation(graphene.ObjectType):
    login = Login.Field(description='Authenticate user with email and password and retrieves token.')
    logout = Logout.Field(description='Logout user')
    register = Register.Field(description='Register a new user with email, name and password.')
    reset_password = ResetPassword.Field(description="Send change password url to user's email.")
    change_password = ChangePassword.Field(description="Set new user's password with the token from the change "
                                                       "password url received in the email.")
    update_password = UpdatePassword.Field(description="Update user password.")
    totp_verification = TotpVerification.Field(description="Two-Factor Verification")
    checkout_redirect = CheckoutRedirect.Field(description="Returns access token to redirect user to Odoo checkout")

mutation_registry.append(SignMutation)
