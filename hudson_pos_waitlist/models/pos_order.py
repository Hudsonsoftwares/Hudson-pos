# -*- coding: utf-8 -*-
"""Refresh waitlist estimates when the POS's own table state changes.

Notification only. Table availability stays entirely in the standard POS flow: a table is
taken while it has a draft order, and the POS payment / cancel flow releases it by moving
that order out of draft. Nothing here decides or changes whether a table is free; the
waitlist estimate (``pos.waitlist.entry._queue_wait_estimates``) reads that state on every
request. These hooks only tell the open POS Waitlist screens and backend Waitlist views to
reload when it changes (the guest status page polls by itself).
"""
from odoo import api, fields, models

from .pos_waitlist_entry import EVENT_UPDATED

# Writing one of these on a table can change what the waitlist can seat (merge = parent_id).
_TABLE_CAPACITY_FIELDS = {'seats', 'active', 'floor_id', 'parent_id'}


def notify_waitlist_floors(env, floors):
    """Ask every POS / backend view with waiting guests on ``floors`` to reload (best effort)."""
    if not floors:
        return
    waiting = env['pos.waitlist.entry'].sudo().search([
        ('state', '=', 'waiting'), ('config_id.floor_ids', 'in', floors.ids),
    ])
    for config in waiting.config_id:
        try:
            config._notify(EVENT_UPDATED, {'entries': []})
        except Exception:  # noqa: BLE001 - never block a POS order on the bus
            pass
    # Backend Waitlist list / form show the same live estimate (estimated_wait_label).
    waiting._notify_backend()


WAITLIST_SEATING_SELECTION = [
    ('private', "Private table"),
    ('combined', "Combined tables"),
    ('shared', "Shared table"),
    ('split', "Split group"),
]
# Seatings whose order must stay its own order on a table other parties also use.
WAITLIST_SEPARATE_SEATINGS = ('shared', 'split')


