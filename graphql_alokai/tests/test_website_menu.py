# -*- coding: utf-8 -*-
# Copyright 2026 ERPGAP/PROMPTEQUATION LDA
# License LGPL-3.0 or later (http://www.gnu.org/licenses/lgpl).
import importlib.util
from types import SimpleNamespace

from odoo.tests.common import TransactionCase, tagged
from odoo.tools.misc import file_path

from odoo.addons.graphql_alokai.schemas.objects import WebsiteMenu
from odoo.addons.graphql_alokai.schemas.website import WebsiteQuery


@tagged('post_install', '-at_install')
class TestWebsiteMenu(TransactionCase):
    """The storefront header's top entries are the header menus with no
    parent. Odoo's own top menu of the website stays, hidden and empty."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Menu = cls.env['website.menu']
        # Odoo gives a new website its top menu and the default entries.
        cls.website = cls.env['website'].create({'name': 'Menu test'})
        cls.main = cls.Menu._alokai_main_menus([cls.website.id])

    def _top_entries(self):
        return self.Menu.search([
            ('website_id', '=', self.website.id), ('parent_id', '=', False),
            ('is_footer', '=', False), ('is_main_menu', '=', False),
        ])

    def _header(self):
        env = self.env(context=dict(self.env.context, website_id=self.website.id))
        return WebsiteQuery.resolve_website_header_menu(None, SimpleNamespace(context={'env': env}))

    def test_a_new_website_has_its_entries_at_the_top_level(self):
        self.assertEqual(len(self.main), 1)
        self.assertFalse(self.main.child_id, 'the hidden top menu stays empty')
        self.assertTrue(self._top_entries(), "Odoo's default entries moved up")
        self.assertEqual(self.website.menu_id, self.main)

    def test_an_entry_without_parent_is_a_top_entry(self):
        menu = self.Menu.create({'name': 'Sale', 'url': '/sale', 'website_id': self.website.id})
        self.assertFalse(menu.parent_id)
        self.assertIn(menu, self._header())
        self.assertNotIn(self.main, self._header())

    def test_the_hidden_top_menu_is_never_a_parent(self):
        menu = self.Menu.create({'name': 'Sale', 'url': '/sale', 'website_id': self.website.id, 'parent_id': self.main.id})
        self.assertFalse(menu.parent_id)
        other = self.Menu.create({'name': 'Women', 'url': '#', 'website_id': self.website.id})
        child = self.Menu.create({'name': 'Dresses', 'url': '/dresses', 'website_id': self.website.id, 'parent_id': other.id})
        self.assertEqual(child.parent_id, other, 'a real parent is kept')
        child.write({'parent_id': self.main.id})
        self.assertFalse(child.parent_id)

    def test_an_entry_first_by_sequence_does_not_replace_the_hidden_top_menu(self):
        self.Menu.create({'name': 'First', 'url': '/first', 'website_id': self.website.id, 'sequence': -10})
        self.website.invalidate_recordset(['menu_id'])
        self.assertEqual(self.website.menu_id, self.main)
        self.assertEqual(self.Menu._alokai_main_menus([self.website.id]), self.main)

    def test_a_module_menu_lands_at_the_top_level(self):
        # As a module adds one: no website, under Odoo's default main menu.
        self.Menu.create({'name': 'Events', 'url': '/event', 'parent_id': self.env.ref('website.main_menu').id})
        events = self._top_entries().filtered(lambda m: m.name == 'Events')
        self.assertEqual(len(events), 1)
        self.assertFalse(self.main.child_id)

    def test_footer_columns_have_no_parent_and_are_not_header_entries(self):
        column = self.Menu.create({'name': 'Help', 'url': '#', 'website_id': self.website.id, 'is_footer': True})
        self.assertFalse(column.parent_id)
        self.assertFalse(column.is_main_menu)
        self.assertNotIn(column, self._header())

    def test_an_entry_without_a_link_has_no_url(self):
        heading = self.Menu.create({'name': 'Women', 'url': '#', 'website_id': self.website.id})
        link = self.Menu.create({'name': 'Sale', 'url': '/sale', 'website_id': self.website.id})
        self.assertEqual(heading.url, '#')
        self.assertIsNone(WebsiteMenu.resolve_url(heading, None))
        self.assertEqual(WebsiteMenu.resolve_url(link, None), '/sale')

    def test_is_main_menu_can_be_searched(self):
        self.assertIn(self.main, self.Menu.search([('is_main_menu', '=', True)]))
        self.assertNotIn(self.main, self.Menu.search([('is_main_menu', '=', False)]))
        self.assertTrue(self.main.is_main_menu)

    def test_a_new_entry_from_the_menu_screens_has_the_website(self):
        # Header Menu and Footer Menu: the website being edited, so Parent
        # Menu has something to offer.
        website = self.env['website'].get_current_website()
        defaults = self.Menu.with_context(alokai_menu_form=1, default_is_footer=True).default_get(['website_id', 'is_footer'])
        self.assertEqual(defaults.get('website_id'), website.id)
        # Elsewhere no website stays the default: a menu for every website.
        self.assertFalse(self.Menu.default_get(['website_id']).get('website_id'))


@tagged('post_install', '-at_install')
class TestWebsiteMenuWithoutOdooTopMenu(TransactionCase):
    """A website whose top menu Odoo no longer has, as when it was deleted:
    its header entries have no parent and some have submenus several levels
    deep. None of them is taken for the hidden top menu, and none is moved."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Menu = cls.env['website.menu']
        cls.website = cls.env['website'].create({'name': 'No top menu'})
        top = cls.Menu._alokai_main_menus([cls.website.id])
        # Odoo's own entries and top menu gone, as the merchant left them.
        cls.Menu.search([('website_id', '=', cls.website.id)]).filtered(lambda m: m not in top).unlink()
        top.unlink()
        # The oldest header menu without a parent is now one of theirs.
        cls.models = cls.Menu.create({'name': 'RC Models', 'url': '#', 'website_id': cls.website.id})
        # Deeper than Odoo lets the ORM write: as the merchant's data has it.
        cls.airplanes = cls.Menu.create({'name': 'RC Airplanes', 'url': '/airplanes', 'website_id': cls.website.id})
        cls.boats = cls.Menu.create({'name': 'RC Boats', 'url': '/boats', 'website_id': cls.website.id})
        cls.jets = cls.Menu.create({'name': 'Jets', 'url': '/jets', 'website_id': cls.website.id, 'parent_id': cls.airplanes.id})
        cls.env.cr.execute(
            "UPDATE website_menu SET parent_id = %s WHERE id IN %s",
            (cls.models.id, (cls.airplanes.id, cls.boats.id)))
        cls.Menu.invalidate_model()
        cls.Menu._parent_store_compute()

    def _parents(self):
        self.Menu.invalidate_model()
        return {menu.name: menu.parent_id.name for menu in (self.airplanes | self.boats | self.jets)}

    def test_no_entry_is_taken_for_the_hidden_top_menu(self):
        self.assertFalse(self.Menu._alokai_main_menus([self.website.id]))
        self.assertFalse(self.models.is_main_menu)
        self.assertIn(self.models, self.Menu.search([('is_main_menu', '=', False)]))

    def test_updating_the_module_moves_no_submenu(self):
        before = self._parents()
        self.Menu._alokai_mark_top_menus()
        self.Menu._alokai_flatten_header_menus()
        self.assertEqual(self._parents(), before)
        self.assertEqual(before['RC Airplanes'], 'RC Models')
        self.assertFalse(self.models.alokai_top_menu, 'a merchant entry is never flagged')

    def test_creating_a_menu_moves_no_submenu(self):
        before = self._parents()
        self.Menu.create({'name': 'Sale', 'url': '/sale', 'website_id': self.website.id})
        self.assertEqual(self._parents(), before)

    def test_a_merchant_entry_can_be_a_parent(self):
        sale = self.Menu.create({'name': 'Sale', 'url': '/sale', 'website_id': self.website.id})
        sale.write({'parent_id': self.models.id})
        self.assertEqual(sale.parent_id, self.models)

    def test_the_update_gives_back_a_parent_it_took(self):
        # As an earlier version left the database: the submenus of the
        # oldest entry moved to the top level.
        self.env.cr.execute("""
            CREATE TEMP TABLE alokai_menu_parent_backup AS
            SELECT id, parent_id FROM website_menu WHERE parent_id IS NOT NULL
        """)
        self.env.cr.execute(
            "UPDATE website_menu SET parent_id = NULL WHERE id IN %s", ((self.airplanes.id, self.boats.id),))
        self.Menu.invalidate_model()
        self.assertFalse(self.airplanes.parent_id)

        restored = _end_migrate().restore_menu_parents(self.env.cr)

        self.assertEqual(sorted(restored), sorted([self.airplanes.id, self.boats.id]))
        self.assertEqual(self._parents()['RC Airplanes'], 'RC Models')
        self.assertEqual(self.jets.parent_path, '%s/%s/%s/' % (self.models.id, self.airplanes.id, self.jets.id))


