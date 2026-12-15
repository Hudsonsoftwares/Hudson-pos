# -*- coding: utf-8 -*-
"""Split seating: one waitlist party seated across several tables, each part on its own order.

A party willing to share that no single table (or group of free tables) can hold may be split
across the free seats of several tables, including tables other guests are already using
(e.g. 8 guests as 2 at table 1, 3 at table 2 and 3 at table 3). Each part is one row here:

* its table and how many of the party's guests sit there;
* its own POS order (uuid issued by the server when seated), so a part never lands on, or is
  merged into, the order of another party sharing that table (see pos.order._get_open_order).

The host may later merge the group's orders into one with the standard POS merge
(``mergeOrders``), choosing only among this group's orders. Until the group's visit is over
(``pos.waitlist.entry._seating_active``) each part keeps its seats at its table, also after its
order was merged into another part's order (see ``pos.waitlist.entry._table_occupancy``).
"""
from odoo import fields, models


class PosWaitlistSeat(models.Model):
    _name = 'pos.waitlist.seat'
    _description = 'Waitlist Split Seating Part'
    _order = 'entry_id, sequence, id'

    entry_id = fields.Many2one('pos.waitlist.entry', string="Waitlist Entry", required=True,
                               ondelete='cascade', index=True)
    company_id = fields.Many2one(related='entry_id.company_id', store=True, index=True)
    sequence = fields.Integer(default=10)
    table_id = fields.Many2one('restaurant.table', string="Table", required=True, ondelete='cascade',
                               index=True)
    guests = fields.Integer(string="Guests", required=True,
                            help="How many guests of the party sit at this table.")
    pos_order_uuid = fields.Char(readonly=True, copy=False, index='btree_not_null',
                                 help="Technical: uuid of this part's own POS order.")
    pos_order_id = fields.Many2one('pos.order', string="POS Order", readonly=True, copy=False,
                                   ondelete='set null', index='btree_not_null')

    _guests_positive = models.Constraint('CHECK (guests > 0)', 'Each part of a split group seats at least one guest.')
    _one_part_per_table = models.UniqueIndex('(entry_id, table_id)',
                                             'A split group has at most one part per table.')

    def _part_order(self):
        """This part's POS order, or an empty recordset when none reached the server yet."""
        self.ensure_one()
        part = self.sudo()
        if part.pos_order_id:
            return part.pos_order_id
        if part.pos_order_uuid:
            return self.env['pos.order'].sudo().search([('uuid', '=', part.pos_order_uuid)], limit=1)
        return self.env['pos.order'].sudo()

    def _part_paid(self):
        """True when this part paid its own bill: its guests left, its table is free again.

        A part order cancelled while the group is still there was merged into another part's
        order by the host (one bill for the group): its guests stay at their table until the
        group's order is paid.
        """
        self.ensure_one()
        return self._part_order().state in ('paid', 'done', 'invoiced')