class PosOrder(models.Model):
    _inherit = 'pos.order'

    # How the waitlist party of this order was seated. Stored on the order so every POS gets it
    # with the order itself (orders list badge, "never merge a shared table's orders" rule).
    waitlist_token = fields.Char(string="Waitlist No.", readonly=True, copy=False, index='btree_not_null')
    waitlist_seating = fields.Selection(WAITLIST_SEATING_SELECTION, string="Waitlist Seating",
                                        readonly=True, copy=False)
    waitlist_part = fields.Char(string="Group Part", readonly=True, copy=False,
                                help="Split group: this order's part, e.g. 2/3 (table 2 of 3).")

    @api.model
    def _waitlist_seating_vals(self, entry, part=None):
        """``waitlist_*`` values of the order of ``entry`` (or of one ``part`` of its split)."""
        entry = entry.sudo()
        if part:
            parts = entry._split_parts()
            index = list(parts.ids).index(part.id) + 1 if part.id in parts.ids else 0
            return {'waitlist_token': entry.token, 'waitlist_seating': 'split',
                    'waitlist_part': '%s/%s' % (index, len(parts)) if index else False}
        if entry.split_seating:
            seating = 'split'
        elif entry.shared_seating:
            seating = 'shared'
        elif len(entry.table_ids) > 1:
            seating = 'combined'
        else:
            seating = 'private'
        return {'waitlist_token': entry.token, 'waitlist_seating': seating, 'waitlist_part': False}

    @api.model_create_multi
    def create(self, vals_list):
        orders = super().create(vals_list)
        # A waitlist guest's own order (uuid issued when they were seated): link it to them.
        uuids = [o.uuid for o in orders if o.uuid]
        if uuids:
            for entry in self.env['pos.waitlist.entry'].sudo().search([
                    ('pos_order_uuid', 'in', uuids), ('pos_order_id', '=', False)]):
                order = orders.filtered(lambda o: o.uuid == entry.pos_order_uuid)[:1]
                entry.pos_order_id = order
                if not entry.split_seating:  # a split's orders are labelled per part below
                    order.sudo().write(self._waitlist_seating_vals(entry))
            # A part of a split group: its own order at its table.
            for part in self.env['pos.waitlist.seat'].sudo().search([
                    ('pos_order_uuid', 'in', uuids), ('pos_order_id', '=', False)]):
                order = orders.filtered(lambda o: o.uuid == part.pos_order_uuid)[:1]
                part.pos_order_id = order
                order.sudo().write(self._waitlist_seating_vals(part.entry_id, part))
        # A new order on a table: that table is now occupied.
        notify_waitlist_floors(self.env, orders.sudo().table_id.floor_id)
        return orders

    def _get_open_order(self, order):
        """One order per party, also when several parties share a table.

        pos_restaurant attaches an incoming draft table order to ANY draft order of the same
        table (two terminals opening one table end up on one order). With waitlist guests
        sharing a table, each party has its own order, so (same approach as the KDS self-order
        fix in hudson_kitchen_display):

        * the own order of a guest seated at a shared table (uuid issued at seating) only ever
          matches itself: created as its own order, then updated by its own uuid;
        * no other order is ever merged into it: an order already on the server updates itself,
          a new one goes to the table's other open order, else is created.

        Every part of a split group (``pos.waitlist.seat``) is such an own order too.

        Every other case (any table without a shared waitlist seating) is the standard one.
        """
        uuid = order.get('uuid')
        if not (uuid and order.get('table_id') and order.get('state') == 'draft'):
            return super()._get_open_order(order)
        if self._waitlist_separate_uuids([uuid]):
            return self.search([('uuid', '=', uuid)], limit=1)
        found = super()._get_open_order(order)
        if not found or found.uuid == uuid or not self._waitlist_separate_uuids([found.uuid]):
            return found
        own = self.search([('uuid', '=', uuid)], limit=1)
        if own:
            return own
        drafts = self.search([('table_id', '=', found.table_id.id), ('state', '=', 'draft'),
                              ('config_id', '=', found.config_id.id)], order='id desc')
        separate = self._waitlist_separate_uuids(drafts.mapped('uuid'))
        return drafts.filtered(lambda o: o.uuid not in separate)[:1]

    @api.model
    def _waitlist_separate_uuids(self, uuids):
        """The uuids among ``uuids`` of waitlist orders that must stay separate: a guest's own
        order at a shared table, or the order of a part of a split group."""
        uuids = [u for u in uuids if u]
        if not uuids:
            return set()
        separate = set(self.env['pos.waitlist.entry'].sudo().search([
            ('shared_seating', '=', True), ('pos_order_uuid', 'in', uuids)]).mapped('pos_order_uuid'))
        separate |= set(self.env['pos.waitlist.seat'].sudo().search([
            ('pos_order_uuid', 'in', uuids)]).mapped('pos_order_uuid'))
        return separate

    def write(self, vals):
        if 'state' not in vals and 'table_id' not in vals:
            return super().write(vals)
        # Paid / cancelled (the table is released) or moved to another table. The POS sync
        # re-sends state / table on every save: only real changes are worth a refresh.
        changed = self.sudo().filtered(lambda o: (
            ('state' in vals and vals['state'] != o.state)
            or ('table_id' in vals and (vals['table_id'] or False) != o.table_id.id)))
        floors = changed.table_id.floor_id
        res = super().write(vals)
        if vals.get('state') and vals['state'] != 'draft':
            changed._waitlist_release_merged_tables()
        notify_waitlist_floors(self.env, floors | changed.table_id.floor_id)
        return res

    def _waitlist_release_merged_tables(self):
        """Unmerge the tables of a group nobody uses any more.

        The POS unmerges a table's children only after a payment on its own screen
        (pos_restaurant ``afterOrderValidation``); an order cancelled, or paid elsewhere,
        leaves them merged, and the waitlist would keep offering 103 + 106 as one table.
        Once the group has no open order and no waitlist party holding it, every table is
        released on its own again.
        """
        Table = self.env['restaurant.table'].sudo()
        Entry = self.env['pos.waitlist.entry'].sudo()
        done = self.sudo().filtered(lambda o: o.state != 'draft')
        tables = done.table_id
        # Every table of the waitlist seating these orders belong to: the last part of a
        # split group paid at table 110 also frees its part at 106 merged under 103.
        uuids = [u for u in done.mapped('uuid') if u]
        if uuids:
            seatings = Entry.search([('pos_order_uuid', 'in', uuids)])
            seatings |= self.env['pos.waitlist.seat'].sudo().search([('pos_order_uuid', 'in', uuids)]).entry_id
            tables |= seatings.table_id | seatings.table_ids | seatings.seat_ids.table_id
        roots = Table
        for table in tables:
            root = table
            while root.parent_id:
                root = root.parent_id
            roots |= root
        for root in roots:
            groups, _roots = Entry._merged_tables(root)
            children = groups.get(root.id) or Table
            if children and not Entry._table_occupancy(root):
                config = (done.filtered(lambda o: o.table_id in (root | children))[:1] or done[:1]).config_id
                for child in children:
                    child.set_parent_id(None, None, config.id)


class RestaurantTable(models.Model):
    _inherit = 'restaurant.table'

    # When the table was last merged under another one (floor plan merge or combined waitlist
    # seating): tells a merge made for the guests there now from one left over from an
    # earlier visit (pos.waitlist.entry._leftover_merged_children). write_date is no use:
    # saving the floor plan rewrites every table.
    waitlist_merged_at = fields.Datetime(string="Merged At", readonly=True, copy=False)

    def write(self, vals):
        if 'parent_id' in vals and 'waitlist_merged_at' not in vals:
            # Only tables whose merge really changes: replaying the same merge (the POS
            # re-sends set_parent_id) must not make an old merge look new. Transaction time,
            # like the orders' create_date it is compared with.
            new_parent = vals['parent_id'] or False
            if isinstance(new_parent, models.BaseModel):
                new_parent = new_parent.id
            changed = self.sudo().filtered(lambda t: t.parent_id.id != new_parent)
            if changed:
                super(RestaurantTable, changed).write(
                    {'waitlist_merged_at': self.env.cr.now() if new_parent else False})
        if not _TABLE_CAPACITY_FIELDS & set(vals):
            return super().write(vals)
        floors = self.sudo().floor_id
        res = super().write(vals)
        notify_waitlist_floors(self.env, floors | self.sudo().floor_id)
        return res
