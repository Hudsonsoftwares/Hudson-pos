# -*- coding: utf-8 -*-
# Part of Hudson. See LICENSE file for full copyright and licensing details.

from datetime import datetime, time, timedelta
import pytz
from odoo import api, fields, models, _
from odoo.exceptions import UserError, ValidationError

class PosConfig(models.Model):
    _inherit = 'pos.config'

    def _default_booking_appointment_type_id(self):
        """Pure side-effect-free search for default celebration/table booking appointment type.

        Guards against is_event_booking not being present (e.g. when the custom
        appointment module is not yet installed on the target database).
        Uses sudo() to safely evaluate cross-company records without triggering AccessError.
        """
        company = (self.company_id if self and len(self) == 1 and self.company_id else False) or self.env.company
        other_type = self.sudo().env.ref('hudson_pos_booking.appointment_type_event_other', raise_if_not_found=False)
        if other_type and other_type.exists() and (not other_type.company_id or other_type.company_id == company):
            return other_type.id
        AppType = self.env['appointment.type'].sudo()
        comp_domain = ['|', ('company_id', '=', False), ('company_id', '=', company.id)]
        has_event_booking_field = 'is_event_booking' in AppType._fields
        found = AppType.browse()
        if has_event_booking_field:
            try:
                with self.env.cr.savepoint():
                    found = AppType.search([
                        ('booking_target', '=', 'resources'),
                        ('is_event_booking', '=', True),
                        ('event_category', '=', 'other'),
                    ] + comp_domain, limit=1)
                    if not found:
                        found = AppType.search([
                            ('booking_target', '=', 'resources'),
                            ('is_event_booking', '=', True),
                            ('is_published', '=', True),
                        ] + comp_domain, limit=1)
            except Exception:
                found = AppType.browse()
        if not found:
            try:
                with self.env.cr.savepoint():
                    app_type = self.sudo().env.ref('appointment.appointment_type_table_booking', raise_if_not_found=False)
                    if app_type and app_type.exists() and (not app_type.company_id or app_type.company_id == company):
                        return app_type.id
                    found = AppType.search([
                        ('booking_target', '=', 'resources'),
                        ('name', 'ilike', 'Table Booking'),
                    ] + comp_domain, limit=1)
            except Exception:
                found = AppType.browse()
        return found.id if found else False

    def _get_or_create_default_table_booking_type(self):
        """Return default booking appointment type ID, creating 'Celebrate Your Life Events' only if missing."""
        at_id = self._default_booking_appointment_type_id()
        if at_id:
            return at_id
        company = (self.company_id if self and len(self) == 1 and self.company_id else False) or self.env.company
        tz_name = company.partner_id.tz or self.env.user.tz or self.env.context.get('tz') or 'Asia/Calcutta'
        AppType = self.env['appointment.type'].sudo()
        vals = {
            'name': 'Celebrate Your Life Events',
            'booking_target': 'resources',
            'assign_method': 'random',
            'schedule_based_on': 'website',
            'is_published': False,
            'company_id': False,
            'appointment_tz': tz_name,
        }
        if 'is_event_booking' in AppType._fields:
            vals['is_event_booking'] = True
        if 'event_category' in AppType._fields:
            vals['event_category'] = 'other'
        if 'event_emoji' in AppType._fields:
            vals['event_emoji'] = '🎉'
        safe_vals = {k: v for k, v in vals.items() if k in AppType._fields}
        app_type = AppType.create(safe_vals)
        return app_type.id

    def _get_booking_timezone_name(self):
        """Resolve timezone name for POS bookings, checking company partner TZ, appointment type TZ, and user TZ."""
        if self and len(self) == 1:
            tz_name = (
                self.company_id.partner_id.tz
                or self.booking_appointment_type_id.appointment_tz
                or self.env.user.tz
                or self.env.context.get('tz')
            )
            company = self.company_id or self.env.company
        else:
            tz_name = self.env.company.partner_id.tz or self.env.user.tz or self.env.context.get('tz')
            company = self.env.company
        if not tz_name:
            app_type = self.env['appointment.type'].sudo().search([
                ('booking_target', '=', 'resources'),
                '|', ('company_id', '=', False), ('company_id', '=', company.id),
            ], limit=1)
            tz_name = (app_type.appointment_tz if app_type else False) or 'UTC'
        return tz_name

    def _get_booking_timezone(self):
        tz_name = self._get_booking_timezone_name()
        try:
            return pytz.timezone(tz_name)
        except Exception:
            return pytz.UTC

    def _ensure_online_prepaid_payment_method(self):
        """Ensure a dedicated 'Online Prepaid' payment method is attached to this POS config."""
        for cfg in self:
            if not cfg.use_booking:
                continue
            company = cfg.company_id or self.env.company
            pm = self.env['pos.payment.method'].sudo().search([
                ('name', '=', 'Online Prepaid'),
                ('company_id', '=', company.id),
            ], limit=1)
            if not pm:
                bank_journal = self.env['account.journal'].sudo().search([
                    ('type', '=', 'bank'),
                    ('company_id', '=', company.id),
                ], limit=1)
                pm = self.env['pos.payment.method'].sudo().create({
                    'name': 'Online Prepaid',
                    'type': 'bank',
                    'company_id': company.id,
                    'journal_id': bank_journal.id if bank_journal else False,
                })
            if pm and pm not in cfg.payment_method_ids:
                cfg.sudo().write({'payment_method_ids': [(4, pm.id)]})

    def _ensure_pricelist_group(self):
        """Ensure product.group_product_pricelist is implied whenever any POS config uses pricelists."""
        if self.env.context.get('skip_pricelist_group_sync'):
            return
        if not any(cfg.use_pricelist for cfg in self):
            return
        group_pricelist = self.env.ref('product.group_product_pricelist', raise_if_not_found=False)
        group_user = self.env.ref('base.group_user', raise_if_not_found=False)
        if group_pricelist and group_user and group_pricelist not in group_user.sudo().all_implied_ids:
            group_user.sudo()._apply_group(group_pricelist)
            self.env['res.company'].sudo()._activate_or_create_pricelists()

    @api.model_create_multi
    def create(self, vals_list):
        configs = super().create(vals_list)
        preorder_preset = self.env.ref('pos_restaurant.pos_takeout_preset', raise_if_not_found=False)
        if not preorder_preset:
            preorder_preset = self.env['pos.preset'].search([('name', '=', 'Pre-Order Food')], limit=1)
        if preorder_preset:
            for cfg in configs:
                if preorder_preset not in cfg.available_preset_ids:
                    cfg.available_preset_ids = [(4, preorder_preset.id)]
        configs._ensure_online_prepaid_payment_method()
        configs._ensure_pricelist_group()
        if not self.env.context.get('skip_table_sync'):
            floors_to_sync = configs.filtered(lambda c: c.module_pos_restaurant and c.use_booking).mapped('floor_ids')
            if floors_to_sync:
                floors_to_sync.with_context(active_test=False).mapped('table_ids')._sync_appointment_resource()
        return configs

    def write(self, vals):
        sync_trigger_fields = {'floor_ids', 'module_pos_restaurant', 'use_booking', 'booking_appointment_type_id', 'active'}
        need_table_sync = bool(sync_trigger_fields.intersection(vals.keys())) and not self.env.context.get('skip_table_sync')
        old_floors = self.mapped('floor_ids') if need_table_sync else self.env['restaurant.floor']

        res = super().write(vals)
        if 'use_booking' in vals or 'payment_method_ids' in vals:
            self._ensure_online_prepaid_payment_method()
        if vals.get('use_pricelist'):
            self._ensure_pricelist_group()
        if need_table_sync:
            all_floors = old_floors | self.mapped('floor_ids')
            if all_floors:
                all_floors.with_context(active_test=False).mapped('table_ids')._sync_appointment_resource()
        return res

    def open_ui(self):
        self._ensure_online_prepaid_payment_method()
        return super().open_ui()

    use_booking = fields.Boolean(
        string='Enable Table Booking',
        default=False,
        help="Integrate appointment table bookings into the restaurant POS interface."
    )
    booking_appointment_type_id = fields.Many2one(
        'appointment.type',
        string='Table Booking Type',
        domain="[('booking_target', '=', 'resources'), '|', ('company_id', '=', False), ('company_id', '=', company_id)]",
        check_company=False,
        default=_default_booking_appointment_type_id,
        help="Appointment type used for restaurant table bookings."
    )

    @api.onchange('use_booking')
    def _onchange_use_booking(self):
        if self.use_booking and not self.booking_appointment_type_id:
            self.booking_appointment_type_id = self._get_or_create_default_table_booking_type()

    def _get_table_appointment_resources(self):
        """Return appointment.resource records mapped to this pos.config's floor tables."""
        self.ensure_one()
        tables = self.floor_ids.table_ids.filtered(lambda t: t.active and t.appointment_resource_id)
        return tables.mapped('appointment_resource_id')

    def notify_booking_update(self, booking, action="UPDATE"):
        """Broadcast bus notification to connected POS clients for floor refresh."""
        for config in self:
            if not config.use_booking:
                continue
            config._notify('BOOKING_UPDATE', {
                'action': action,
                'booking_id': booking.id,
                'booking_data': booking._get_pos_booking_data(config),
                'table_ids': booking.table_ids.ids,
            })

    def get_bookings_for_floor(self):
        """Fetch bookings for today and tomorrow for all tables in this POS configuration."""
        self.ensure_one()
        if not self.use_booking:
            return []

        resources = self._get_table_appointment_resources()
        if not resources:
            return []

        # Time range: today 00:00 to tomorrow 23:59:59 in restaurant timezone
        tz = self._get_booking_timezone()
        now_local = datetime.now(tz)
        start_local = now_local.replace(hour=0, minute=0, second=0, microsecond=0)
        end_local = (now_local + timedelta(days=1)).replace(hour=23, minute=59, second=59, microsecond=999999)

        start_utc = start_local.astimezone(pytz.UTC).replace(tzinfo=None)
        end_utc = end_local.astimezone(pytz.UTC).replace(tzinfo=None)

        bookings = self.env['appointment.booking'].search([
            ('company_id', 'in', (self.company_id.id, False)),
            ('resource_ids', 'in', resources.ids),
            ('start_datetime', '<=', end_utc),
            ('end_datetime', '>=', start_utc),
            ('state', '!=', 'cancelled'),
        ], order='start_datetime asc')

        return [b._get_pos_booking_data(self) for b in bookings]

    def _pos_client_tz(self, tz_name=None):
        """Timezone of the POS terminal (sent by the POS as ``client_tz``) so the wall
        times it shows and sends are read the same way; else the restaurant's."""
        if tz_name:
            try:
                return pytz.timezone(tz_name)
            except Exception:
                pass
        return self._get_booking_timezone()

    def _to_utc_dt(self, dt_val, tz_name=None):
        """Convert string or datetime to naive UTC datetime. Wall times are read in
        ``tz_name`` (the POS terminal's zone) when given, else the restaurant timezone."""
        if not dt_val:
            raise UserError(_("Please specify a valid start date and time for the booking."))
        if isinstance(dt_val, datetime):
            if dt_val.tzinfo:
                return dt_val.astimezone(pytz.UTC).replace(tzinfo=None)
            return dt_val

        tz = self._pos_client_tz(tz_name)

        dt_str = str(dt_val).strip()
        if dt_str.endswith('Z'):
            dt_str = dt_str[:-1]
            try:
                return datetime.fromisoformat(dt_str)
            except Exception:
                pass

        dt_str = dt_str.replace('T', ' ')
        for fmt in ('%Y-%m-%d %H:%M:%S', '%Y-%m-%d %H:%M', '%Y-%m-%d'):
            try:
                dt_naive = datetime.strptime(dt_str, fmt)
                dt_local = tz.localize(dt_naive)
                return dt_local.astimezone(pytz.UTC).replace(tzinfo=None)
            except ValueError:
                continue

        try:
            parsed = fields.Datetime.to_datetime(dt_val)
            if parsed:
                return parsed
        except Exception:
            pass

        raise UserError(_("Invalid date/time format: '%s'.") % dt_val)

    @api.model
    def pos_get_booking_availability(self, config_id, date_str, client_tz=False):
        """Open hours of every bookable table on local date ``date_str``, for the
        POS gantt to grey out unavailable times (like Odoo's gantt).

        Uses the same rules as the website booking: the availability rows of the
        booking type owning the table (else the POS booking type), minus closing
        days of that type and of the table's resource.

        :return: {table_id (str, "0" = unassigned row): [[from_hour, to_hour], ...]}
            local hour fractions between 0 and 24
        """
        config = self.browse(self._pos_booking_int(config_id, _("POS configuration")))
        if not config.exists() or not config.use_booking:
            return {}
        try:
            day = fields.Date.to_date(date_str)
        except Exception:
            raise UserError(_("Invalid date format: '%s'.") % date_str)
        if not day:
            raise UserError(_("Please provide a valid date."))
        tz = config._pos_client_tz(client_tz)
        midnight = tz.localize(datetime.combine(day, time.min))
        next_midnight = tz.localize(datetime.combine(day + timedelta(days=1), time.min))
        restaurant_tz = config._get_booking_timezone()
        # Restaurant days overlapping the terminal's day (the same day when both zones agree).
        window_start = midnight.astimezone(pytz.UTC).replace(tzinfo=None)
        window_end = next_midnight.astimezone(pytz.UTC).replace(tzinfo=None)
        first = pytz.UTC.localize(window_start).astimezone(restaurant_tz).date()
        last = pytz.UTC.localize(window_end - timedelta(seconds=1)).astimezone(restaurant_tz).date()
        restaurant_days = [first + timedelta(days=i) for i in range((last - first).days + 1)]

        def to_local_hours(utc_naive):
            local = pytz.UTC.localize(utc_naive).astimezone(tz)
            if local.date() < day:
                return 0.0
            if local.date() > day:
                return 24.0
            return local.hour + local.minute / 60.0 + local.second / 3600.0

        AppointmentType = self.env['appointment.type'].sudo()
        closing_cache = {}

        def open_hours(appointment_type, resource=None):
            spans = []
            for r_day in restaurant_days:
                day_spans = config._pos_booking_open_spans_utc(appointment_type, resource, r_day, closing_cache)
                if day_spans is None:
                    return [[0.0, 24.0]]
                spans += day_spans
            result = []
            for start, stop in sorted(spans):
                start_h, stop_h = to_local_hours(start), to_local_hours(stop)
                if stop_h <= start_h:
                    continue
                if result and start_h <= result[-1][1]:
                    result[-1][1] = max(result[-1][1], stop_h)
                else:
                    result.append([start_h, stop_h])
            return result

        default_type = config.booking_appointment_type_id
        availability = {'0': open_hours(default_type)}
        tables = config.floor_ids.table_ids.filtered('active')
        resources = tables.appointment_resource_id
        owner_types = AppointmentType.search([
            ('active', '=', True),
            ('booking_target', '=', 'resources'),
            ('resource_ids', 'in', resources.ids),
        ]) if resources else AppointmentType
        for table in tables:
            resource = table.appointment_resource_id
            owner = owner_types.filtered(lambda t: resource in t.resource_ids)[:1] if resource else AppointmentType
            availability[str(table.id)] = open_hours(owner or default_type, resource)
        return availability

    @api.model
    def _pos_booking_subtract_periods(self, spans, closed):
        """``spans`` minus the ``closed`` periods (lists of (start, stop))."""
        for c_start, c_stop in closed:
            pieces = []
            for s_start, s_stop in spans:
                if c_stop <= s_start or c_start >= s_stop:
                    pieces.append((s_start, s_stop))
                    continue
                if c_start > s_start:
                    pieces.append((s_start, c_start))
                if c_stop < s_stop:
                    pieces.append((c_stop, s_stop))
            spans = pieces
        return spans

    def _pos_booking_open_spans_utc(self, appointment_type, resource, day, closing_cache=None):
        """Bookable (start, stop) naive-UTC spans of local date ``day`` for ``resource``
        under ``appointment_type``: its opening hours minus its closing days and the
        resource's. None when the type has no opening-hour rules (always open)."""
        if not appointment_type or not hasattr(appointment_type, '_get_open_hours_utc'):
            return None
        spans = list(appointment_type._get_open_hours_utc(day))
        if hasattr(appointment_type, '_get_closing_periods'):
            cache = closing_cache if closing_cache is not None else {}
            if appointment_type.id not in cache:
                cache[appointment_type.id] = appointment_type._get_closing_periods()
            type_periods, _by_user, by_resource = cache[appointment_type.id]
            closed = list(type_periods)
            if resource:
                closed += by_resource.get(resource.id, [])
            spans = self._pos_booking_subtract_periods(spans, closed)
        return sorted(spans)

    def _pos_booking_table_type(self, table):
        """Booking type whose opening hours apply to ``table`` (its owner type, else the POS one)."""
        self.ensure_one()
        resource = table.appointment_resource_id if table else False
        if resource:
            owner = self.env['appointment.type'].sudo().search([
                ('active', '=', True),
                ('booking_target', '=', 'resources'),
                ('resource_ids', 'in', [resource.id]),
            ], limit=1)
            if owner:
                return owner
        return self.booking_appointment_type_id.sudo()

    def _pos_booking_schedule_problem(self, table, start_utc, end_utc):
        """Message when [start_utc, end_utc) is not fully inside the opening hours of
        ``table`` (closing days excluded), else False. Used for gantt moves/resizes."""
        self.ensure_one()
        appointment_type = self._pos_booking_table_type(table)
        resource = table.appointment_resource_id if table else False
        tz = self._get_booking_timezone()
        first_day = pytz.UTC.localize(start_utc).astimezone(tz).date()
        last_day = pytz.UTC.localize(end_utc - timedelta(seconds=1)).astimezone(tz).date()
        spans, cache, day = [], {}, first_day
        while day <= last_day:
            day_spans = self._pos_booking_open_spans_utc(appointment_type, resource, day, cache)
            if day_spans is None:
                return False
            spans += day_spans
            day += timedelta(days=1)
        merged = []
        for s_start, s_stop in sorted(spans):
            if merged and s_start <= merged[-1][1]:
                merged[-1][1] = max(merged[-1][1], s_stop)
            else:
                merged.append([s_start, s_stop])
        if any(m_start <= start_utc and end_utc <= m_stop for m_start, m_stop in merged):
            return False
        local = lambda dt: pytz.UTC.localize(dt).astimezone(tz).strftime('%H:%M')
        return _("%(where)s is closed between %(start)s and %(end)s (outside opening hours or on a closing day).") % {
            'where': table.display_name if table else _("The restaurant"),
            'start': local(start_utc),
            'end': local(end_utc),
        }

    @api.model
    def pos_create_closing_day(self, config_id, vals):
        """Add Closing Day from the POS booking screen.

        ``vals``: appointment_type_id, name (reason), table_ids (affected tables; empty =
        the whole booking type), start / end ("YYYY-MM-DD HH:MM:SS" restaurant time),
        confirm (save despite warnings).

        Nothing is saved while there are warnings and ``confirm`` is not set: the POS
        shows them first. Existing bookings are never cancelled, moved or deleted.
        Records are created with the user's own access rights (Appointment Manager).

        :return: {'warnings': [str], 'saved': bool, 'closing_ids': [int]}
        """
        config = self.browse(self._pos_booking_int(config_id, _("POS configuration")))
        if not config.exists() or not config.use_booking:
            raise UserError(_("Point of Sale not found or booking disabled."))
        name = (vals.get('name') or '').strip()
        if not name:
            raise UserError(_("Please enter the reason of the closing day."))
        try:
            start_utc = config._to_utc_dt(vals.get('start'), vals.get('client_tz'))
            end_utc = config._to_utc_dt(vals.get('end'), vals.get('client_tz'))
        except Exception:
            raise UserError(_("Please enter a valid start and end date/time."))
        if not start_utc or not end_utc or end_utc <= start_utc:
            raise UserError(_("The end of the closing period must be after its start."))
        AppointmentType = self.env['appointment.type'].sudo()
        raw_type = vals.get('appointment_type_id')
        type_id = self._pos_booking_int(raw_type, _("booking type"), default=0)
        appointment_type = AppointmentType.browse(type_id).exists() \
            or config.booking_appointment_type_id.sudo()
        if not appointment_type:
            raise UserError(_("Please select the booking type to close."))
        if appointment_type.company_id and appointment_type.company_id != config.company_id:
            raise UserError(_("This booking type belongs to another company."))
        table_ids = [self._pos_booking_int(t, _("table")) for t in (vals.get('table_ids') or [])]
        tables = self.env['restaurant.table'].browse(table_ids).exists()
        tables = tables.filtered(lambda t: t.floor_id in config.floor_ids)
        resources = tables.mapped('appointment_resource_id')

        closing_type = vals.get('closing_type') or ('resources' if table_ids else 'appointments')
        if closing_type not in ('appointments', 'resources', 'users'):
            raise UserError(_("Invalid closing type: '%s'.") % closing_type)

        user = self.env['res.users']
        if closing_type == 'resources':
            if not tables or not resources:
                raise UserError(_("Please select at least one bookable resource/table to close."))
        elif closing_type == 'users':
            uid = self._pos_booking_int(vals.get('user_id'), _("user"))
            user = self.env['res.users'].sudo().browse(uid).exists()
            if not user or (config.company_id and config.company_id not in user.company_ids):
                raise UserError(_("Selected user is not valid for this Point of Sale."))

        tz = config._get_booking_timezone()
        local = lambda dt: pytz.UTC.localize(dt).astimezone(tz).strftime('%d %b %H:%M')
        Closing = self.env['appointment.closing.day']
        warnings = []
        # Overlapping / duplicate closing periods
        overlap_domain = [
            ('start_datetime', '<', end_utc), ('end_datetime', '>', start_utc),
            ('company_id', 'in', [False, config.company_id.id]),
        ]
        if closing_type == 'resources':
            overlap_domain += ['|', ('resource_id', 'in', resources.ids),
                               '&', ('closing_type', '=', 'appointments'),
                               '|', ('appointment_type_ids', 'in', appointment_type.ids), ('appointment_type_ids', '=', False)]
        elif closing_type == 'users':
            overlap_domain += [('closing_type', '=', 'users'), ('user_id', '=', user.id)]
        else:
            overlap_domain += [('closing_type', '=', 'appointments'),
                               '|', ('appointment_type_ids', 'in', appointment_type.ids), ('appointment_type_ids', '=', False)]
        for other in Closing.sudo().search(overlap_domain, limit=5):
            warnings.append(_("Overlaps the closing period \"%(name)s\" (%(start)s - %(end)s).") % {
                'name': other.name, 'start': local(other.start_datetime), 'end': local(other.end_datetime)})
        # Bookings inside the period: never changed, only reported
        booking_domain = [
            ('start_datetime', '<', end_utc), ('end_datetime', '>', start_utc),
            ('state', 'in', ('confirmed', 'checked_in', 'pending_payment')),
            ('company_id', 'in', [False, config.company_id.id]),
        ]
        BookingModel = self.env['appointment.booking'].sudo()
        if closing_type == 'resources':
            booking_domain += [('resource_ids', 'in', resources.ids)]
            bookings = BookingModel.search(booking_domain, order='start_datetime')
        elif closing_type == 'users':
            if 'staff_user_id' in BookingModel._fields:
                bookings = BookingModel.search(booking_domain + [('staff_user_id', '=', user.id)], order='start_datetime')
            else:
                bookings = BookingModel.browse()
        else:
            bookings = BookingModel.search(booking_domain + [('appointment_type_id', '=', appointment_type.id)], order='start_datetime')
        if bookings:
            listed = ', '.join('%s (%s)' % (b.customer_name or b.partner_id.name or b.name, local(b.start_datetime)) for b in bookings[:5])
            more = len(bookings) - 5
            warnings.append(_("%(count)s existing booking(s) fall inside this period and will be kept as they are: %(list)s%(more)s") % {
                'count': len(bookings), 'list': listed, 'more': (_(" and %s more") % more) if more > 0 else ''})
        if warnings and not vals.get('confirm'):
            return {'warnings': warnings, 'saved': False, 'closing_ids': []}

        common = {'name': name, 'start_datetime': start_utc, 'end_datetime': end_utc, 'company_id': config.company_id.id}
        if closing_type == 'resources':
            create_vals = [dict(common, closing_type='resources', resource_id=r.id) for r in resources]
        elif closing_type == 'users':
            create_vals = [dict(common, closing_type='users', user_id=user.id)]
        else:
            create_vals = [dict(common, closing_type='appointments', appointment_type_ids=[(6, 0, appointment_type.ids)])]
        closings = Closing.create(create_vals)  # user's access rights apply
        return {'warnings': warnings, 'saved': True, 'closing_ids': closings.ids}

    @api.model
    def _pos_booking_int(self, value, label, default=None):
        """int() of a value sent by the POS, with a readable error instead of a traceback."""
        if value is None or value is False or value == '':
            if default is not None:
                return default
            raise UserError(_("Please enter a value for %s.") % label)
        try:
            return int(value)
        except (TypeError, ValueError):
            raise UserError(_("Invalid value for %(label)s: %(value)s") % {'label': label, 'value': value})

    def _pos_booking_table(self, table_id):
        """Table chosen in the POS: it must exist, be active, and belong to this POS's floors.
        Tables not yet bookable get their appointment resource (same as on create)."""
        self.ensure_one()
        table = self.env['restaurant.table'].browse(self._pos_booking_int(table_id, _("table")))
        if (
            not table.exists()
            or (hasattr(table, 'active') and not table.active)
            or not table.floor_id.active
            or table.floor_id not in self.floor_ids
        ):
            raise UserError(_("The selected table does not belong to this Point of Sale or is inactive."))
        if not table.appointment_resource_id:
            table._sync_appointment_resource()
        return table

    def _pos_match_partner_by_phone(self, customer_phone):
        """Match an existing partner by phone safely.

        Normalizes digits, skips short/partial numbers (< 7 digits, e.g. '+91'),
        prefers unique exact matches, and never attaches a partner when multiple
        candidates match (returns empty recordset so walk-in flow creates a new one).
        """
        self.ensure_one()
        phone_str = (customer_phone or '').strip()
        if not phone_str:
            return self.env['res.partner']
        Partner = self.env['res.partner'].sudo()
        BookingModel = self.env['appointment.booking'].sudo()

        def _clean_phone(phone_val):
            if hasattr(BookingModel, '_normalize_phone_digits'):
                return BookingModel._normalize_phone_digits(phone_val)
            import re
            return re.sub(r'\D+', '', str(phone_val or ''))

        target_digits = _clean_phone(phone_str)
        if len(target_digits) < 7:
            return Partner.browse()

        excluded_ids = [1]
        if self.company_id and self.company_id.partner_id:
            excluded_ids.append(self.company_id.partner_id.id)
        comp_scope = [('company_id', 'in', [False, self.company_id.id])]
        has_mobile = 'mobile' in Partner._fields

        phone_domain = [('phone', '=', phone_str)]
        if has_mobile:
            phone_domain = ['|', ('phone', '=', phone_str), ('mobile', '=', phone_str)]
        exact = Partner.search([('id', 'not in', excluded_ids)] + comp_scope + phone_domain, limit=2)
        if len(exact) == 1:
            return exact
        if len(exact) > 1:
            return Partner.browse()

        cand_domain = [('id', 'not in', excluded_ids)] + comp_scope
        if has_mobile:
            cand_domain += ['|', ('phone', '!=', False), ('mobile', '!=', False)]
        else:
            cand_domain += [('phone', '!=', False)]
        candidates = Partner.search(cand_domain, order='id desc', limit=200)

        tail = min(10, len(target_digits))
        exact_digit_matches = []
        tail_matches = []
        for cand in candidates:
            nums = [_clean_phone(cand.phone)]
            if has_mobile and cand.mobile:
                nums.append(_clean_phone(cand.mobile))
            nums = [n for n in nums if len(n) >= 7]
            if not nums:
                continue
            if any(n == target_digits for n in nums):
                exact_digit_matches.append(cand)
            elif any(len(n) >= tail and n[-tail:] == target_digits[-tail:] for n in nums):
                tail_matches.append(cand)

        if len(exact_digit_matches) == 1:
            return exact_digit_matches[0]
        if len(exact_digit_matches) > 1:
            return Partner.browse()
        if len(tail_matches) == 1:
            return tail_matches[0]
        return Partner.browse()

    def _pos_booking_partner(self, partner_id):
        """Customer picked in the POS booking dialog, or an empty recordset if it
        is missing or is the public/company partner."""
        self.ensure_one()
        Partner = self.env['res.partner'].sudo()
        try:
            partner = Partner.browse(int(partner_id)) if partner_id else Partner
        except (ValueError, TypeError):
            return Partner
        if not partner.exists() or partner.id in (1, self.company_id.partner_id.id):
            return Partner
        return partner

    CELEBRATION_FIELDS = ('celebrant_name', 'occasion_title', 'occasion_date')

    def _pos_booking_celebration_vals(self, appointment_type, vals, booking=None):
        """Apply the 'Event / Celebration Booking' rule of the booking type to POS values,
        the same rule as the website form (``_hudson_website_questions``):

        * not an event type: celebration values are ignored, so a POS save never adds
          them, and values already stored on the booking are kept untouched;
        * event type: celebration questions marked required must be filled in. On an
          update this is only enforced when the type or a celebration value changes,
          so older bookings can still be edited.

        :return: the values to use (celebration keys dropped for non-event types)
        """
        if not appointment_type or not getattr(appointment_type, 'is_event_booking', False):
            return {k: v for k, v in vals.items() if k not in self.CELEBRATION_FIELDS}
        if booking:
            type_changed = 'appointment_type_id' in vals and booking.appointment_type_id != appointment_type
            changed = any(
                field in vals and (vals[field] or False) != (
                    fields.Date.to_string(booking[field]) if field == 'occasion_date' and booking[field] else (booking[field] or False)
                )
                for field in self.CELEBRATION_FIELDS if field in booking._fields
            )
            if not type_changed and not changed:
                return vals
        if not hasattr(appointment_type, '_hudson_website_questions'):
            return vals
        missing = []
        for question in appointment_type.sudo()._hudson_website_questions().filtered('is_required'):
            role = question.question_role if 'question_role' in question._fields else False
            if getattr(question, 'is_occasion_date', False) or role == 'occasion_date':
                field = 'occasion_date'
            elif role in ('celebrant_name', 'occasion_title'):
                field = role
            else:
                continue  # e.g. the celebration type: answered by the booking type itself
            value = vals.get(field) if field in vals else (booking[field] if booking else False)
            if not (value.strip() if isinstance(value, str) else value):
                missing.append(question.name)
        if missing:
            raise UserError(_("Please fill in the required celebration details: %s") % ', '.join(missing))
        return vals

    @api.model
    def pos_create_booking(self, config_id, vals):
        """
        Create a booking directly from POS. Allows phone-only walk-ins (no email required)
        and supports choosing any resource-based Event / Celebration Appointment Type.
        """
        config = self.browse(self._pos_booking_int(config_id, _("POS configuration")))
        if not config.exists() or not config.use_booking:
            raise UserError(_("Table booking is not enabled for this Point of Sale."))

        client_request_id = (vals.get('client_request_id') or '').strip()
        if client_request_id:
            existing_booking = self.env['appointment.booking'].sudo().search([
                ('pos_config_id', '=', config.id),
                ('pos_client_request_id', '=', client_request_id),
            ], limit=1)
            if existing_booking:
                return {'appointment.booking': [existing_booking._get_pos_booking_data(config)]}

        raw_type_id = vals.get('appointment_type_id')
        if raw_type_id:
            try:
                type_id = int(raw_type_id)
            except (ValueError, TypeError):
                raise UserError(_("Invalid booking event type selected."))
            appointment_type = self.env['appointment.type'].sudo().browse(type_id)
            if (
                not appointment_type.exists()
                or appointment_type.booking_target != 'resources'
                or (appointment_type.company_id and appointment_type.company_id != config.company_id)
            ):
                raise UserError(_("Selected booking event type is not valid for this Point of Sale."))
        else:
            appointment_type = config.booking_appointment_type_id
            if not appointment_type:
                raise UserError(_("No booking appointment type configured for this Point of Sale."))

        vals = config._pos_booking_celebration_vals(appointment_type, vals)

        customer_name = (vals.get('customer_name') or '').strip() or _("Walk-in Guest")
        customer_phone = (vals.get('customer_phone') or '').strip()
        customer_email = (vals.get('customer_email') or '').strip() or False
        celebrant_name = (vals.get('celebrant_name') or '').strip() or False
        occasion_title = (vals.get('occasion_title') or '').strip() or False
        occasion_date = False
        if vals.get('occasion_date'):
            raw_occ = vals.get('occasion_date')
            try:
                occasion_date = fields.Date.to_date(raw_occ)
            except Exception:
                pass
            if not occasion_date and hasattr(self.env.get('appointment.answer'), '_parse_date_value'):
                occasion_date = self.env['appointment.answer']._parse_date_value(raw_occ)
            if not occasion_date:
                raise UserError(_("Invalid Special Day date format: '%s'. Please use YYYY-MM-DD.") % raw_occ)

        raw_party = vals.get('party_size')
        if 'party_size' in vals and raw_party is not None and raw_party is not False and raw_party != '':
            party_size = config._pos_booking_int(raw_party, _("party size"))
            if party_size <= 0:
                raise UserError(_("Party size must be greater than zero."))
        else:
            party_size = 1
        table_id = vals.get('table_id')

        # Convert given start_datetime to UTC
        start_dt_utc = config._to_utc_dt(vals.get('start_datetime'), vals.get('client_tz'))
        raw_dur = vals.get('duration') if 'duration' in vals else vals.get('duration_hours')
        if raw_dur is not None and raw_dur is not False and raw_dur != '':
            try:
                duration = float(raw_dur)
            except (TypeError, ValueError):
                raise UserError(_("Invalid booking duration: '%s'.") % raw_dur)
            if duration <= 0:
                raise UserError(_("End time must be later than start time (duration must be greater than zero)."))
        else:
            duration = float(appointment_type.appointment_duration or 1.5)
        end_dt_utc = start_dt_utc + timedelta(hours=duration)

        # Safe Partner matching (phone first for walk-ins, then email), never matching id=1 or company partner
        Partner = self.env['res.partner'].sudo()
        BookingModel = self.env['appointment.booking'].sudo()
        excluded_ids = [1]
        if config.company_id and config.company_id.partner_id:
            excluded_ids.append(config.company_id.partner_id.id)
        comp_scope = [('company_id', 'in', [False, config.company_id.id])]

        def _clean_phone(phone_val):
            if hasattr(BookingModel, '_normalize_phone_digits'):
                return BookingModel._normalize_phone_digits(phone_val)
            import re
            return re.sub(r'\D+', '', str(phone_val or ''))

        partner = config._pos_booking_partner(vals.get('partner_id'))
        if not partner and customer_phone:
            partner = config._pos_match_partner_by_phone(customer_phone)
        if not partner and customer_email:
            partner = Partner.search([
                ('id', 'not in', excluded_ids),
                ('email', '=ilike', customer_email),
            ] + comp_scope, limit=1)
        if not partner:
            partner = Partner.create({
                'name': customer_name,
                'phone': customer_phone,
                'email': customer_email,
            })

        table = config._pos_booking_table(table_id) if table_id else self.env['restaurant.table']

        all_related = table.get_merged_and_linked_tables() if table else table
        total_capacity = sum(all_related.mapped('seats')) or table.seats
        if table and total_capacity and party_size > total_capacity:
            raise UserError(_("Party size (%s) exceeds total seating capacity (%s).") % (party_size, total_capacity))

        if table and not table.appointment_resource_id:
            table._sync_appointment_resource()

        if table.appointment_resource_id and appointment_type.booking_target == 'resources':
            owner_types = self.env['appointment.type'].sudo().search([
                ('active', '=', True),
                ('booking_target', '=', 'resources'),
                ('resource_ids', 'in', [table.appointment_resource_id.id]),
            ])
            if owner_types and appointment_type not in owner_types:
                raise UserError(_(
                    "Table %s is reserved exclusively for %s and cannot be booked under %s."
                ) % (table.display_name, ', '.join(owner_types.mapped('name')), appointment_type.name))

        all_resources = all_related.mapped('appointment_resource_id')
        if all_resources:
            # Row lock resources in sorted order to prevent race conditions and deadlocks
            self.env.cr.execute(
                "UPDATE appointment_resource SET write_date = write_date WHERE id IN "
                    "(SELECT id FROM appointment_resource WHERE id IN %s ORDER BY id FOR UPDATE)",
                [tuple(sorted(all_resources.ids))]
            )
            conflict_domain = [
                ('company_id', 'in', (config.company_id.id, False)),
                ('resource_ids', 'in', all_resources.ids),
                ('start_datetime', '<', end_dt_utc),
                ('end_datetime', '>', start_dt_utc),
                '|',
                ('state', 'in', ('confirmed', 'checked_in')),
                '&', ('state', '=', 'pending_payment'), ('create_date', '>=', fields.Datetime.subtract(fields.Datetime.now(), minutes=15)),
            ]
            conflict = self.env['appointment.booking'].sudo().search(conflict_domain, limit=1)
            if conflict:
                rel_names = ', '.join(all_related.mapped('display_name'))
                tz = config._get_booking_timezone()
                c_start = conflict.start_datetime.replace(tzinfo=pytz.UTC).astimezone(tz).strftime('%Y-%m-%d %H:%M')
                c_end = conflict.end_datetime.replace(tzinfo=pytz.UTC).astimezone(tz).strftime('%H:%M')
                raise UserError(_(
                    "Double Booking Conflict! Table %s (or a table merged/linked to it) is already booked from %s to %s for %s."
                ) % (rel_names, c_start, c_end, conflict.partner_id.name or _("another guest")))

        assigned_resources = table.appointment_resource_id
        initial_state = vals.get('state') if vals.get('state') in ('confirmed', 'checked_in', 'no_show') else 'confirmed'
        booking_vals = {
            'company_id': config.company_id.id,
            'appointment_type_id': appointment_type.id,
            'partner_id': partner.id,
            'customer_name': customer_name,
            'customer_phone': customer_phone,
            'customer_email': customer_email,
            'celebrant_name': celebrant_name,
            'occasion_title': occasion_title,
            'occasion_date': occasion_date,
            'party_size': party_size,
            'start_datetime': start_dt_utc,
            'end_datetime': end_dt_utc,
            'duration': duration,
            'state': initial_state,
            'pos_config_id': config.id,
            'pos_client_request_id': client_request_id or False,
            'resource_ids': [(6, 0, assigned_resources.ids)] if assigned_resources else [(5, 0, 0)],
            'guest_details': vals.get('notes', ''),
        }
        safe_booking_vals = {k: v for k, v in booking_vals.items() if k in self.env['appointment.booking']._fields}
        booking = self.env['appointment.booking'].sudo().with_context(skip_closing_day_check=True).create(safe_booking_vals)
        config.notify_booking_update(booking, action="CREATE")
        return {'appointment.booking': [booking._get_pos_booking_data(config)]}

    @api.model
    def pos_update_booking(self, config_id, booking_id, vals):
        """Update booking status, event type, celebration fields, time, duration, table or customer details from POS."""
        config = self.browse(self._pos_booking_int(config_id, _("POS configuration")))
        if not config.exists() or not config.use_booking:
            raise UserError(_("Table booking is not enabled for this Point of Sale."))

        client_request_id = (vals.get('client_request_id') or '').strip()
        if client_request_id:
            existing_booking = self.env['appointment.booking'].sudo().search([
                ('pos_config_id', '=', config.id),
                ('pos_client_request_id', '=', client_request_id),
            ], limit=1)
            if existing_booking:
                return {'appointment.booking': [existing_booking._get_pos_booking_data(config)]}
        booking = self.env['appointment.booking'].browse(self._pos_booking_int(booking_id, _("booking")))
        if not booking.exists():
            raise UserError(_("Booking not found."))
        if booking.company_id and booking.company_id != config.company_id:
            raise UserError(_("This booking belongs to another company."))
        # Set by the gantt drag / resize: also enforce the booking state and opening hours.
        schedule_check = bool(vals.pop('schedule_check', False))
        if schedule_check and booking.state not in ('confirmed', 'checked_in', 'pending_payment'):
            raise UserError(_("Only Booked or Checked-In bookings can be moved or resized."))

        new_state = vals.get('state')
        write_vals = {}

        if 'appointment_type_id' in vals and vals['appointment_type_id']:
            try:
                type_id = int(vals['appointment_type_id'])
            except (ValueError, TypeError):
                raise UserError(_("Invalid booking event type selected."))
            new_type = self.env['appointment.type'].sudo().browse(type_id)
            if (
                not new_type.exists()
                or new_type.booking_target != 'resources'
                or (new_type.company_id and new_type.company_id != config.company_id)
            ):
                raise UserError(_("Selected booking event type is not valid for this Point of Sale."))
            write_vals['appointment_type_id'] = new_type.id

        # 1. Start datetime and duration
        start_changed = 'start_datetime' in vals and vals['start_datetime']
        duration_changed = 'duration' in vals or 'duration_hours' in vals

        start_dt_utc = booking.start_datetime
        if start_changed:
            start_dt_utc = config._to_utc_dt(vals['start_datetime'], vals.get('client_tz'))
            write_vals['start_datetime'] = start_dt_utc

        duration = booking.duration or 1.5
        if duration_changed:
            raw_dur = vals['duration'] if 'duration' in vals else vals.get('duration_hours')
            try:
                duration = float(raw_dur)
            except (TypeError, ValueError):
                raise UserError(_("Invalid booking duration: '%s'.") % raw_dur)
            if duration <= 0:
                raise UserError(_("End time must be later than start time (duration must be greater than zero)."))
            write_vals['duration'] = duration

        if start_changed or duration_changed:
            end_dt_utc = start_dt_utc + timedelta(hours=duration)
            write_vals['end_datetime'] = end_dt_utc
        else:
            end_dt_utc = booking.end_datetime

        # 2. Table update
        table = False
        if 'table_id' in vals:
            table_id = vals['table_id']
            if table_id:
                table = config._pos_booking_table(table_id)
                if not table.appointment_resource_id:
                    raise UserError(_("Table %s cannot be booked (no booking resource).") % table.display_name)
                write_vals['resource_ids'] = [(6, 0, [table.appointment_resource_id.id])]
            else:
                write_vals['resource_ids'] = [(5, 0, 0)]
        else:
            if booking.table_ids:
                table = booking.table_ids[0]

        effective_type = self.env['appointment.type'].sudo().browse(write_vals['appointment_type_id']) if 'appointment_type_id' in write_vals else booking.appointment_type_id
        vals = config._pos_booking_celebration_vals(effective_type, vals, booking=booking)
        if table and table.exists() and table.appointment_resource_id and effective_type and effective_type.booking_target == 'resources':
            owner_types = self.env['appointment.type'].sudo().search([
                ('active', '=', True),
                ('booking_target', '=', 'resources'),
                ('resource_ids', 'in', [table.appointment_resource_id.id]),
            ])
            if 'table_id' in vals and vals['table_id'] and not table.allow_website_booking and not owner_types:
                raise UserError(_("Table %s is not configured for bookings.") % table.display_name)
            if owner_types and effective_type not in owner_types:
                raise UserError(_(
                    "Table %s is reserved exclusively for %s and cannot be booked under %s."
                ) % (table.display_name, ', '.join(owner_types.mapped('name')), effective_type.name))

        if schedule_check and (start_changed or duration_changed or 'table_id' in vals):
            problem = config._pos_booking_schedule_problem(table if table and table.exists() else False, start_dt_utc, end_dt_utc)
            if problem:
                raise UserError(problem)

        # 3a. Capacity: when the party size or the table changes, the guests must fit on
        # the booking's tables (merged/linked tables count), same rule as on create.
        if 'party_size' in vals:
            parsed_party = self._pos_booking_int(vals['party_size'], _("party size"))
            if parsed_party <= 0:
                raise UserError(_("Party size must be greater than zero."))
            vals['party_size'] = parsed_party
        new_party = vals['party_size'] if 'party_size' in vals else booking.party_size
        party_changed = new_party != booking.party_size
        table_changed = 'table_id' in vals and table and table.exists() and table not in booking.table_ids
        capacity_tables = table if ('table_id' in vals and table) else booking.table_ids
        if (party_changed or table_changed) and capacity_tables:
            related = capacity_tables.get_merged_and_linked_tables()
            total_capacity = sum(related.mapped('seats'))
            if total_capacity and new_party > total_capacity:
                raise UserError(_("Party size (%s) exceeds total seating capacity (%s).") % (new_party, total_capacity))

        # 3. Double Booking Validation
        if table and table.exists() and (start_changed or duration_changed or 'table_id' in vals):
            all_related = table.get_merged_and_linked_tables()
            all_resources = all_related.mapped('appointment_resource_id')
            if all_resources:
                # Row lock resources in sorted order to prevent concurrent double-booking race condition
                self.env.cr.execute(
                    "UPDATE appointment_resource SET write_date = write_date WHERE id IN "
                    "(SELECT id FROM appointment_resource WHERE id IN %s ORDER BY id FOR UPDATE)",
                    [tuple(sorted(all_resources.ids))]
                )
                conflict_domain = [
                    ('id', '!=', booking.id),
                    ('company_id', 'in', (config.company_id.id, False)),
                    ('resource_ids', 'in', all_resources.ids),
                    ('start_datetime', '<', end_dt_utc),
                    ('end_datetime', '>', start_dt_utc),
                    '|',
                    ('state', 'in', ('confirmed', 'checked_in')),
                    '&', ('state', '=', 'pending_payment'), ('create_date', '>=', fields.Datetime.subtract(fields.Datetime.now(), minutes=15)),
                ]
                conflict = self.env['appointment.booking'].sudo().search(conflict_domain, limit=1)
                if conflict:
                    rel_names = ', '.join(all_related.mapped('display_name'))
                    tz = config._get_booking_timezone()
                    c_start = conflict.start_datetime.replace(tzinfo=pytz.UTC).astimezone(tz).strftime('%Y-%m-%d %H:%M')
                    c_end = conflict.end_datetime.replace(tzinfo=pytz.UTC).astimezone(tz).strftime('%H:%M')
                    raise UserError(_(
                        "Double Booking Conflict! Table %s (or a table merged/linked to it) is already booked from %s to %s for %s."
                    ) % (rel_names, c_start, c_end, conflict.partner_id.name or _("another guest")))

        if 'party_size' in vals:
            write_vals['party_size'] = int(vals['party_size'])
        if 'notes' in vals:
            write_vals['guest_details'] = vals['notes']
        if 'celebrant_name' in vals:
            write_vals['celebrant_name'] = (vals['celebrant_name'] or '').strip() or False
        if 'occasion_title' in vals:
            write_vals['occasion_title'] = (vals['occasion_title'] or '').strip() or False
        if 'occasion_date' in vals:
            raw_occ = vals['occasion_date']
            if raw_occ:
                parsed_occ = False
                try:
                    parsed_occ = fields.Date.to_date(raw_occ)
                except Exception:
                    pass
                if not parsed_occ and hasattr(self.env.get('appointment.answer'), '_parse_date_value'):
                    parsed_occ = self.env['appointment.answer']._parse_date_value(raw_occ)
                if not parsed_occ:
                    raise UserError(_("Invalid Special Day date format: '%s'. Please use YYYY-MM-DD.") % raw_occ)
                write_vals['occasion_date'] = parsed_occ
            else:
                write_vals['occasion_date'] = False

        # 4. Customer update (update stored booking fields; protect shared partner records)
        new_partner = config._pos_booking_partner(vals.get('partner_id'))
        if new_partner and new_partner != booking.partner_id:
            write_vals['partner_id'] = new_partner.id
            for key in ('customer_name', 'customer_phone', 'customer_email'):
                if key in vals:
                    write_vals[key] = (vals[key] or '').strip() or False
            if not write_vals.get('customer_name'):
                write_vals.pop('customer_name', None)
        elif ('customer_name' in vals and vals['customer_name']) or ('customer_phone' in vals) or ('customer_email' in vals):
            c_name = vals.get('customer_name') or booking.customer_name
            c_phone = vals.get('customer_phone') if 'customer_phone' in vals else booking.customer_phone
            c_email = ((vals.get('customer_email') or '').strip() or False) if 'customer_email' in vals else booking.customer_email

            if 'customer_name' in vals and vals['customer_name']:
                write_vals['customer_name'] = vals['customer_name']
            if 'customer_phone' in vals:
                write_vals['customer_phone'] = vals['customer_phone']
            if 'customer_email' in vals:
                write_vals['customer_email'] = c_email

            # Only write to partner if unshared partner (not system/company partner, not shared across other sales/bookings)
            if booking.partner_id and booking.partner_id.id not in (1, config.company_id.partner_id.id):
                other_bookings = self.env['appointment.booking'].search([('partner_id', '=', booking.partner_id.id), ('id', '!=', booking.id)], limit=1)
                other_sales = self.env['sale.order'].search([('partner_id', '=', booking.partner_id.id)], limit=1)
                if not other_bookings and not other_sales:
                    p_vals = {}
                    if 'customer_name' in vals and vals['customer_name']:
                        p_vals['name'] = vals['customer_name']
                    if 'customer_phone' in vals:
                        p_vals['phone'] = vals['customer_phone']
                    if 'customer_email' in vals:
                        p_vals['email'] = c_email
                    booking.partner_id.sudo().write(p_vals)
            elif not booking.partner_id and c_name:
                partner = self.env['res.partner'].sudo().create({
                    'name': c_name,
                    'phone': c_phone or '',
                    'email': c_email,
                })
                write_vals['partner_id'] = partner.id

        if write_vals:
            safe_write = {k: v for k, v in write_vals.items() if k in booking._fields}
            if safe_write:
                booking.with_context(skip_closing_day_check=True).write(safe_write)

        # Apply state transitions only after all table/capacity/conflict validations succeed
        if new_state:
            if new_state == 'checked_in':
                if hasattr(booking, 'action_check_in'):
                    booking.action_check_in()
                else:
                    booking.state = 'checked_in'
            elif new_state == 'checked_out':
                if hasattr(booking, 'action_check_out'):
                    booking.action_check_out()
                else:
                    booking.state = 'checked_out'
            elif new_state == 'no_show':
                if booking.state == 'checked_in':
                    booking.state = 'confirmed'
                if hasattr(booking, 'action_no_show'):
                    booking.action_no_show()
                else:
                    booking.state = 'no_show'
            elif new_state == 'cancelled':
                if hasattr(booking, 'action_cancel'):
                    booking.action_cancel()
                else:
                    booking.state = 'cancelled'
            elif new_state == 'confirmed':
                booking.state = 'confirmed'

        config.notify_booking_update(booking, action="UPDATE")
        return {'appointment.booking': [booking._get_pos_booking_data(config)]}

    @api.model
    def pos_release_table(self, config_id, table_id, booking_id=False):
        """Release table from POS, check out booking, and clear draft orders safely."""
        config = self.browse(self._pos_booking_int(config_id, _("POS configuration")))
        if not config.exists() or not config.use_booking:
            raise UserError(_("Table booking is not enabled for this Point of Sale."))
        table = self.env['restaurant.table'].browse(self._pos_booking_int(table_id, _("table")))
        if table.exists() and table.floor_id not in config.floor_ids:
            raise UserError(_("The selected table does not belong to this Point of Sale."))

        booking = False
        if booking_id:
            booking = self.env['appointment.booking'].browse(self._pos_booking_int(booking_id, _("booking")))
            if booking.exists() and booking.company_id and booking.company_id != config.company_id:
                raise UserError(_("This booking belongs to another company."))
            if booking.exists() and table.exists():
                if table.id not in booking.table_ids.ids and (not table.appointment_resource_id or table.appointment_resource_id not in booking.resource_ids):
                    booking = False
        if not booking and table.exists():
            # If no booking passed, only look for an actively checked_in booking on this table
            # (never auto-checkout an unrelated future confirmed booking).
            domain = [
                ('company_id', 'in', (config.company_id.id, False)),
                ('state', '=', 'checked_in'),
            ]
            if table.appointment_resource_id:
                domain.append('|')
                domain.append(('table_ids', 'in', table.id))
                domain.append(('resource_ids', 'in', table.appointment_resource_id.ids))
            else:
                domain.append(('table_ids', 'in', table.id))
            booking = self.env['appointment.booking'].search(domain, order='start_datetime desc', limit=1)

        if booking and booking.exists() and (booking.state == 'checked_in' or (booking_id and booking.state == 'confirmed')):
            booking.action_check_out()
            config.notify_booking_update(booking, action="UPDATE")

        # Cancel empty draft pos.orders on this table in current session so table is immediately freed
        session = config.current_session_id
        if session and table.exists():
            draft_orders = self.env['pos.order'].search([
                ('session_id', '=', session.id),
                ('table_id', '=', table.id),
                ('state', '=', 'draft'),
            ])
            for d_order in draft_orders:
                if not d_order.lines:
                    try:
                        d_order.write({'state': 'cancel'})
                    except Exception:
                        pass

        return {
            'success': True,
            'table_id': table_id,
            'booking_id': booking.id if booking else False,
        }

