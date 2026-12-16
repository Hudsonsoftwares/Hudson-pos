# -*- coding: utf-8 -*-
# Part of Hudson. See LICENSE file for full copyright and licensing details.
"""Walk-in occupancy (open POS order without booking) and reservation-aware table opening.

Server-side rules covered here:
- a table occupied by a walk-in guest refuses new Booked / Pending bookings over the
  occupied time, whatever the entry point (ORM / backend, POS RPC, website table choice);
- Checked-In bookings, other tables, later times and plain state changes are not blocked;
- paying the walk-in order frees the table;
- "Another Guest" (a walk-in order on a table whose reservation time has arrived) leaves the
  reservation untouched; "Confirm" checks the reservation in and links the table's order.
"""

import uuid
from datetime import timedelta

from odoo import fields
from odoo.exceptions import UserError, ValidationError
from odoo.tests.common import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestWalkinOccupancy(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env.user.tz = 'UTC'
        cls.appt_type = cls.env['appointment.type'].create({
            'name': 'Walk-in Occupancy Dining',
            'booking_target': 'resources',
            'appointment_duration': 2.0,
            'appointment_tz': 'UTC',
        })
        cls.partner = cls.env['res.partner'].create({'name': 'Walkin Occupancy Guest', 'phone': '+15550001111'})
        bank_journal = cls.env['account.journal'].search([('type', '=', 'bank'), ('company_id', '=', cls.env.company.id)], limit=1) or cls.env['account.journal'].create(
            {'name': 'Bank WO', 'type': 'bank', 'code': 'BNKWO'})
        sale_journal = cls.env['account.journal'].search([('type', '=', 'sale'), ('company_id', '=', cls.env.company.id)], limit=1) or cls.env['account.journal'].create(
            {'name': 'Sale WO', 'type': 'sale', 'code': 'POSWO'})
        cls.payment_method = cls.env['pos.payment.method'].search([('journal_id', '=', bank_journal.id)], limit=1) or \
            cls.env['pos.payment.method'].create({'name': 'Bank WO', 'type': 'bank', 'journal_id': bank_journal.id})
        cls.pos_config = cls.env['pos.config'].create({
            'name': 'Walk-in Occupancy POS',
            'journal_id': sale_journal.id,
            'closing_journal_id': sale_journal.id,
            'payment_method_ids': [(4, cls.payment_method.id)],
            'module_pos_restaurant': True,
            'use_booking': True,
            'booking_appointment_type_id': cls.appt_type.id,
        })
        cls.pos_config.company_id.partner_id.tz = 'UTC'
        cls.floor = cls.env['restaurant.floor'].create({
            'name': 'Walk-in Occupancy Floor',
            'pos_config_ids': [(4, cls.pos_config.id)],
        })
        cls.table_1 = cls.env['restaurant.table'].create({'table_number': 901, 'floor_id': cls.floor.id, 'seats': 4})
        cls.table_2 = cls.env['restaurant.table'].create({'table_number': 902, 'floor_id': cls.floor.id, 'seats': 4})
        cls.table_1._sync_appointment_resource()
        cls.table_2._sync_appointment_resource()
        cls.res_1 = cls.table_1.appointment_resource_id
        cls.res_2 = cls.table_2.appointment_resource_id
        cls.appt_type.resource_ids = [(6, 0, [cls.res_1.id, cls.res_2.id])]
        cls.dish = cls.env['product.product'].create({
            'name': 'Walk-in Occupancy Dish', 'type': 'consu', 'available_in_pos': True,
            'lst_price': 10.0, 'taxes_id': [(5, 0, 0)],
        })

    # ------------------------------------------------------------------ helpers
    def _session(self):
        if not self.pos_config.current_session_id:
            self.pos_config.open_ui()
        return self.pos_config.current_session_id

    def _sync_order(self, table, state='draft', order_uuid=None, booking=None):
        session = self._session()
        order_uuid = order_uuid or str(uuid.uuid4())
        # Same line uuid on every sync of an order (a re-sync updates the line, never adds one).
        line_uuid = str(uuid.uuid5(uuid.NAMESPACE_URL, order_uuid))
        price = self.dish.lst_price
        lines = [[0, 0, {
            'name': self.dish.display_name, 'price_unit': price, 'product_id': self.dish.id,
            'price_subtotal': price, 'price_subtotal_incl': price, 'qty': 1, 'tax_ids': [],
            'uuid': line_uuid,
        }]]
        payments = []
        if state == 'paid':
            payments = [[0, 0, {
                'amount': price, 'payment_method_id': self.payment_method.id,
                'payment_date': fields.Datetime.to_string(fields.Datetime.now()), 'uuid': str(uuid.uuid4()),
            }]]
        payload = {
            'name': f'Order {order_uuid[:8]}', 'uuid': order_uuid, 'session_id': session.id,
            'table_id': table.id, 'partner_id': False, 'user_id': self.env.uid,
            'date_order': fields.Datetime.to_string(fields.Datetime.now()),
            'fiscal_position_id': False,
            'pricelist_id': session.config_id.pricelist_id.id or False,
            'to_invoice': False, 'state': state, 'is_refund': False,
            'amount_tax': 0.0, 'amount_total': price, 'amount_paid': price if state == 'paid' else 0.0,
            'amount_return': 0.0, 'lines': lines, 'payment_ids': payments, 'customer_count': 2,
        }
        if booking is not None:
            payload['booking_id'] = booking.id
        self.env['pos.order'].sync_from_ui([payload])
        return self.env['pos.order'].search([('uuid', '=', order_uuid)], limit=1)

    def _booking_vals(self, resource, start, state='confirmed', hours=1.0):
        return {
            'appointment_type_id': self.appt_type.id, 'partner_id': self.partner.id,
            'resource_ids': [(6, 0, [resource.id])], 'party_size': 2,
            'start_datetime': start, 'end_datetime': start + timedelta(hours=hours),
            'state': state, 'pos_config_id': self.pos_config.id,
        }

    def _create_booking(self, resource, start, state='confirmed', hours=1.0, **ctx):
        return self.env['appointment.booking'].with_context(skip_closing_day_check=True, **ctx).create(
            self._booking_vals(resource, start, state, hours))

    def _now(self):
        return fields.Datetime.now().replace(microsecond=0)

    # ------------------------------------------------------------------ occupancy
    def test_walkin_order_is_occupancy(self):
        order = self._sync_order(self.table_1)
        occ = self.env['pos.order']._hudson_walkin_occupancy(company_id=self.pos_config.company_id.id)
        mine = [o for o in occ if o['order'] == order]
        self.assertEqual(len(mine), 1, "An open walk-in order occupies its table")
        self.assertIn(self.table_1, mine[0]['tables'])
        self.assertGreaterEqual(mine[0]['end'], mine[0]['start'] + timedelta(hours=2),
                                "Expected end = start + the table's booking duration (2h)")

    def test_backend_booking_on_occupied_table_refused(self):
        """ORM / backend create bypassing the POS UI is refused on an occupied table."""
        self._sync_order(self.table_1)
        with self.assertRaisesRegex(ValidationError, 'walk-in'):
            self._create_booking(self.res_1, self._now())
        with self.assertRaisesRegex(ValidationError, 'walk-in'):
            self._create_booking(self.res_1, self._now(), state='pending_payment')

    def test_pos_rpc_booking_on_occupied_table_refused(self):
        self._sync_order(self.table_1)
        with self.assertRaises((ValidationError, UserError)) as err:
            self.env['pos.config'].pos_create_booking(self.pos_config.id, {
                'customer_name': 'Second Guest', 'customer_phone': '+15550002222', 'party_size': 2,
                'table_id': self.table_1.id,
                'start_datetime': fields.Datetime.to_string(self._now() + timedelta(minutes=5)),
                'duration': 1.0,
            })
        self.assertIn('walk-in', str(err.exception))

    def test_move_or_retable_onto_occupied_table_refused(self):
        self._sync_order(self.table_1)
        later = self._create_booking(self.res_1, self._now() + timedelta(days=1))
        with self.assertRaisesRegex(ValidationError, 'walk-in'):
            later.write({'start_datetime': self._now(), 'end_datetime': self._now() + timedelta(hours=1)})
        other = self._create_booking(self.res_2, self._now())
        with self.assertRaisesRegex(ValidationError, 'walk-in'):
            other.write({'resource_ids': [(6, 0, [self.res_1.id])]})

    def test_occupancy_does_not_block_other_cases(self):
        self._sync_order(self.table_1)
        # Another table, a later time, and a Checked-In booking (guest already seated) are allowed.
        self.assertTrue(self._create_booking(self.res_2, self._now()))
        self.assertTrue(self._create_booking(self.res_1, self._now() + timedelta(days=1)))
        self.assertTrue(self._create_booking(self.res_1, self._now(), state='checked_in'))
        # A plain state change (e.g. payment confirmed) is never refused.
        # (one hour later than the Checked-In one: still inside the walk-in's occupied time)
        pending = self._create_booking(self.res_1, self._now() + timedelta(hours=1), state='pending_payment',
                                       hudson_skip_walkin_check=True)
        pending.write({'state': 'confirmed'})
        self.assertEqual(pending.state, 'confirmed')

    def test_paid_walkin_order_frees_table(self):
        order_uuid = str(uuid.uuid4())
        self._sync_order(self.table_1, order_uuid=order_uuid)
        with self.assertRaisesRegex(ValidationError, 'walk-in'):
            self._create_booking(self.res_1, self._now())
        self._sync_order(self.table_1, state='paid', order_uuid=order_uuid)
        self.assertTrue(self._create_booking(self.res_1, self._now()), "Table is free once the order is paid")

    def test_website_table_choice_skips_occupied_tables(self):
        self._sync_order(self.table_1)
        now = self._now()
        res_ids = self.env['appointment.booking']._hudson_walkin_occupied_resource_ids(
            now, now + timedelta(hours=1), company_id=self.pos_config.company_id.id)
        self.assertIn(self.res_1.id, res_ids)
        self.assertNotIn(self.res_2.id, res_ids)
        tomorrow = self.env['appointment.booking']._hudson_walkin_occupied_resource_ids(
            now + timedelta(days=1), now + timedelta(days=1, hours=1), company_id=self.pos_config.company_id.id)
        self.assertNotIn(self.res_1.id, tomorrow)

    # ------------------------------------------------------------------ reservation-aware table opening
    def test_another_guest_keeps_reservation_status(self):
        """A walk-in order on a table whose reservation time has arrived ("Another Guest")
        does not check in, cancel or no-show the reservation, nor link to it."""
        reservation = self._create_booking(self.res_1, self._now() - timedelta(minutes=10), hours=2)
        order = self._sync_order(self.table_1)
        self.assertEqual(reservation.state, 'confirmed')
        self.assertFalse(order.booking_id, "The walk-in order is not linked to the reservation")
        # Paying the walk-in guest's order must not check out / change the reservation either.
        self._sync_order(self.table_1, state='paid', order_uuid=order.uuid)
        self.assertEqual(reservation.state, 'confirmed')

    def test_confirm_checks_in_reservation(self):
        """"Confirm": staff confirm the guest; the reservation becomes Checked In and the
        table's order is linked to it."""
        reservation = self._create_booking(self.res_1, self._now() - timedelta(minutes=10), hours=2)
        self.env['pos.config'].pos_update_booking(self.pos_config.id, reservation.id, {'state': 'checked_in'})
        self.assertEqual(reservation.state, 'checked_in')
        order = self._sync_order(self.table_1)
        self.assertEqual(order.booking_id, reservation)
        occ = self.env['pos.order']._hudson_walkin_occupancy(company_id=self.pos_config.company_id.id)
        self.assertFalse([o for o in occ if o['order'] == order],
                         "The reservation guest's order is not walk-in occupancy")

    # ------------------------------------------------------------------ only the table that is really occupied
    def test_linked_table_walkin_does_not_block(self):
        """A walk-in guest on a table that is only linked (combinable) to the booked table,
        not merged with it, does not block the booked table."""
        self.res_1.linked_resource_ids = [(6, 0, [self.res_2.id])]
        self._sync_order(self.table_2)
        with self.assertRaisesRegex(ValidationError, 'walk-in'):
            self._create_booking(self.res_2, self._now())
        self.assertTrue(self._create_booking(self.res_1, self._now()),
                        "The guest sits at the linked table only: the booked table is free")
        self.assertTrue(self.env['pos.config'].pos_create_booking(self.pos_config.id, {
            'customer_name': 'Linked Guest', 'customer_phone': '+15550003333', 'party_size': 2,
            'table_id': self.table_1.id,
            'start_datetime': fields.Datetime.to_string(self._now() + timedelta(hours=2)),
            'duration': 0.5,
        }))

    def test_walkin_does_not_block_time_already_passed(self):
        """An order left open since an earlier day blocks the table from now until it is
        expected to be free, not the hours that have already passed."""
        order = self._sync_order(self.table_1)
        order.date_order = self._now() - timedelta(days=1)
        self.assertTrue(self._create_booking(self.res_1, self._now() - timedelta(hours=3), hours=0.5),
                        "A time that has already passed is not occupied by the open order")
        with self.assertRaisesRegex(ValidationError, 'walk-in'):
            self._create_booking(self.res_1, self._now())
