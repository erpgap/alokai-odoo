# -*- coding: utf-8 -*-
# Copyright 2026 ERPGAP/PROMPTEQUATION LDA
# License LGPL-3.0 or later (http://www.gnu.org/licenses/lgpl).

# Read back and dropped by end-migrate.py of this version.
BACKUP_TABLE = 'alokai_menu_parent_backup'


def migrate(cr, version):
    """Note every website menu's parent before the update.

    Until this version a website's hidden top menu was guessed: its oldest
    header menu without a parent. Where Odoo's own top menu had been deleted,
    that was one of the merchant's entries, and updating the module moved all
    of its submenus to the top level. end-migrate.py puts back any parent the
    update takes away, whatever the menus are.
    """
    if not version:
        return
    cr.execute(f'DROP TABLE IF EXISTS {BACKUP_TABLE}')
    cr.execute(f"""
        CREATE TABLE {BACKUP_TABLE} AS
        SELECT id, parent_id
          FROM website_menu
         WHERE parent_id IS NOT NULL
    """)