@tagged('post_install', '-at_install')
class TestWebsiteMenuTopMenuFlag(TransactionCase):
    """How Odoo's top menu of a website comes to be known."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Menu = cls.env['website.menu']
        cls.website = cls.env['website'].create({'name': 'Flag test'})
        cls.top = cls.Menu._alokai_main_menus([cls.website.id])

    def test_the_top_menu_odoo_makes_is_flagged(self):
        self.assertEqual(len(self.top), 1)
        self.assertTrue(self.top.alokai_top_menu)
        self.assertFalse(self.top.copy().alokai_top_menu, 'a copy is not the top menu')

    def test_an_unflagged_top_menu_is_recognised_by_its_name(self):
        # As one made before this module was installed.
        self.top.alokai_top_menu = False
        self.assertFalse(self.Menu._alokai_main_menus([self.website.id]))
        self.Menu._alokai_mark_top_menus()
        self.assertTrue(self.top.alokai_top_menu)

    def test_a_renamed_top_menu_is_not_guessed(self):
        self.top.write({'alokai_top_menu': False, 'name': 'Main'})
        self.Menu._alokai_mark_top_menus()
        self.assertFalse(self.top.alokai_top_menu)

    def test_the_update_keeps_entries_moved_out_of_the_top_menu(self):
        entry = self.Menu.create({'name': 'Women', 'url': '#', 'website_id': self.website.id})
        self.env.cr.execute(
            "CREATE TEMP TABLE alokai_menu_parent_backup (id int, parent_id int)")
        self.env.cr.execute(
            "INSERT INTO alokai_menu_parent_backup VALUES (%s, %s)", (entry.id, self.top.id))
        self.assertEqual(_end_migrate().restore_menu_parents(self.env.cr), [])
        self.assertFalse(entry.parent_id)


def _end_migrate():
    path = file_path('graphql_alokai/migrations/19.0.1.8.0/end-migrate.py')
    spec = importlib.util.spec_from_file_location('graphql_alokai_end_migrate_19_0_1_8_0', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module
