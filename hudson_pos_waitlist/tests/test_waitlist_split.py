# -*- coding: utf-8 -*-
"""Split group (Case B): a party willing to share, seated across the free seats of several
tables other guests already use, one own POS order per table, merged later by the host.

Real POS floors and tables (pos_restaurant TestFrontendCommon):
    Main Floor   : tables 5, 4, 2 (4 seats each)
    Second Floor : tables 1, 3    (4 seats each)
"""
from odoo import Command
from odoo.tests import tagged

from odoo.addons.pos_restaurant.tests.test_frontend import TestFrontendCommon

from .test_waitlist_join import _form


@tagged('post_install', '-at_install', 'hudson_waitlist')
class TestWaitlistSplitSeating(TestFrontendCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.pos_config.write({'enable_qr_self_join': True, 'waitlist_minutes_per_party': 10})
        cls.Entry = cls.env['pos.waitlist.entry']
        cls.tables = {t.table_number: t for t in cls.pos_config.floor_ids.table_ids}
        cls.second_key = cls.Entry._floor_public_key(cls.pos_config, cls.second_floor)

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    def _guest(self, phone, party_size, share_table='share', **kw):
        entry, _c = self.Entry._join_from_qr(self.pos_config, _form(
            phone=phone, party_size=str(party_size), share_table=share_table, **kw))
        return entry

    def _data(self, entry):
        return self.Entry.with_user(self.pos_user).get_seatable_tables(self.pos_config.id, entry.id)

    def _rows(self, entry):
        return {r['table_number']: r for r in self._data(entry)['tables']}

    def _draft_order(self, table, guests=0, **vals):
        self.pos_config.current_session_id or self.pos_config.open_ui()
        return self.env['pos.order'].create({
            'table_id': table.id, 'customer_count': guests, 'company_id': self.env.company.id,
            'session_id': self.pos_config.current_session_id.id,
            'amount_paid': 0.0, 'amount_total': 0.0, 'amount_tax': 0.0, 'amount_return': 0.0,
            **vals,
        })

    def _split(self, entry, parts):
        """parts: [(table_number, guests)] in the host's order (first = main table)."""
        return self.Entry.with_user(self.pos_user).pos_seat_guest_split(
            self.pos_config.id, entry.id, 'waiting',
            [{'table_id': self.tables[n].id, 'guests': g} for n, g in parts])

    def _sync_target(self, uuid, table):
        self.pos_config.current_session_id or self.pos_config.open_ui()
        return self.env['pos.order']._get_open_order({
            'uuid': uuid, 'table_id': table.id, 'state': 'draft',
            'session_id': self.pos_config.current_session_id.id})

    def _pay(self, order):
        price = 2.5
        order.write({
            'lines': [Command.create({
                'name': f'WL/{order.id}', 'product_id': self.coca_cola_test.id, 'qty': 1,
                'price_unit': price, 'price_subtotal': price, 'price_subtotal_incl': price,
                'tax_ids': [Command.clear()],
            })],
            'amount_total': price, 'amount_tax': 0.0,
        })
        self.env['pos.make.payment'].with_context(active_id=order.id, active_ids=order.ids).create({
            'amount': order.amount_total, 'payment_method_id': self.bank_payment_method.id,
        }).check()
        self.assertIn(order.state, ('paid', 'done'))

    def _occupy_case_b(self):
        """Other guests already seated: free seats 3 at T2, 3 at T4, 2 at T5 (Main Floor);
        the Second Floor is full. Nothing seats a party of 8 together."""
        return {
            2: self._draft_order(self.tables[2], guests=1),
            4: self._draft_order(self.tables[4], guests=1),
            5: self._draft_order(self.tables[5], guests=2),
            1: self._draft_order(self.tables[1], guests=4),
            3: self._draft_order(self.tables[3], guests=4),
        }

    # ------------------------------------------------------------------
    # Suggestion
    # ------------------------------------------------------------------
    def test_split_suggested_when_nothing_seats_the_group_together(self):
        self._occupy_case_b()
        group = self._guest('9560000001', 8)
        data = self._data(group)
        self.assertEqual(data['arrangements'], [], "no table / combination seats 8 together")
        self.assertTrue(data['can_split'])
        best = data['splits'][0]
        self.assertEqual((best['table_numbers'], best['guests'], best['available']), ([2, 4, 5], [3, 3, 2], [3, 3, 2]))
        self.assertEqual((best['seats'], best['spare'], best['shared']), (8, 0, True))
        rows = self._rows(group)
        self.assertEqual({n: rows[n]['split_seats'] for n in (2, 4, 5, 1, 3)}, {2: 3, 4: 3, 5: 2, 1: 0, 3: 0})
        # The group can be seated now (split), not "never".
        self.assertLess(group._get_wait_info()['estimated_wait'], 30)

    def test_no_split_for_private_guest_or_when_the_group_fits_together(self):
        self._occupy_case_b()
        private = self._guest('9560000002', 8, share_table='private')
        data = self._data(private)
        self.assertEqual((data['can_split'], data['splits']), (False, []))
        self.assertFalse(any(r['split_seats'] for r in data['tables']))
        refused = self._split(private, [(2, 3), (4, 3), (5, 2)])
        self.assertFalse(refused['ok'])
        self.assertIn('private table', refused['message'])
        # A sharing party of 3 fits at one shared table: no split suggested (seat together).
        small = self._guest('9560000003', 3)
        data = self._data(small)
        self.assertTrue(data['arrangements'])
        self.assertEqual(data['splits'], [])
        self.assertTrue(data['can_split'], "the host may still split by hand")

    def test_allocation_spreads_the_group_evenly(self):
        self.assertEqual(self.Entry._split_allocation([4, 3, 3], 8), [3, 3, 2])
        self.assertEqual(self.Entry._split_allocation([3, 3, 2], 8), [3, 3, 2])
        self.assertEqual(self.Entry._split_allocation([4, 4], 5), [3, 2])

    # ------------------------------------------------------------------
    # Seating, own orders, the other guests untouched
    # ------------------------------------------------------------------
    def test_split_seating_own_orders_and_other_guests_untouched(self):
        others = self._occupy_case_b()
        group = self._guest('9560000004', 8, guest_name='Group Eight')
        # The host changed the order (main table 5) but kept 2 + 3 + 3.
        res = self._split(group, [(5, 2), (4, 3), (2, 3)])
        self.assertTrue(res['ok'], res['message'])
        self.assertTrue(res['split'])
        self.assertEqual([(p['table_number'], p['guests']) for p in res['split_parts']], [(5, 2), (4, 3), (2, 3)])
        uuids = [p['order_uuid'] for p in res['split_parts']]
        self.assertEqual(len(set(uuids)), 3)
        self.assertEqual((group.state, group.table_id, group.split_seating, group.shared_seating),
                         ('seated', self.tables[5], True, True))
        self.assertEqual(group.seat_ids.mapped('guests'), [2, 3, 3])
        self.assertFalse(self.tables[4].parent_id, "shared tables are never merged")

        # The POS opens one own order per part: each is linked and stays separate.
        part_orders = {}
        for part in res['split_parts']:
            table = self.env['restaurant.table'].browse(part['table_id'])
            order = self._draft_order(table, guests=part['guests'], uuid=part['order_uuid'],
                                      partner_id=group.partner_id.id)
            part_orders[part['table_number']] = order
            self.assertEqual(self._sync_target(part['order_uuid'], table), order)
        self.assertEqual(group.seat_ids.pos_order_id, self.env['pos.order'].union(*part_orders.values()))
        # Each part's order says which group / part it is (POS Orders list, shared-table rules).
        self.assertEqual(
            {n: (o.waitlist_token, o.waitlist_seating, o.waitlist_part) for n, o in part_orders.items()},
            {5: (group.token, 'split', '1/3'), 4: (group.token, 'split', '2/3'), 2: (group.token, 'split', '3/3')})
        for number, order in others.items():
            self.assertEqual(order.customer_count, {2: 1, 4: 1, 5: 2, 1: 4, 3: 4}[number], "others untouched")
            self.assertFalse(order.waitlist_seating, "the other guests' orders are not waitlist orders")
        # A walk-in's new order on table 4 still goes to the walk-in's order, never the part's.
        self.assertEqual(self._sync_target('cccccccc-0000-4000-8000-000000000001', self.tables[4]), others[4])

        # Tables are now full for anyone else willing to share.
        sharer = self._guest('9560000005', 1)
        rows = self._rows(sharer)
        for number in (2, 4, 5):
            self.assertEqual((rows[number]['occupied'], rows[number]['free_seats'], rows[number]['status']),
                             (4, 0, 'busy'))

        # Guest page: every table and the group's seats at each.
        status = group._public_status()
        self.assertEqual(status['table'], '5, 4, 2')
        self.assertEqual(status['go_to_label'], 'Your group is split across Tables 5, 4, 2.')
        self.assertIn('2 at Table 5, 3 at Table 4, 3 at Table 2', status['seats_label'])
        self.assertEqual(status['seats_detail'], 'Table 5: 2 of 4 · Table 4: 3 of 4 · Table 2: 3 of 4')
        self.assertEqual([p['guests'] for p in status['split']], [2, 3, 3])
        page = self.url_open(f'/waitlist/s/{group.sudo().access_token}').text
        self.assertIn('Your group is split across Tables 5, 4, 2.', page)

        # The POS knows these orders belong to a group (Group Orders button).
        queue = self.Entry.with_user(self.pos_user).get_pos_queue(self.pos_config.id)
        self.assertEqual(set(queue['split_order_uuids']), set(uuids))

    def test_merge_keeps_every_part_seated_until_paid(self):
        self._occupy_case_b()
        group = self._guest('9560000006', 8)
        res = self._split(group, [(2, 3), (4, 3), (5, 2)])
        orders = {p['table_number']: self._draft_order(
            self.env['restaurant.table'].browse(p['table_id']), guests=p['guests'], uuid=p['order_uuid'])
            for p in res['split_parts']}
        # Only this group's parts are offered for merging.
        info = self.Entry.with_user(self.pos_user).get_split_group(self.pos_config.id, orders[2].uuid)
        self.assertEqual([(p['table_number'], p['guests']) for p in info['parts']], [(2, 3), (4, 3), (5, 2)])
        self.assertEqual({p['order_uuid'] for p in info['parts']}, {o.uuid for o in orders.values()})
        # A walk-in order is not part of any group.
        walk_in = self.env['pos.order'].search([('table_id', '=', self.tables[4].id), ('uuid', 'not in', [orders[4].uuid])], limit=1)
        self.assertFalse(self.Entry.with_user(self.pos_user).get_split_group(self.pos_config.id, walk_in.uuid))

        # The host merges T4 and T5 into T2 (standard POS merge: guests add up, merged orders closed).
        orders[2].customer_count = 8
        (orders[4] | orders[5]).write({'state': 'cancel'})
        self.assertTrue(group._seating_active(), "the merged order is still open")
        sharer = self._guest('9560000007', 1)
        rows = self._rows(sharer)
        self.assertEqual({n: rows[n]['occupied'] for n in (2, 4, 5)}, {2: 4, 4: 4, 5: 4},
                         "each part keeps its seats at its own table after the merge")
        info = self.Entry.with_user(self.pos_user).get_split_group(self.pos_config.id, orders[2].uuid)
        self.assertEqual([p['order_state'] for p in info['parts']], ['draft', 'cancel', 'cancel'])

        # Paid: the visit is over and every part's seats are free again (others still there).
        self._pay(orders[2])
        self.assertFalse(group._seating_active())
        self.assertTrue(group._public_status()['completed'])
        rows = self._rows(sharer)
        self.assertEqual({n: rows[n]['occupied'] for n in (2, 4, 5)}, {2: 1, 4: 1, 5: 2})
        self.assertNotIn(orders[2].uuid, self.Entry.get_pos_queue(self.pos_config.id)['split_order_uuids'])

    def test_held_parts_count_before_their_orders_exist(self):
        self._occupy_case_b()
        group = self._guest('9560000008', 8)
        self.assertTrue(self._split(group, [(2, 3), (4, 3), (5, 2)])['ok'])
        rows = self._rows(self._guest('9560000009', 1))
        self.assertEqual({n: rows[n]['free_seats'] for n in (2, 4, 5)}, {2: 0, 4: 0, 5: 0})

    # ------------------------------------------------------------------
    # Refusals (server re-checks everything under the locks)
    # ------------------------------------------------------------------
    def test_split_refusals(self):
        self._occupy_case_b()
        group = self._guest('9560000010', 8)
        cases = [
            ([(2, 3), (4, 3)], 'seats 6 guests for a party of 8'),
            ([(2, 4), (4, 2), (5, 2)], 'only 3 seats free'),
            ([(2, 3), (4, 3), (1, 2)], 'no free seats'),
            ([(2, 8)], 'at least two tables'),
            ([(2, 3), (2, 3), (5, 2)], 'only once'),
            ([(2, 0), (4, 3), (5, 5)], 'at least one guest'),
        ]
        for parts, message in cases:
            res = self._split(group, parts)
            self.assertFalse(res['ok'], parts)
            self.assertIn(message, res['message'], parts)
            self.assertEqual(group.state, 'waiting')
        self.assertFalse(group.seat_ids)
        # Already seated on another terminal.
        self.assertTrue(self._split(group, [(2, 3), (4, 3), (5, 2)])['ok'])
        again = self._split(group, [(2, 3), (4, 3), (5, 2)])
        self.assertFalse(again['ok'])
        self.assertIn('already updated', again['message'])

    def test_preferred_floor_keeps_the_split_on_that_floor(self):
        # Second Floor: 2 free at T1, 3 free at T3. Main Floor: plenty of free seats but no
        # table fits 5 together and no combination is possible (every table partly used).
        self._draft_order(self.tables[1], guests=2)
        self._draft_order(self.tables[3], guests=1)
        for number in (2, 4, 5):
            self._draft_order(self.tables[number], guests=1)
        upstairs = self._guest('9560000011', 5, preferred_floor=self.second_key)
        data = self._data(upstairs)
        self.assertFalse(data['preference_relaxed'])
        self.assertEqual([s['table_numbers'] for s in data['splits']], [[1, 3]])
        rows = {r['table_number']: r for r in data['tables']}
        self.assertEqual((rows[2]['status'], rows[2]['split_seats']), ('other_floor', 0))
        refused = self._split(upstairs, [(1, 2), (2, 3)])
        self.assertFalse(refused['ok'])
        self.assertIn('Second Floor', refused['message'])
        self.assertTrue(self._split(upstairs, [(1, 2), (3, 3)])['ok'])

        # Any Floor: two Main Floor tables (3 free each), the fewest tables on one floor.
        anywhere = self._guest('9560000012', 6)
        best = self._data(anywhere)['splits'][0]
        self.assertEqual((len(best['table_ids']), best['guests'], best['floor_names']), (2, [3, 3], ['Main Floor']))
        self.assertTrue(set(best['table_numbers']) <= {2, 4, 5})

    # ------------------------------------------------------------------
    # Spare seat of a combined (merged) seating
    # ------------------------------------------------------------------
    def test_spare_seat_of_combined_tables_is_offered(self):
        """7 guests (willing to share) at tables 4 + 5 combined (8 seats, merged under 4):
        the 8th seat stays available to the next guests willing to share, while held and once
        the party's order is open, and seating there keeps the merge."""
        self._draft_order(self.tables[2], guests=4)
        self._draft_order(self.tables[1], guests=4)
        self._draft_order(self.tables[3], guests=4)
        seven = self._guest('9560000071', 7)
        res = self.Entry.with_user(self.pos_user).pos_seat_guest(
            self.pos_config.id, seven.id, 'waiting', [self.tables[4].id, self.tables[5].id])
        self.assertTrue(res['ok'], res['message'])
        self.assertEqual(self.tables[5].parent_id, self.tables[4])

        def check(entry):
            # Each merged table on its own: 4 full, 5 has the spare seat (7 = 4 + 3).
            rows = self._rows(entry)
            got = {n: (rows[n]['seats'], rows[n]['occupied'], rows[n]['free_seats'],
                       rows[n]['split_seats'], rows[n]['merged_with']) for n in (4, 5)}
            self.assertEqual(got, {4: (4, 4, 0, 0, False), 5: (4, 3, 1, 1, 4)})
            return rows

        # Held (no order yet): a party of 6 sees table 5's free seat for a split.
        six = self._guest('9560000072', 6)
        check(six)
        # The party's order is open now (7 guests on table 4).
        self._draft_order(self.tables[4], guests=7, uuid=seven.pos_order_uuid)
        check(six)
        # One guest takes that seat at table 5: a shared seating, tables 4 + 5 stay merged.
        one = self._guest('9560000073', 1)
        rows = check(one)
        self.assertEqual((rows[4]['status'], rows[5]['status']), ('busy', 'shared'))
        res = self.Entry.with_user(self.pos_user).pos_seat_guest(
            self.pos_config.id, one.id, 'waiting', self.tables[5].id)
        self.assertTrue(res['ok'], res['message'])
        self.assertTrue(res['shared'])
        self.assertFalse(res['unmerged_tables'])
        self.assertEqual(self.tables[5].parent_id, self.tables[4])
        self.assertEqual(one._table_seats(), 4)
        # Both tables full now, the guest counted at table 5.
        rows = self._rows(self._guest('9560000074', 1))
        self.assertEqual({n: rows[n]['occupied'] for n in (4, 5)}, {4: 4, 5: 4})

    def test_split_part_at_merged_table(self):
        """A split group may take the spare seat of a merged table (7 at 4 + 5 merged: 1 free
        at table 5); a full merged table is refused as a part."""
        self._draft_order(self.tables[1], guests=4)
        self._draft_order(self.tables[3], guests=4)
        seven = self._guest('9560000081', 7)
        self.assertTrue(self.Entry.with_user(self.pos_user).pos_seat_guest(
            self.pos_config.id, seven.id, 'waiting', [self.tables[4].id, self.tables[5].id])['ok'])
        three = self._guest('9560000082', 3)
        # Too many guests for table 5's single free seat.
        res = self._split(three, [(5, 2), (2, 1)])
        self.assertFalse(res['ok'])
        res = self._split(three, [(5, 1), (2, 2)])
        self.assertTrue(res['ok'], res['message'])
        self.assertEqual(self.tables[5].parent_id, self.tables[4])
        rows = self._rows(self._guest('9560000083', 1))
        self.assertEqual({n: rows[n]['occupied'] for n in (2, 4, 5)}, {2: 2, 4: 4, 5: 4})
        # Table 5 is full now: refused as a part.
        res = self._split(self._guest('9560000084', 2), [(5, 1), (2, 1)])
        self.assertFalse(res['ok'])
        # Automatic QR party limit: table 5's seats still count while merged under table 4.
        self.pos_config.waitlist_max_party_size = 0
        main_floor = sum(self.tables[n].seats for n in (2, 4, 5))
        self.assertEqual(self.pos_config._waitlist_party_size_limit(), max(main_floor, 8))

    def test_merged_tables_released_when_order_cancelled(self):
        """Combined tables 4 + 5: once the party's order is cancelled (the POS only unmerges
        after a payment on its own screen) both tables are free and separate again."""
        seven = self._guest('9560000091', 7)
        self.assertTrue(self.Entry.with_user(self.pos_user).pos_seat_guest(
            self.pos_config.id, seven.id, 'waiting', [self.tables[4].id, self.tables[5].id])['ok'])
        order = self._draft_order(self.tables[4], guests=7, uuid=seven.pos_order_uuid)
        self.assertEqual(self.tables[5].parent_id, self.tables[4])
        order.write({'state': 'cancel'})
        self.assertFalse(self.tables[5].parent_id)
        rows = self._rows(self._guest('9560000092', 2))
        self.assertEqual({n: (rows[n]['seats'], rows[n]['occupied'], rows[n]['merged_numbers'])
                          for n in (4, 5)}, {4: (4, 0, []), 5: (4, 0, [])})

    def test_split_part_paid_alone_frees_its_table(self):
        """2 at table 2 + 2 at table 4: the part at table 2 pays its own bill and leaves, its
        seats are free while the other part is still eating; the group's last order closed
        frees table 4 too."""
        self._occupy_case_b()
        group = self._guest('9560000101', 4)
        res = self._split(group, [(2, 2), (4, 2)])
        self.assertTrue(res['ok'], res['message'])
        orders = {p['table_number']: self._draft_order(self.tables[p['table_number']], guests=p['guests'],
                                                       uuid=p['order_uuid']) for p in res['split_parts']}
        free = lambda: {n: r['free_seats'] for n, r in self._rows(self._guest('9560000102', 1)).items() if n in (2, 4)}  # noqa: E731
        self.assertEqual(free(), {2: 1, 4: 1})
        self._pay(orders[2])
        self.assertEqual(free(), {2: 3, 4: 1})  # only the other guest (1) is left at table 2
        orders[4].write({'state': 'cancel'})  # group finished: nothing left at table 4
        self.assertEqual(free(), {2: 3, 4: 3})

    def test_split_part_at_merged_table_releases_the_merge(self):
        """A split part took the spare seat of tables 4 + 5 (merged for a party of 7): once
        everyone paid, table 5 is unmerged again, also when the last bill is at another table."""
        self._draft_order(self.tables[1], guests=4)
        self._draft_order(self.tables[3], guests=4)
        seven = self._guest('9560000111', 7)
        self.assertTrue(self.Entry.with_user(self.pos_user).pos_seat_guest(
            self.pos_config.id, seven.id, 'waiting', [self.tables[4].id, self.tables[5].id])['ok'])
        big = self._draft_order(self.tables[4], guests=7, uuid=seven.pos_order_uuid)
        two = self._guest('9560000112', 2)
        res = self._split(two, [(5, 1), (2, 1)])
        self.assertTrue(res['ok'], res['message'])
        parts = {p['table_number']: p for p in res['split_parts']}
        at5 = self._draft_order(self.tables[4], guests=1, uuid=parts[5]['order_uuid'])  # POS: on the main table
        at2 = self._draft_order(self.tables[2], guests=1, uuid=parts[2]['order_uuid'])
        big.write({'state': 'cancel'})
        self.assertEqual(self.tables[5].parent_id, self.tables[4])  # the split part still sits at 5
        at5.write({'state': 'cancel'})
        at2.write({'state': 'cancel'})  # last bill of the group, at table 2
        self.assertFalse(self.tables[5].parent_id)
