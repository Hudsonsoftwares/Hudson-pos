# -*- coding: utf-8 -*-
"""-> 1.16: POS orders carry how their waitlist party was seated (waitlist_token / _seating / _part).

Open orders of guests already seated get the values too, so a shared table's orders opened
before the upgrade are protected (never merged / cancelled together) and labelled in the POS
Orders list like new ones.
"""
from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    Order = env['pos.order']
    entries = env['pos.waitlist.entry'].search([('state', '=', 'seated')])
    for entry in entries:
        if entry.split_seating:
            for part in entry._split_parts():
                order = part._part_order()
                if order and order.state == 'draft' and not order.waitlist_seating:
                    order.write(Order._waitlist_seating_vals(entry, part))
            continue
        order = entry.pos_order_id or (entry.pos_order_uuid and Order.search(
            [('uuid', '=', entry.pos_order_uuid)], limit=1))
        if order and order.state == 'draft' and not order.waitlist_seating:
            order.write(Order._waitlist_seating_vals(entry))
