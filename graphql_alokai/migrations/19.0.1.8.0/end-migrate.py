# -*- coding: utf-8 -*-
# Copyright 2026 ERPGAP/PROMPTEQUATION LDA
# License LGPL-3.0 or later (http://www.gnu.org/licenses/lgpl).
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)

# Written by pre-migrate.py of this version.
BACKUP_TABLE = 'alokai_menu_parent_backup'


def _table_exists(cr, table):
    cr.execute("SELECT to_regclass(%s) IS NOT NULL", (table,))
    return cr.fetchone()[0]


def restore_menu_parents(cr):
    """Give back the parent the update took from a website menu.

    A menu that had a parent before the update and has none after it gets it
    back, as long as that parent still exists on the same website and is not
    the hidden top menu Odoo makes (alokai_top_menu): moving entries out of
    that one is what the update is for. Returns the menus restored.

    In SQL on purpose: Odoo refuses through the ORM a menu deeper than two
    levels, and a merchant's menu may be deeper. This only puts back what the
    database had before the update. parent_path is rebuilt afterwards.
    """
    cr.execute(f"""
        UPDATE website_menu menu
           SET parent_id = backup.parent_id
          FROM {BACKUP_TABLE} backup
          JOIN website_menu parent ON parent.id = backup.parent_id
         WHERE menu.id = backup.id
           AND menu.parent_id IS NULL
           AND parent.website_id IS NOT DISTINCT FROM menu.website_id
           AND parent.alokai_top_menu IS NOT TRUE
     RETURNING menu.id
    """)
    restored = [row[0] for row in cr.fetchall()]
    if restored:
        env = api.Environment(cr, SUPERUSER_ID, {})
        env['website.menu'].invalidate_model(['parent_id', 'parent_path', 'child_id'])
        env['website.menu']._parent_store_compute()
        env.registry.clear_cache('templates')
    return restored


def migrate(cr, version):
    """Undo what the update did to menus that are not under Odoo's top menu.

    See pre-migrate.py: a database whose top menu Odoo no longer had lost one
    level of its header menu on every update. The parents are put back, and
    the backup dropped.
    """
    if not version or not _table_exists(cr, BACKUP_TABLE):
        return
    restored = restore_menu_parents(cr)
    if restored:
        _logger.warning(
            "graphql_alokai: gave %s website menus back the parent the update had taken: %s",
            len(restored), restored)
    cr.execute(f'DROP TABLE {BACKUP_TABLE}')
