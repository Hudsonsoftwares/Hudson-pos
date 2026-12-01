# -*- coding: utf-8 -*-
"""1.11 -> 1.12: waitlist tags get an optional company.

Tags that exist before this version were offered by every company's Join Waitlist form.
The column is created here, empty, before the ORM adds it: otherwise Odoo would fill every
existing tag with the default (the installing user's company) and the other companies'
guests would lose them. Empty company = shared by every company, as before.
"""


def migrate(cr, version):
    cr.execute("SELECT to_regclass('pos_waitlist_tag')")
    if not cr.fetchone()[0]:
        return
    cr.execute("ALTER TABLE pos_waitlist_tag ADD COLUMN IF NOT EXISTS company_id int4")
