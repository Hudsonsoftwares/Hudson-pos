# -*- coding: utf-8 -*-
"""Waitlist entries created by guests through the QR Self Join page (and later by the POS).

Concurrency model
-----------------
Odoo runs every request in a REPEATABLE READ transaction. Each new entry takes its
queue number with an ``UPDATE`` on one ``pos_waitlist_counter`` row per POS and day.
Two simultaneous joins for the same POS therefore touch the same row: the second one
waits, then fails with a serialization error as soon as the first commits, and Odoo's
HTTP layer replays it with a fresh snapshot. On replay it sees the first entry, so a
double-click or a repeated POST recovers that entry instead of creating another one.
The partial unique index on (config, phone) for active states is the last-resort guard.
"""
import hashlib
import logging
import re
import secrets
import unicodedata
import uuid
from collections import deque
from datetime import datetime, timedelta
from math import ceil
from statistics import median

try:
    import phonenumbers
except ImportError:  # server without the library: use the copy bundled in lib/
    from odoo.addons.hudson_pos_waitlist.lib import phonenumbers
import pytz

from odoo import api, fields, models, _
from odoo.exceptions import ValidationError

_logger = logging.getLogger(__name__)

# Only a waiting guest is "on the waitlist". Seated / cancelled / no show close the visit:
# the same phone can join again later (each visit is its own entry and W-number).
ACTIVE_STATES = ('waiting',)
DONE_STATES = ('seated', 'cancelled', 'no_show')

# Host actions allowed from the POS Waitlist screen (current state -> allowed next states).
# Enforced server-side for every non-manager write, not just by the POS buttons.
STATE_TRANSITIONS = {
    'waiting': ('seated', 'cancelled', 'no_show'),
}

STATE_SELECTION = [
    ('waiting', 'Waiting'),
    ('seated', 'Seated'),
    ('cancelled', 'Cancelled'),
    ('no_show', 'No Show'),
]
# Public join form value for "no floor restriction". Real floors are posted as an opaque
# per-POS key (see ``_floor_public_key``), never as a database id.
ANY_FLOOR = 'any'
SHARE_TABLE_SELECTION = [
    ('private', 'Private table only'),
    ('share', "I'm willing to share a table"),
]
SHARE_TABLE_SHORT = {'private': 'Private table', 'share': 'Can share'}

# Table matching for a waitlist guest (see ``_match_tables``). A table with a SELECTABLE
# status seats the whole party on its own; a COMBINABLE one may be joined with other free
# tables of its floor (merged like the POS floor plan); the others are shown for information.
MATCH_OK = 'match'            # free and big enough, on an allowed floor
MATCH_SHARED = 'shared'       # in use, but enough free seats for a guest willing to share
MATCH_TOO_SMALL = 'too_small'  # free, on an allowed floor, fewer seats than the party
MATCH_BUSY = 'busy'           # open order / just given to another guest
MATCH_OTHER_FLOOR = 'other_floor'  # not on the guest's preferred floor
SELECTABLE_MATCHES = (MATCH_OK, MATCH_SHARED)
COMBINABLE_MATCHES = (MATCH_OK, MATCH_TOO_SMALL)
_MATCH_RANK = {MATCH_OK: 0, MATCH_SHARED: 0, MATCH_TOO_SMALL: 2, MATCH_BUSY: 3, MATCH_OTHER_FLOOR: 4}
# Seating arrangements suggested to the host (see ``_seating_arrangements``): at most this many,
# and the search for multi-table combinations visits at most this many candidate tables per
# floor (the queue wait estimate replays many guests, it searches less).
MAX_ARRANGEMENTS = 8
# Split seatings (a party willing to share spread over several tables) suggested to the host.
MAX_SPLIT_SUGGESTIONS = 3
COMBO_SEARCH_NODES = 4000
ESTIMATE_COMBO_SEARCH_NODES = 400
# Spare seats of a table without a seat count (treated as big enough, but never a close fit).
_UNKNOWN_FIT = 10 ** 6
SOURCE_SELECTION = [
    ('qr', 'QR Self Join'),
    ('pos', 'POS / Host'),
]

# A guest seated from the waitlist holds their table until the table's POS order reaches the
# server (from then on the standard "draft order on this table" rule applies), and at most this
# long when no order is ever opened (e.g. the guest walked away before ordering).
TABLE_HOLD_MINUTES = 30

# Recent seating pace (see ``_seating_interval``): the latest SEATING_RATE_SAMPLES gaps between
# Waiting -> Seated events of the last SEATING_RATE_WINDOW_MINUTES; fewer than
# SEATING_RATE_MIN_INTERVALS gaps = not enough data, the configured Average Waiting Time is used.
SEATING_RATE_WINDOW_MINUTES = 120
SEATING_RATE_SAMPLES = 10
SEATING_RATE_MIN_INTERVALS = 3
# Actual-wait calibration (see ``_wait_calibration``): only guests quoted at least this many
# minutes count, and estimates are stretched at most by this factor.
WAIT_CALIBRATION_MIN_QUOTE = 5
WAIT_CALIBRATION_MAX = 1.5
# Displayed ranges stop here: anything longer (or a party the tables cannot seat yet) is "30+ min".
WAIT_RANGE_CAP = 30

TOKEN_PREFIX = 'W-'
MAX_GUEST_NAME = 80
MAX_GUEST_NOTE = 300
MAX_PHONE_CHARS = 32
# Technical ceiling of an integer column, not a business rule: the real party-size limit is
# per POS (pos.config._waitlist_party_size_limit).
_INT4_MAX = 2147483647

# What a guest may type: digits, spaces, hyphens, dots, parentheses and one leading "+".
_PHONE_ALLOWED_RE = re.compile(r'^\+?[0-9\s().\-]+$')
# Country used for numbers typed without "+<country code>" when the guest's choice is
# missing: the restaurant company's country, else this one.
DEFAULT_PHONE_REGION = 'IN'
# Extra rule kept from the review for India: a 10-digit mobile starting with 6, 7, 8 or 9
# (the phone library alone also accepts Indian landline formats).
_INDIAN_MOBILE_RE = re.compile(r'^[6-9][0-9]{9}$')

# Bus events sent on the POS config channel (pos.bus.mixin._notify).
EVENT_CREATED = 'waitlist_created'
EVENT_UPDATED = 'waitlist_updated'
# Bus event for the backend Waitlist menu (sent on the POS User group channel).
EVENT_BACKEND = 'hudson_waitlist_changed'

# Fields the POS / host screens receive. Never includes access_token.
_POS_FIELDS = (
    'token', 'guest_name', 'phone', 'party_size', 'share_table',
    'source', 'state', 'join_time', 'quoted_wait', 'guest_note',
)
# Writing any of these refreshes every open POS of the entry's config.
_POS_NOTIFY_FIELDS = set(_POS_FIELDS) | {'tag_ids', 'preferred_floor_id', 'table_id', 'table_ids',
                                         'partner_id'}

# Sides used when the extra tables of one party are merged under the main table
# (restaurant.table.parent_side, the standard POS "merge tables").
_MERGE_SIDES = ('right', 'bottom', 'left', 'top')


def phone_region(region):
    """``region`` as an ISO country code the phone library knows, else ``None``."""
    region = (region or '').strip().upper() if isinstance(region, str) else ''
    return region if region in phonenumbers.SUPPORTED_REGIONS else None


def parse_phone(phone, region=None):
    """``phonenumbers.PhoneNumber`` for ``phone`` (``region`` for numbers without +code), or None."""
    try:
        return phonenumbers.parse(phone or '', phone_region(region) or DEFAULT_PHONE_REGION)
    except phonenumbers.NumberParseException:
        return None


def normalize_phone(phone, region=None):
    """Digits used to match the same guest on the same POS. Not an identity.

    The international number (country code + national number, E.164 without "+"), so every
    way of typing one number matches: "+91 98765 43210", "098765 43210" (India selected),
    "0091 9876543210" all give ``919876543210``. Falls back to the plain digits.
    """
    number = parse_phone(phone, region)
    if number and phonenumbers.is_possible_number(number):
        return phonenumbers.format_number(number, phonenumbers.PhoneNumberFormat.E164)[1:]
    digits = re.sub(r'\D', '', phone or '')
    return digits[2:] if digits.startswith('00') else digits


def is_valid_guest_name(name):
    """Letters of any script (with their accents / vowel signs) and single spaces only.

    Same rule as the join form's Unicode letter / mark regex: no digits, no punctuation or
    symbols, no leading / trailing / double spaces.
    """
    if not name or name != name.strip() or '  ' in name:
        return False
    words = name.split(' ')
    return all(word and unicodedata.category(word[0]).startswith('L')
               and all(unicodedata.category(c)[0] in 'LM' for c in word)
               for word in words)


class PosWaitlistTag(models.Model):
    _name = 'pos.waitlist.tag'
    _description = 'Waitlist Tag'
    _order = 'sequence, id'

    name = fields.Char(required=True, translate=True)
    code = fields.Char(
        copy=False,
        help="Stable value posted by the public join form. Internal IDs are never exposed. "
             "Generated from the name when left empty; renaming a tag keeps its code.")
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one(
        'res.company', string="Company", index=True,
        default=lambda self: self.env.company,
        help="Restaurant company whose Join Waitlist form offers this tag. "
             "Empty = shared by every company.")
    floor_ids = fields.Many2many(
        'restaurant.floor', string="Suggested Floors",
        help="When a guest picks this tag, suitable free tables on these floors are suggested "
             "first to the host. Only a hint: party size, availability and the guest's own floor "
             "choice always come first.")

    _code_unique = models.Constraint('unique (code)', 'Tag code must be unique.')

    @api.model
    def _company_domain(self, company):
        """Tags offered to guests / hosts of ``company``: its own tags and the shared ones."""
        return ['|', ('company_id', '=', False), ('company_id', '=', company.id)]

    @api.constrains('company_id', 'floor_ids')
    def _check_floor_company(self):
        """restaurant.floor has no company_id: a company tag may only suggest floors used by a
        POS of that company (floors not yet linked to any POS are allowed)."""
        for tag in self.sudo().filtered('company_id'):
            foreign = tag.floor_ids.filtered(
                lambda f: f.pos_config_ids and tag.company_id not in f.pos_config_ids.company_id)
            if foreign:
                raise ValidationError(_(
                    "Floor %(floor)s is not used by a Point of Sale of %(company)s.",
                    floor=foreign[0].name, company=tag.company_id.name))

    @api.model
    def _unique_code(self, name):
        base = re.sub(r'[^a-z0-9]+', '_', (name or '').lower()).strip('_')[:40] or 'tag'
        code, n = base, 1
        Tag = self.with_context(active_test=False).sudo()
        while Tag.search_count([('code', '=', code)], limit=1):
            n += 1
            code = f'{base}_{n}'
        return code

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if not vals.get('code'):
                vals['code'] = self._unique_code(vals.get('name'))
        return super().create(vals_list)

    def write(self, vals):
        if 'code' in vals and not vals['code']:
            del vals['code']  # never blank out the value the public form posts
        return super().write(vals)


class PosWaitlistLookupAttempt(models.Model):
    """One row per Find My Place lookup, used only for per-IP rate limiting.

    Stores an HMAC of the client IP (never the IP or the phone number). Rows older than
    a day are removed by the autovacuum.
    """
    _name = 'pos.waitlist.lookup.attempt'
    _description = 'Waitlist Find My Place Attempt'
    _log_access = False

    key = fields.Char(required=True, index=True)
    attempt_time = fields.Datetime(required=True, index=True, default=fields.Datetime.now)

    @api.model
    def _register_attempt(self, key, limit, window_seconds):
        """Record one attempt for ``key``; ``False`` (and nothing recorded) when over ``limit``."""
        since = fields.Datetime.now() - timedelta(seconds=window_seconds)
        Attempt = self.sudo()
        if Attempt.search_count([('key', '=', key), ('attempt_time', '>=', since)], limit=limit) >= limit:
            return False
        Attempt.create({'key': key})
        return True

    @api.autovacuum
    def _gc_lookup_attempts(self):
        self.sudo().search([('attempt_time', '<', fields.Datetime.now() - timedelta(days=1))]).unlink()


class PosWaitlistCounter(models.Model):
    """One row per POS and business day; holds the last W-number handed out.

    Rows are only ever touched with SQL in ``PosWaitlistEntry._next_queue_number``.
    """
    _name = 'pos.waitlist.counter'
    _description = 'Waitlist Queue Counter'
    _log_access = False

    config_id = fields.Many2one('pos.config', required=True, ondelete='cascade', index=True)
    day = fields.Date(required=True)
    last_number = fields.Integer(required=True, default=0)

    _config_day_unique = models.Constraint('unique (config_id, day)', 'One counter per POS and day.')


class PosWaitlistPartnerLock(models.Model):
    """One row per company and phone number (international digits), used only as a lock.

    Rows are only ever touched with SQL in ``PosWaitlistEntry._lock_customer_phone`` so that
    two simultaneous QR joins with the same number never create two customers.
    """
    _name = 'pos.waitlist.partner.lock'
    _description = 'Waitlist Customer Lock'
    _log_access = False

    company_id = fields.Many2one('res.company', required=True, ondelete='cascade')
    phone_key = fields.Char(required=True)
    hits = fields.Integer(required=True, default=0)

    _company_phone_unique = models.Constraint('unique (company_id, phone_key)',
                                              'One lock row per company and phone number.')


class PosWaitlistEntry(models.Model):
    _name = 'pos.waitlist.entry'
    _description = 'Waitlist Entry'
    _order = 'join_time, id'
    _rec_name = 'token'
    # An entry always belongs to its POS's company: never accept a POS of another company.
    _check_company_auto = True

    token = fields.Char(
        string="Queue Token", readonly=True, copy=False, index=True,
        help="Human-readable number shown to the guest and the host, e.g. W-014. "
             "Restarts at W-001 every business day for each POS.")
    sequence_number = fields.Integer(readonly=True, copy=False)
    queue_date = fields.Date(readonly=True, copy=False, index=True)

    guest_name = fields.Char(required=True)
    phone = fields.Char(required=True)
    phone_normalized = fields.Char(readonly=True, index=True)
    party_size = fields.Integer(required=True, default=2)
    preferred_floor_id = fields.Many2one(
        'restaurant.floor', string="Preferred Floor / Area", ondelete='set null', index='btree_not_null',
        help="Floor of this POS the guest asked for. Empty = Any Floor (every active floor of the POS).")
    share_table = fields.Selection(SHARE_TABLE_SELECTION, string="Table Sharing",
                                   required=True, default='private')
    tag_ids = fields.Many2many('pos.waitlist.tag', string="Tags", check_company=True)
    guest_note = fields.Text(
        string="Anything We Should Know",
        help="Free text the guest typed on the join form. Shown to the host as context when "
             "choosing a table; it never overrides party size or table availability.")
    partner_id = fields.Many2one(
        'res.partner', string="Customer", ondelete='set null', index='btree_not_null',
        check_company=True,
        help="Customer created or reused (same mobile number) when the guest joined by QR.")

    config_id = fields.Many2one('pos.config', string="Point of Sale", required=True,
                                ondelete='cascade', index=True, check_company=True)
    company_id = fields.Many2one('res.company', required=True, index=True,
                                 default=lambda self: self.env.company)
    source = fields.Selection(SOURCE_SELECTION, required=True, default='pos')
    state = fields.Selection(STATE_SELECTION, required=True, default='waiting', index=True)
    join_time = fields.Datetime(required=True, readonly=True, default=fields.Datetime.now)
    end_time = fields.Datetime(readonly=True, help="When the entry left the active queue.")
    quoted_wait = fields.Integer(
        string="Quoted Wait (min)",
        help="Estimated wait quoted to the guest when they joined, in minutes.")

    table_id = fields.Many2one(
        'restaurant.table', string="Table", readonly=True, copy=False, index='btree_not_null',
        ondelete='set null', help="Existing POS table the guest was seated at (the main table "
                                  "when several tables were combined).")
    table_ids = fields.Many2many(
        'restaurant.table', 'pos_waitlist_entry_table_rel', 'entry_id', 'table_id',
        string="Tables", readonly=True, copy=False,
        help="Every table of this guest's seating. Several tables when the party was larger "
             "than one table: they are merged under the main table like a POS table merge.")
    pos_order_id = fields.Many2one(
        'pos.order', string="POS Order", readonly=True, copy=False, ondelete='set null',
        index='btree_not_null',
        help="This guest's own POS order, opened from the waitlist. Guests sharing one table each "
             "keep their own order and pay their own bill.")
    pos_order_uuid = fields.Char(
        readonly=True, copy=False, index='btree_not_null',
        help="Technical: uuid the POS gives this guest's own order. Issued by the server when the "
             "guest is seated, so the order is never merged into another party's order on the "
             "same table (see pos.order._get_open_order).")
    shared_seating = fields.Boolean(
        string="Shared Table", readonly=True, copy=False,
        help="Seated at a table another party was already using (guest accepted to share).")
    split_seating = fields.Boolean(
        string="Split Group", readonly=True, copy=False,
        help="The party (willing to share) was split across several tables, each part with its "
             "own POS order. The host may merge those orders with the standard POS merge.")
    seat_ids = fields.One2many(
        'pos.waitlist.seat', 'entry_id', string="Split Seating", readonly=True, copy=False,
        help="Where each part of a split group sits, how many guests, and its own POS order.")

    access_token = fields.Char(
        readonly=True, copy=False, groups='point_of_sale.group_pos_manager',
        help="Random secret in the guest's Track My Waitlist link (/waitlist/s/<token>).")

    position = fields.Integer(compute='_compute_position',
                              help="Place among waiting guests of this POS (1 = next). 0 when not waiting.")
    estimated_wait_label = fields.Char(
        string="Estimated Wait", compute='_compute_estimated_wait_label',
        help="Live estimate of a waiting guest, the same range the guest and the POS see "
             "(current POS tables, party size, guests ahead, recent seating pace).")

    _access_token_unique = models.Constraint('unique (access_token)', 'Access token must be unique.')
    _token_per_day_unique = models.UniqueIndex(
        '(config_id, queue_date, sequence_number)',
        'This queue number was already used today for this Point of Sale.')
    _one_active_per_phone = models.UniqueIndex(
        "(config_id, phone_normalized) WHERE state = 'waiting'",
        'This phone number already has an active waitlist entry for this Point of Sale.')
    _party_size_positive = models.Constraint('CHECK (party_size > 0)', 'Party size must be positive.')

    @api.constrains('preferred_floor_id', 'config_id')
    def _check_preferred_floor_belongs_to_config(self):
        for entry in self.sudo():
            if entry.preferred_floor_id and entry.preferred_floor_id not in entry.config_id.floor_ids:
                raise ValidationError(_(
                    "Floor %(floor)s is not a floor of %(pos)s.",
                    floor=entry.preferred_floor_id.name, pos=entry.config_id.name))

    @api.constrains('table_id', 'table_ids', 'config_id')
    def _check_table_belongs_to_config(self):
        """The table must be on one of the entry's own POS floors.

        restaurant.table has no company_id, so check_company cannot cover it; without this a
        direct write of table_id could hold another POS's (or company's) table.
        """
        for entry in self.sudo():
            for table in entry.table_id | entry.table_ids:
                if table.floor_id not in entry.config_id.floor_ids:
                    raise ValidationError(_(
                        "Table %(table)s is not on a floor of %(pos)s.",
                        table=table.table_number, pos=entry.config_id.name))

    # ------------------------------------------------------------------
    # Queue position (never stored)
    # ------------------------------------------------------------------
    def _compute_position(self):
        waiting = self.filtered(lambda e: e.state == 'waiting' and e.id)
        (self - waiting).position = 0
        for entry in waiting:
            entry.position = self._waiting_ahead_count(entry.config_id, entry.join_time, entry.id) + 1

    def _compute_estimated_wait_label(self):
        """Backend list / form: the shared server-side estimate, one queue replay per POS."""
        waiting = self.filtered(lambda e: e.state == 'waiting' and e.id)
        (self - waiting).estimated_wait_label = False
        estimates = {config: self._queue_wait_estimates(config) for config in waiting.config_id}
        for entry in waiting:
            entry.estimated_wait_label = entry._get_wait_info(estimates[entry.config_id])['estimated_wait_label']

    @api.model
    def _waiting_ahead_count(self, config, join_time=None, entry_id=None):
        """Waiting entries of ``config`` queued before (join_time, entry_id); all of them without join_time."""
        domain = [('config_id', '=', config.id), ('state', '=', 'waiting')]
        if join_time:
            domain += ['|', ('join_time', '<', join_time),
                       '&', ('join_time', '=', join_time), ('id', '<', entry_id or 0)]
        return self.sudo().search_count(domain)

    # ------------------------------------------------------------------
    # Estimated wait: capacity-aware queue simulation (never position x average)
    # ------------------------------------------------------------------
    @api.model
    def _seating_interval(self, config, now=None):
        """``(minutes, observed)``: how often this restaurant currently seats a waiting party.

        Measured from the latest Waiting -> Seated events of this POS (``end_time`` of seated
        entries) inside a rolling window, as the MEDIAN gap between consecutive seatings, so
        one unusually fast (a burst into free tables) or slow seating cannot distort it. When
        the restaurant has been idle longer than that, the still-open gap counts as one more
        sample. The measure is blended with the configured Average Waiting Time in proportion
        to the number of gaps, so a few seatings never fully replace the baseline. Without
        enough recent seatings the configured Average Waiting Time is the pace (fallback /
        baseline). How long guests actually waited is used by ``_wait_calibration``.
        """
        baseline = float(max(config.sudo().waitlist_minutes_per_party or 0, 1))
        now = now or fields.Datetime.now()
        seated = self.sudo().search_read([
            ('config_id', '=', config.id), ('state', '=', 'seated'),
            ('end_time', '>=', now - timedelta(minutes=SEATING_RATE_WINDOW_MINUTES)),
        ], ['end_time'], order='end_time desc, id desc', limit=SEATING_RATE_SAMPLES + 1)
        times = sorted(r['end_time'] for r in seated)
        gaps = [(b - a).total_seconds() / 60 for a, b in zip(times, times[1:])]
        if len(gaps) < SEATING_RATE_MIN_INTERVALS:
            return baseline, False
        interval = median(gaps)
        open_gap = (now - times[-1]).total_seconds() / 60
        if open_gap > interval:
            interval = median(gaps + [open_gap])
        weight = min(len(gaps) / SEATING_RATE_SAMPLES, 1.0)
        return max(weight * interval + (1 - weight) * baseline, 1.0), True

    @api.model
    def _wait_calibration(self, config, now=None):
        """Factor >= 1 applied to non-zero estimates, from how long guests ACTUALLY waited.

        Recent seated guests of the rolling window that were quoted a real wait
        (``quoted_wait`` >= WAIT_CALIBRATION_MIN_QUOTE): their actual wait is
        ``end_time - join_time`` (Waiting -> Seated). When the median actual / quoted ratio
        shows the restaurant runs slower than estimated, later estimates are stretched by it
        (capped at WAIT_CALIBRATION_MAX). Never below 1: a faster-than-quoted evening never
        shortens a guest's estimate (conservative). 1.0 without enough data.
        """
        now = now or fields.Datetime.now()
        seated = self.sudo().search_read([
            ('config_id', '=', config.id), ('state', '=', 'seated'),
            ('end_time', '>=', now - timedelta(minutes=SEATING_RATE_WINDOW_MINUTES)),
            ('quoted_wait', '>=', WAIT_CALIBRATION_MIN_QUOTE),
        ], ['join_time', 'end_time', 'quoted_wait'], order='end_time desc, id desc',
            limit=SEATING_RATE_SAMPLES)
        ratios = [max((r['end_time'] - r['join_time']).total_seconds() / 60, 0) / r['quoted_wait']
                  for r in seated if r['join_time'] and r['end_time']]
        if len(ratios) < SEATING_RATE_MIN_INTERVALS:
            return 1.0
        return min(max(median(ratios), 1.0), WAIT_CALIBRATION_MAX)

    @api.model
    def _queue_wait_estimates(self, config, extra_party=None):
        """``{entry_id: minutes or None}`` for every waiting guest of ``config``, in one pass.

        ``extra_party`` (``{'size', 'share', 'floor_id'}``) is a guest about to join, returned
        under the key ``'new'`` (used for the quote at join time).

        The queue is replayed against the POS's own table state; nothing is stored:

        * tables and their availability come from ``_seatable_tables`` / ``_table_occupancy``,
          i.e. the standard POS rule (a draft order on the table) plus the waitlist hold. A
          table released by the normal POS payment flow is simply free here;
        * guests are served in queue order. Each takes, as soon as possible, the snuggest free
          table big enough for the party, else (if they accept) a busy table with enough free
          seats, else a group of free tables of one floor (combined seating, as the host
          would merge them). A guest who cannot be seated yet does not block the next guests,
          as a host seats a smaller party at a table too small for a big one;
        * the preferred floor is honoured only when that floor can hold the party at all;
        * busy tables free up one at a time, the longest-occupied first, every
          ``_seating_interval`` minutes (measured pace, else the Average Waiting Time). A
          table taken during the replay is released again later;
        * when recent guests actually waited longer than quoted, real waits are stretched by
          ``_wait_calibration`` (never shortened).

        So free and suitable tables, party size, the guests still ahead, and the current
        seating pace all shape each guest's estimate, and every change (join, cancel, seat,
        a POS order opened or paid) changes it on the next read. ``None`` = this POS's tables
        can never seat the party (the host decides). A POS without a floor plan has no table
        state to read: the measured pace per guest ahead, else the flat Average Waiting Time.
        """
        config = config.sudo()
        now = fields.Datetime.now()
        waiting = self.sudo().search([('config_id', '=', config.id), ('state', '=', 'waiting')])
        parties = [{'key': e.id, 'size': max(e.party_size, 1), 'share': e.share_table == 'share',
                    'floor_id': e.preferred_floor_id.id} for e in waiting]
        if extra_party:
            parties.append(dict(extra_party, key='new', size=max(int(extra_party.get('size') or 1), 1)))
        if not parties:
            return {}
        interval, observed = self._seating_interval(config, now)
        factor = self._wait_calibration(config, now)
        tables = self._seatable_tables(config)
        if not tables:
            return {p['key']: (interval * (index + 1) if observed else interval) * factor
                    for index, p in enumerate(parties)}

        occupancy = self._table_occupancy(tables)
        groups, _roots = self._merged_tables(tables)
        rows, pool = {}, {}
        for table in tables:
            seats = self._group_seats(table, groups.get(table.id) or table.browse())
            busy = occupancy.get(table.id)
            guests = busy['guests'] if busy else 0
            row = {
                'id': table.id, 'table_number': table.table_number, 'seats': seats,
                'floor_id': table.floor_id.id, 'floor_name': table.floor_id.name,
                'floor_sequence': table.floor_id.sequence, 'status': MATCH_OK,
                # Seats a guest willing to share can still take at this busy table.
                'share_seats': (max(seats - guests, 0)
                                if busy and seats and guests and not busy.get('exclusive') else 0),
            }
            rows[table.id] = row
            if not busy:
                pool[table.id] = row
        releases = deque(sorted(occupancy, key=lambda tid: (occupancy[tid]['since'] or now, tid)))

        floor_capacity = {}
        for row in rows.values():
            cap = floor_capacity.setdefault(row['floor_id'], {'total': 0, 'unlimited': False})
            cap['total'] += row['seats']
            cap['unlimited'] |= not row['seats']
        estimates, pending = {}, []
        for party in parties:
            floors = {f for f, cap in floor_capacity.items() if cap['unlimited'] or cap['total'] >= party['size']}
            if party['floor_id'] in floors:
                floors = {party['floor_id']}
            party['floors'] = floors
            if floors:
                pending.append(party)
            else:
                estimates[party['key']] = None

        def pick(party):
            """``(table_ids, shared)`` the party can have right now, else ``None``."""
            size, floors = party['size'], party['floors']
            singles = [r for r in pool.values()
                       if r['floor_id'] in floors and (not r['seats'] or r['seats'] >= size)]
            if singles:
                best = min(singles, key=lambda r: (r['seats'] or _INT4_MAX, r['table_number'] or 0, r['id']))
                return [best['id']], False
            if party['share']:
                shared = [r for r in rows.values()
                          if r['id'] not in pool and r['floor_id'] in floors and r['share_seats'] >= size]
                if shared:
                    best = min(shared, key=lambda r: (r['share_seats'], r['table_number'] or 0, r['id']))
                    return [best['id']], True
            combos = self._table_combinations([r for r in pool.values() if r['floor_id'] in floors], size,
                                              max_nodes=ESTIMATE_COMBO_SEARCH_NODES)
            if combos:
                best = min(combos, key=lambda c: (c['seats'], len(c['table_ids']), c['floor_sequence']))
                return best['table_ids'], False
            if party['share'] and size >= 2:
                # Last resort for a party willing to share: split across the free seats of
                # several tables (free tables and seats left at shared ones), largest first.
                candidates = sorted(
                    ([r['id'], r['seats'] if r['id'] in pool else r['share_seats']]
                     for r in rows.values() if r['floor_id'] in floors and r['seats']),
                    key=lambda c: (-c[1], rows[c[0]]['table_number'] or 0, c[0]))
                chosen, total = [], 0
                for table_id, seats in candidates:
                    if seats <= 0:
                        continue
                    chosen.append((table_id, seats))
                    total += seats
                    if total >= size:
                        break
                if total >= size and len(chosen) > 1:
                    guests = self._split_allocation([s for _t, s in chosen], size)
                    return [t for t, _s in chosen], dict(zip((t for t, _s in chosen), guests))
            return None

        def seat_everyone_possible(minute):
            for party in list(pending):
                choice = pick(party)
                if not choice:
                    continue
                table_ids, shared = choice
                estimates[party['key']] = minute
                pending.remove(party)
                if isinstance(shared, dict):
                    # Split group: each part takes its guests' seats at its table.
                    for table_id, guests in shared.items():
                        row = rows[table_id]
                        if table_id in pool:
                            del pool[table_id]
                            releases.append(table_id)
                            row['share_seats'] = max(row['seats'] - guests, 0)
                        else:
                            row['share_seats'] -= guests
                    continue
                for table_id in table_ids:
                    row = rows[table_id]
                    if shared:
                        row['share_seats'] -= party['size']
                        continue
                    del pool[table_id]
                    releases.append(table_id)  # this party will leave too, after the others
                    row['share_seats'] = (max(row['seats'] - party['size'], 0)
                                          if party['share'] and len(table_ids) == 1 else 0)

        seat_everyone_possible(0.0)
        step, max_steps = 0, (len(rows) + 1) * (len(parties) + 1)
        while pending and releases and step < max_steps:
            step += 1
            released = rows[releases.popleft()]
            released['share_seats'] = 0
            pool[released['id']] = released
            seat_everyone_possible(step * interval)
        for party in pending:
            estimates[party['key']] = None
        # Recent guests waited longer than they were quoted: stretch every real wait (never shorten).
        return {key: (minutes * factor if minutes else minutes) for key, minutes in estimates.items()}

    @api.model
    def _wait_range(self, minutes):
        """``(low, high)`` minutes shown to people instead of a falsely exact value.

        Coarse, conservative bands: 0-5, 5-10, 10-15, 15-20, 20-30, then ``(30, None)`` =
        "30+ min". ``None`` (no table / combination of this POS can seat the party in the
        replay) is "30+ min" too: never a falsely short or falsely exact number.
        """
        if minutes is None or minutes >= WAIT_RANGE_CAP:
            return WAIT_RANGE_CAP, None
        if minutes >= 20:
            return 20, WAIT_RANGE_CAP
        low = int(minutes // 5) * 5
        return low, low + 5

    @api.model
    def _wait_label(self, minutes):
        low, high = self._wait_range(minutes)
        if high is None:
            return _("%s+ min", low)
        return _("~%(low)s–%(high)s min", low=low, high=high)

    @api.model
    def _wait_info(self, minutes):
        """Estimate fields shared by the POS payload, the guest status page and the backend."""
        low, high = self._wait_range(minutes)
        return {
            # Internal value (quoted_wait, sorting); people only ever see the range label.
            'estimated_wait': ceil(minutes) if minutes is not None else WAIT_RANGE_CAP,
            'estimated_wait_min': low,
            'estimated_wait_max': high or False,
            'estimated_wait_label': self._wait_label(minutes),
        }

    def _get_estimated_wait(self):
        """This waiting guest's estimate in minutes (0 when not waiting / unknown)."""
        return self._get_wait_info()['estimated_wait']

    def _get_wait_info(self, estimates=None):
        """``_wait_info`` of this entry; ``estimates`` = a precomputed ``_queue_wait_estimates``."""
        self.ensure_one()
        if self.state != 'waiting':
            return {'estimated_wait': 0, 'estimated_wait_min': False,
                    'estimated_wait_max': False, 'estimated_wait_label': ''}
        if estimates is None:
            estimates = self._queue_wait_estimates(self.config_id)
        return self._wait_info(estimates.get(self.id))

    # ------------------------------------------------------------------
    # Numbering
    # ------------------------------------------------------------------
    @api.model
    def _business_tz_name(self, config):
        """Timezone of the restaurant, identical for every caller.

        Never the current user's: a guest (public user) and a host (POS user) joining at the
        same moment must land on the same business day, or both would get W-001.
        Company address tz, else the main administrator's tz, else UTC.
        """
        admin = self.env.ref('base.user_admin', raise_if_not_found=False)
        return (config.sudo().company_id.partner_id.tz
                or (admin and admin.sudo().tz)
                or 'UTC')

    @api.model
    def _business_day(self, config):
        tz_name = self._business_tz_name(config)
        try:
            tz = pytz.timezone(tz_name)
        except pytz.UnknownTimeZoneError:
            tz = pytz.utc
        return pytz.utc.localize(datetime.utcnow()).astimezone(tz).date()

    @api.model
    def _next_queue_number(self, config, day):
        """Atomically take the next number for ``config`` on ``day``.

        The UPDATE is also the per-POS lock described in the module docstring.
        """
        cr = self.env.cr
        self.env['pos.waitlist.counter'].flush_model()
        cr.execute("""
            INSERT INTO pos_waitlist_counter (config_id, day, last_number)
            VALUES (%s, %s, 0)
            ON CONFLICT (config_id, day) DO NOTHING
        """, (config.id, day))
        cr.execute("""
            UPDATE pos_waitlist_counter
               SET last_number = last_number + 1
             WHERE config_id = %s AND day = %s
         RETURNING last_number
        """, (config.id, day))
        number = cr.fetchone()[0]
        self.env['pos.waitlist.counter'].invalidate_model()
        return number

    @api.model
    def _format_token(self, number):
        return f"{TOKEN_PREFIX}{number:03d}"

    @api.model
    def _generate_access_token(self):
        return secrets.token_urlsafe(32)

    # ------------------------------------------------------------------
    # CRUD
    # ------------------------------------------------------------------
    @api.model_create_multi
    def create(self, vals_list):
        Config = self.env['pos.config'].sudo()
        for vals in vals_list:
            config = Config.browse(vals['config_id'])
            # Always the POS's company: a caller-supplied company_id cannot move the entry
            # out of the company whose record rules protect it.
            vals['company_id'] = config.company_id.id
            if vals.get('phone'):
                vals['phone_normalized'] = normalize_phone(vals['phone'], self._phone_region(config))
            if not vals.get('access_token'):
                vals['access_token'] = self._generate_access_token()
            if not vals.get('token'):
                day = self._business_day(config)
                number = self._next_queue_number(config, day)
                vals.update(queue_date=day, sequence_number=number, token=self._format_token(number))
        entries = super().create(vals_list)
        entries._notify_pos(EVENT_CREATED)
        return entries

    def write(self, vals):
        if 'state' in vals:
            self._check_state_transition(vals['state'])
        if 'phone' in vals:
            vals['phone_normalized'] = normalize_phone(vals['phone'], self._phone_region(self.config_id[:1]))
        if vals.get('state') in DONE_STATES and 'end_time' not in vals:
            vals['end_time'] = fields.Datetime.now()
        elif vals.get('state') in ACTIVE_STATES:
            vals['end_time'] = False
        if 'state' in vals and vals['state'] != 'seated':
            for entry in self.sudo().filtered(
                lambda e: e.state == 'seated' and not e.split_seating and e.table_id and len(e.table_ids) > 1
            ):
                if not entry._seating_order():
                    extras = (entry.table_ids - entry.table_id).filtered(
                        lambda t: t.parent_id == entry.table_id
                    )
                    for extra in extras:
                        extra.set_parent_id(None, None, entry.config_id.id)
        res = super().write(vals)
        if set(vals) & _POS_NOTIFY_FIELDS:
            # Positions of the other waiting guests change too: the POS reloads the queue.
            self._notify_pos(EVENT_UPDATED)
        return res

    # ------------------------------------------------------------------
    # QR Self Join
    # ------------------------------------------------------------------
    @api.model
    def _phone_region(self, config):
        """Default country for numbers typed without +code: the restaurant's company country."""
        code = config.sudo().company_id.country_id.code if config else False
        return phone_region(code) or DEFAULT_PHONE_REGION

    @api.model
    def _public_phone_countries(self):
        """``[(iso_code, label)]`` for the join form's country picker: every country with a
        calling code the phone library knows. Codes only, never database ids."""
        countries = self.env['res.country'].sudo().search([('phone_code', '!=', 0)])
        options = []
        for country in countries.sorted(lambda c: c.name or ''):
            code = phone_region(country.code)
            if code:
                flag = ''.join(chr(0x1F1E6 + ord(ch) - ord('A')) for ch in code)
                options.append((code, f'{flag} +{country.phone_code} {country.name}'))
        return options

    @api.model
    def _waitlist_floors(self, config):
        """Floors a guest of ``config`` may prefer: the POS's active floors with a seatable table."""
        tables = self._seatable_tables(config)
        return tables.floor_id.sorted(lambda f: (f.sequence, f.id))

    @api.model
    def _floor_public_key(self, config, floor):
        """Opaque value the public join form posts for ``floor``.

        Derived from the secret POS token, so it reveals no database id and is only valid
        for this POS: a key copied from another restaurant's form matches nothing here.
        """
        raw = f"{config.sudo().waitlist_token or ''}:{floor.id}".encode()
        return 'f' + hashlib.sha256(raw).hexdigest()[:16]

    @api.model
    def _public_floor_options(self, config):
        """``[(key, label)]`` for the join form: Any Floor first, then the POS floors."""
        floors = self._waitlist_floors(config)
        return [(ANY_FLOOR, _("Any Floor"))] + [(self._floor_public_key(config, f), f.name) for f in floors]

    @api.model
    def _floor_from_public_key(self, config, key):
        """``(floor, ok)``: the floor of ``config`` behind ``key``; empty floor for Any Floor."""
        Floor = self.env['restaurant.floor']
        if not key or key == ANY_FLOOR:
            return Floor, True
        for floor in self._waitlist_floors(config):
            if self._floor_public_key(config, floor) == key:
                return floor, True
        return Floor, False

    @api.model
    def _validate_join_values(self, values, config=None):
        """Clean and validate raw form values. Returns a dict ready for ``create``.

        Raises ValidationError with a guest-facing message. Nothing from the browser is
        trusted: selection values and tags are checked against server-side lists, and the
        preferred floor must be one of ``config``'s own floors (posted as an opaque key).
        """
        errors = []
        guest_name, name_error = self._clean_guest_name(values.get('guest_name'))
        if name_error:
            errors.append(name_error)

        phone, phone_error = self._clean_phone(values.get('phone'), values.get('phone_country'), config)
        if phone_error:
            errors.append(phone_error)

        raw_size = values.get('party_size')
        raw_size = str(raw_size).strip() if raw_size is not None else ''
        party_size = int(raw_size) if raw_size.isdigit() and len(raw_size) <= 10 else 0
        limit = config.sudo()._waitlist_party_size_limit() if config else 0
        if not 1 <= party_size <= (limit or _INT4_MAX):
            if limit:
                errors.append(_("Party size must be a whole number between 1 and %s. "
                                "For a larger group, please speak with the host.", limit))
            else:
                errors.append(_("Party size must be a whole number of at least 1."))

        raw_note = values.get('guest_note')
        guest_note = raw_note if isinstance(raw_note, str) else ''
        # Printable text only, one line break at most between lines.
        guest_note = '\n'.join(
            ' '.join(''.join(c for c in line if c.isprintable() or c.isspace()).split())
            for line in guest_note.splitlines())
        guest_note = re.sub(r'\n{2,}', '\n', guest_note).strip()
        if len(guest_note) > MAX_GUEST_NOTE:
            errors.append(_("Please keep your note under %s characters.", MAX_GUEST_NOTE))

        floor_key = values.get('preferred_floor') or ANY_FLOOR
        floor = self.env['restaurant.floor']
        if not isinstance(floor_key, str):
            errors.append(_("Please choose a valid floor."))
        elif floor_key != ANY_FLOOR:
            floor, ok = self._floor_from_public_key(config, floor_key) if config else (floor, False)
            if not ok:
                errors.append(_("Please choose a valid floor."))

        share_table = values.get('share_table') or 'private'
        if share_table not in dict(SHARE_TABLE_SELECTION):
            errors.append(_("Please choose a valid table sharing option."))

        tag_codes = values.get('tags') or []
        if isinstance(tag_codes, str):
            tag_codes = [tag_codes]
        tag_codes = {c for c in tag_codes if isinstance(c, str) and c}
        Tag = self.env['pos.waitlist.tag']
        tag_domain = [('code', 'in', list(tag_codes))]
        if config:
            # Only tags offered by this restaurant's company (or shared): another company's
            # tag code posted by hand is refused like an unknown one.
            tag_domain += Tag._company_domain(config.sudo().company_id)
        tags = Tag.sudo().search(tag_domain) if tag_codes else Tag
        if len(tags) != len(tag_codes):
            errors.append(_("Please choose valid options."))

        if errors:
            raise ValidationError('\n'.join(errors))
        return {
            'guest_name': guest_name,
            'phone': phone,
            'party_size': party_size,
            'preferred_floor_id': floor.id or False,
            'share_table': share_table,
            'tag_ids': [fields.Command.set(tags.ids)],
            'guest_note': guest_note or False,
        }

    @api.model
    def _clean_guest_name(self, raw_name):
        """``(name, error)``: letters and single spaces only, or a guest-facing error."""
        name = ' '.join(str(raw_name or '').split())
        if not name:
            return name, _("Please enter your name.")
        if len(name) > MAX_GUEST_NAME:
            return name, _("Name is too long.")
        if not is_valid_guest_name(name):
            return name, _("Please enter a name using letters and spaces only.")
        return name, None

    @api.model
    def _clean_phone(self, raw_phone, country_code=None, config=None):
        """``(phone, error)``: the number in international format ("+91 98765 43210") and a
        guest-facing error or ``None``.

        Shared by the join form and Find My Place so both accept exactly the same numbers.
        Any country: ``country_code`` (ISO code from the form's country picker, else the
        restaurant's country) is used for numbers typed without "+<code>", and the number
        must be valid for its country (phone library rules). Indian numbers must also be a
        10-digit mobile starting with 6, 7, 8 or 9.
        """
        phone = ' '.join(str(raw_phone or '').split())
        if country_code and not phone_region(country_code):
            return phone, _("Please choose a valid country.")
        if not phone:
            return phone, _("Please enter your phone number.")
        region = phone_region(country_code) or self._phone_region(config)
        number = parse_phone(phone, region) if _PHONE_ALLOWED_RE.match(phone) else None
        if len(phone) > MAX_PHONE_CHARS or not number or not phonenumbers.is_valid_number(number):
            return phone, _("Please enter a valid phone number for the selected country.")
        if (phonenumbers.region_code_for_number(number) == 'IN'
                and not _INDIAN_MOBILE_RE.match(str(number.national_number))):
            return phone, _("Please enter a valid 10-digit Indian mobile number starting with 6, 7, 8 or 9.")
        return phonenumbers.format_number(number, phonenumbers.PhoneNumberFormat.INTERNATIONAL), None

    @api.model
    def _find_my_place(self, config, raw_phone, country_code=None):
        """Find My Place: this phone's waiting entry at ``config``.

        Only a waiting guest is tracked: tracking ends at Seated, so seated (and cancelled /
        no show) visits are never returned. ``config`` comes from the QR token, never
        from the browser. Never creates anything. Raises ValidationError for an invalid phone;
        returns an empty recordset when not found.
        """
        config.ensure_one()
        phone, error = self._clean_phone(raw_phone, country_code, config)
        if error:
            raise ValidationError(error)
        return self._find_active_entry(config, normalize_phone(phone))

    @api.model
    def _find_active_entry(self, config, phone_normalized):
        return self.sudo().search([
            ('config_id', '=', config.id),
            ('phone_normalized', '=', phone_normalized),
            ('state', 'in', ACTIVE_STATES),
        ], limit=1)

    @api.model
    def _join_from_qr(self, config, values):
        """Create (or recover) the guest's active entry for ``config``.

        ``config`` comes from the QR token, never from the browser.
        Returns ``(entry, created)``.
        """
        config.ensure_one()
        clean = self._validate_join_values(values, config)
        existing = self._find_active_entry(config, normalize_phone(clean['phone']))
        if existing:
            if not existing.partner_id:
                existing.partner_id = self._qr_customer(config, existing.guest_name, existing.phone)
            return existing, False
        clean.update({
            'config_id': config.id,
            'company_id': config.company_id.id,
            'source': 'qr',
            'state': 'waiting',
            'join_time': fields.Datetime.now(),
            # What this guest is told when joining: their own place in the current queue.
            'quoted_wait': self._wait_info(self._queue_wait_estimates(config, extra_party={
                'size': clean['party_size'], 'share': clean['share_table'] == 'share',
                'floor_id': clean['preferred_floor_id']}).get('new'))['estimated_wait'],
            'partner_id': self._qr_customer(config, clean['guest_name'], clean['phone']).id,
        })
        entry = self.sudo().with_company(config.company_id).create(clean)
        return entry, True

    @api.model
    def _qr_customer(self, config, guest_name, phone):
        """The ``res.partner`` of this QR guest: an existing customer with the same phone
        number, else a new one.

        A customer's phone matches whether it was recorded with its country code
        ("+91 98765 43210", "0091...") or nationally ("98765 43210", "098765 43210").
        Only customers visible to the POS's company are reused; a new one belongs to that
        company (one customer per mobile number and company). An existing customer is never
        renamed. Runs as superuser: the guest is anonymous and never sees the partner.
        """
        Partner = self.env['res.partner'].sudo().with_company(config.company_id)
        number = parse_phone(phone, self._phone_region(config))
        if not number or not phonenumbers.is_valid_number(number):
            return Partner.browse()
        international = phonenumbers.format_number(number, phonenumbers.PhoneNumberFormat.E164)[1:]
        # Before looking: a concurrent join of this number waits here, then sees our customer.
        self._lock_customer_phone(config.company_id, international)
        # A phone saved without country code is read as the restaurant's own country.
        same_country = phonenumbers.region_code_for_number(number) == self._phone_region(config)
        national = str(number.national_number) if same_country else international
        Partner.flush_model(['phone', 'active', 'company_id'])
        self.env.cr.execute(r"""
            SELECT id FROM res_partner
             WHERE active
               AND phone IS NOT NULL
               AND (company_id IS NULL OR company_id = %s)
               AND regexp_replace(phone, '\D', '', 'g') IN (%s, '00' || %s, %s, '0' || %s)
             ORDER BY id
             LIMIT 1
        """, (config.company_id.id, international, international, national, national))
        row = self.env.cr.fetchone()
        if row:
            return Partner.browse(row[0])
        # Created in the POS's company: the per-company lock above then covers every customer
        # this join could create. A shared (company-less) customer would be visible to every
        # company while only this company's lock is held, so two companies joining the same
        # number at once could each create one.
        return Partner.create({'name': guest_name, 'phone': phone, 'company_id': config.company_id.id})

    @api.model
    def _lock_customer_phone(self, company, phone_key):
        """Serialize customer lookup / creation for one phone number of one company.

        Same technique as ``_next_queue_number``: an UPDATE on one shared row. Two joins of the
        same number at the same moment (even at two POS of the company) touch the same row:
        the second waits, then fails with a serialization error once the first commits, and
        Odoo replays it on a fresh snapshot where the first one's customer is visible. So a
        phone number never gets two customers, whatever the POS.
        """
        self.env['pos.waitlist.partner.lock'].flush_model()
        self.env.cr.execute("""
            INSERT INTO pos_waitlist_partner_lock (company_id, phone_key, hits)
            VALUES (%s, %s, 1)
            ON CONFLICT (company_id, phone_key)
            DO UPDATE SET hits = pos_waitlist_partner_lock.hits + 1
        """, (company.id, phone_key))
        self.env['pos.waitlist.partner.lock'].invalidate_model()

    @api.model
    def _get_by_access_token(self, access_token):
        if not access_token:
            return self.sudo().browse()
        return self.sudo().search([('access_token', '=', access_token)], limit=1)

    @api.model
    def _get_active_tracking_entry(self, config, access_token):
        """The waiting entry of ``config`` owning ``access_token``, else empty.

        Used by the join form to show "Track My Waitlist". Tracking ends at Seated: a seated,
        cancelled or no show visit, or a token remembered from another POS, yields nothing.
        """
        entry = self._get_by_access_token(access_token)
        if entry and entry.config_id == config and entry.state in ACTIVE_STATES:
            return entry
        return self.sudo().browse()

    def _get_seated_tracking_entry(self, config, access_token):
        """The seated entry of ``config`` owning ``access_token`` while the guest is still at
        their table (``_seating_active``), else empty.

        Used by the join form: Back / a new scan during the visit returns to the status page
        instead of an empty join form. Once the visit is completed the normal form shows again.
        """
        entry = self._get_by_access_token(access_token)
        if entry and entry.config_id == config and entry.state == 'seated' and entry._seating_active():
            return entry
        return self.sudo().browse()

    # ------------------------------------------------------------------
    # Seated visit: is the guest still at their table?
    # ------------------------------------------------------------------
    def _seated_tables(self):
        """Every table of this seating (main table first). Older entries only have ``table_id``."""
        self.ensure_one()
        entry = self.sudo()
        return entry.table_id | entry.table_ids

    def _seating_order(self):
        """The POS order of this seating, or an empty recordset when none reached the server yet.

        The guest's own order (opened from the waitlist with the uuid issued at seating, linked
        when it reaches the server). A guest at a shared table only ever has that order: never
        the other party's. Otherwise (e.g. "Seat Only", the host opened the table later) the
        first order opened on the guest's main table since they were seated that is not another
        waitlist guest's own order (the same rule the table hold uses).
        """
        self.ensure_one()
        entry = self.sudo()
        Order = self.env['pos.order'].sudo()
        if entry.split_seating:
            # Split group: an open part order (e.g. the one the others were merged into), else
            # the first part's order.
            orders = entry._split_orders()
            return orders.filtered(lambda o: o.state == 'draft')[:1] or orders[:1]
        if entry.pos_order_id:
            return entry.pos_order_id
        if entry.pos_order_uuid:
            order = Order.search([('uuid', '=', entry.pos_order_uuid)], limit=1)
            if order or entry.shared_seating:
                return order
        if entry.state != 'seated' or not entry.table_id or not entry.end_time:
            return Order
        others = self.sudo().search([
            ('id', '!=', entry.id), ('pos_order_id.table_id', '=', entry.table_id.id),
            ('pos_order_id.create_date', '>=', entry.end_time),
        ]).pos_order_id
        # Only an order opened while the table was still held for this guest: an order opened
        # on that table after the hold ran out belongs to later guests (a walk-in the next
        # day), never to this old seating, which would otherwise look active again and keep
        # its combined tables counted as occupied.
        return Order.search([
            ('table_id', '=', entry.table_id.id), ('create_date', '>=', entry.end_time),
            ('create_date', '<=', entry.end_time + timedelta(minutes=TABLE_HOLD_MINUTES)),
            ('id', 'not in', others.ids),
        ], order='create_date, id', limit=1)

    def _seating_active(self):
        """True while a guest seated at a table is still on their visit.

        Server-side rule, the same for Find My Place, the tracking link and the status page:
        * the seating's order is still open (draft) -> active; paid / cancelled -> completed;
        * no order yet -> active while the table hold lasts (TABLE_HOLD_MINUTES).
        Entries seated without a table have nothing to recover.
        """
        self.ensure_one()
        entry = self.sudo()
        if entry.state != 'seated' or not entry.table_id or not entry.end_time:
            return False
        if entry.split_seating:
            # The group's visit lasts while any part's order is open (after a merge: the
            # order the others were merged into); before any order exists, the table hold.
            orders = entry._split_orders()
            if orders:
                return any(o.state == 'draft' for o in orders)
            return entry.end_time >= fields.Datetime.now() - timedelta(minutes=TABLE_HOLD_MINUTES)
        order = entry._seating_order()
        if order:
            return order.state == 'draft'
        return entry.end_time >= fields.Datetime.now() - timedelta(minutes=TABLE_HOLD_MINUTES)

    def _tables_label(self):
        """Table number(s) shown to the guest: ``3``, ``"4 + 5"`` for combined tables, or
        ``"1, 2, 3"`` for a split group (separate tables)."""
        self.ensure_one()
        parts = self._split_parts()
        if parts:
            return ', '.join(str(n) for n in parts.table_id.mapped('table_number'))
        tables = self._seated_tables()
        if len(tables) == 1:
            return tables.table_number
        return ' + '.join(str(n) for n in tables.mapped('table_number'))

    def _split_parts(self):
        """Parts of a split group (main table first); empty for any other seating."""
        self.ensure_one()
        entry = self.sudo()
        return entry.seat_ids.sorted(lambda p: (p.sequence, p.id)) if entry.split_seating else entry.seat_ids.browse()

    def _split_orders(self):
        """POS orders of the parts of a split group that reached the server (part order)."""
        self.ensure_one()
        orders = self.env['pos.order'].sudo()
        for part in self._split_parts():
            orders |= part._part_order()
        return orders

    def _table_seats(self):
        """Total seats of the guest's table(s), tables merged under them included (e.g. a
        shared table that is 4 + 4 merged has 8); 0 when any table has no seat count."""
        self.ensure_one()
        tables = self._seated_tables()
        if not tables:
            return 0
        _groups, roots = self._merged_tables(tables)
        seats = tables.browse(list(roots)).mapped('seats')
        return 0 if not seats or not all(seats) else sum(seats)

    def _part_table_seats(self, table):
        """Seats of one split part's table, tables merged under it included (0 = unknown)."""
        groups, _roots = self._merged_tables(table)
        return self._group_seats(table, groups.get(table.id) or table.browse())

    def _go_to_label(self):
        """Where the guest should go, e.g. "Please go to Table 4." (split: every table)."""
        self.ensure_one()
        parts = self._split_parts()
        if parts:
            return _("Your group is split across Tables %s.", ', '.join(str(n) for n in parts.table_id.mapped('table_number')))
        return _("Please go to Table %s.", self._tables_label())

    def _combined_table_parts(self):
        """Per-table guest allocation for a multi-table seating that is not a split group."""
        self.ensure_one()
        tables = self._seated_tables()
        if self.split_seating or len(tables) <= 1:
            return []
        party = max(self.party_size or 1, 1)
        seats = [t.seats for t in tables]
        if all(seats) and sum(seats) >= party:
            alloc = self._split_allocation(seats, party)
        else:
            base, rem = divmod(party, len(tables))
            alloc = [base + (1 if i < rem else 0) for i in range(len(tables))]
        return list(zip(tables, alloc))

    def _seats_detail(self):
        """Short seat line of the status page details, e.g. "6 total · 2 for your party (shared)"."""
        self.ensure_one()
        parts = self._split_parts()
        if parts:
            return ' · '.join(
                _("Table %(table)s: %(guests)s of %(seats)s", table=p.table_id.table_number, guests=p.guests,
                  seats=self._part_table_seats(p.table_id)) if self._part_table_seats(p.table_id) else
                _("Table %(table)s: %(guests)s", table=p.table_id.table_number, guests=p.guests)
                for p in parts)
        combined = self._combined_table_parts()
        if combined:
            return ' · '.join(
                _("Table %(table)s: %(guests)s of %(seats)s", table=t.table_number, guests=guests,
                  seats=t.seats) if t.seats else
                _("Table %(table)s: %(guests)s", table=t.table_number, guests=guests)
                for t, guests in combined)
        seats = self._table_seats()
        if self.shared_seating:
            if seats:
                return _("%(seats)s total · %(party)s for your party (shared)", seats=seats, party=self.party_size)
            return _("%(party)s for your party (shared)", party=self.party_size)
        if not seats:
            return ''
        return _("%s total", seats)

    def _seats_label(self):
        """Seat line shown to a seated guest, so a party at a shared table knows how many
        of the table's seats are theirs (and nobody takes more than the table can hold)."""
        self.ensure_one()
        seats = self._table_seats()
        party = self.party_size or 0
        parts = self._split_parts()
        if parts:
            where = ', '.join(_("%(guests)s at Table %(table)s", guests=p.guests, table=p.table_id.table_number)
                              for p in parts)
            return _("Shared tables: %(where)s. Please use only your group's seats at each table; "
                     "the other seats are for other guests.", where=where)
        combined = self._combined_table_parts()
        if combined:
            where = ', '.join(_("%(guests)s at Table %(table)s", guests=guests, table=t.table_number)
                              for t, guests in combined)
            return _("Combined tables: %(where)s for your party of %(party)s.", where=where, party=party)
        if self.shared_seating:
            if seats:
                return _("Shared table: %(seats)s seats in total. Please use %(party)s seat(s) for your party; "
                         "the other seats are for other guests.", seats=seats, party=party)
            return _("Shared table: please use %(party)s seat(s) for your party.", party=party)
        if seats:
            return _("%(seats)s seats at your table for your party of %(party)s.", seats=seats, party=party)
        return ''

    def _floor_label(self):
        self.ensure_one()
        return self.sudo().preferred_floor_id.name or _("Any Floor")

    def _public_status(self):
        """Everything the guest's status page may show. Only this entry, no IDs, no phone."""
        self.ensure_one()
        seating_active = self._seating_active()
        return dict(self._get_wait_info(), **{
            'restaurant_name': self.config_id.name,
            'token': self.token,
            'party_size': self.party_size,
            # Final Seated page: the assigned table, while the guest's order / seating is in
            # progress (shown once; tracking itself has ended).
            'table': self._tables_label() if seating_active else False,
            'go_to_label': self._go_to_label() if seating_active else '',
            # Seat count of that table and, at a shared table, how many seats are this party's.
            'table_seats': self._table_seats() if seating_active else 0,
            'shared_seating': bool(seating_active and self.shared_seating),
            'seats_label': self._seats_label() if seating_active else '',
            'seats_detail': self._seats_detail() if seating_active else '',
            # Split group: where each part sits.
            'split': [{'table': p.table_id.table_number, 'guests': p.guests,
                       'seats': self._part_table_seats(p.table_id)}
                      for p in self._split_parts()] if seating_active else [],
            'floor_pref': self._floor_label(),
            'share_table': dict(SHARE_TABLE_SELECTION)[self.share_table],
            'tags': self.tag_ids.mapped('name'),
            'note': self.guest_note or '',
            'state': self.state,
            'state_label': dict(STATE_SELECTION)[self.state],
            # No queue position here: the guest sees only their own estimated wait range
            # (estimated_wait*, from _queue_wait_estimates), never their place in line.
            'active': self.state in ACTIVE_STATES,
            # Only a waiting guest is tracked (live updates); Seated is the final state.
            'tracking_ended': self.state not in ACTIVE_STATES,
            'seating_active': seating_active,
            # Seated at a table and the order / seating is over: the visit is complete.
            'completed': self.state == 'seated' and bool(self.table_id) and not seating_active,
        })

    # ------------------------------------------------------------------
    # Status transitions
    # ------------------------------------------------------------------
    def _check_state_transition(self, new_state):
        """Reject state changes outside STATE_TRANSITIONS.

        POS managers (and superuser code such as data fixes) may still correct a state
        from the back office; POS users can only follow the host flow.
        """
        if self.env.su or self.env.user.has_group('point_of_sale.group_pos_manager'):
            return
        for entry in self:
            if entry.state != new_state and new_state not in STATE_TRANSITIONS.get(entry.state, ()):
                raise ValidationError(_(
                    "Waitlist %(token)s cannot go from %(old)s to %(new)s.",
                    token=entry.token,
                    old=dict(STATE_SELECTION)[entry.state],
                    new=dict(STATE_SELECTION).get(new_state, new_state)))

    @api.model
    def pos_change_state(self, config_id, entry_id, expected_state, new_state):
        """Host action from the POS Waitlist screen. Safe against concurrent terminals.

        ``expected_state`` is the state the terminal displayed when the host clicked. The
        row is locked with ``SELECT ... FOR UPDATE``: when another terminal changed the
        entry first, PostgreSQL raises a serialization error and Odoo replays this call on
        a fresh snapshot, where the state no longer matches ``expected_state``. Only the
        first valid transition succeeds; the others get the latest state and queue back.

        Returns ``{'ok', 'message', 'state', 'queue'}``.
        """
        config = self.env['pos.config'].browse(int(config_id)).exists()
        if not config:
            raise ValidationError(_("This Point of Sale no longer exists."))
        config.check_access('read')

        entry = self.browse(int(entry_id)).exists()
        if not entry or entry.config_id != config:
            return {
                'ok': False,
                'message': _("This waitlist entry no longer exists."),
                'state': False,
                'queue': self.get_pos_queue(config.id),
            }
        entry.check_access('write')

        self.flush_model(['state'])
        self.env.cr.execute(
            "SELECT state FROM pos_waitlist_entry WHERE id = %s FOR UPDATE", (entry.id,))
        current = self.env.cr.fetchone()[0]
        entry.invalidate_recordset(['state'])

        labels = dict(STATE_SELECTION)
        if new_state == 'seated' and current == expected_state and self._seatable_tables(config):
            return {
                'ok': False,
                'message': _("Choose a table to seat %(token)s.", token=entry.token),
                'state': current,
                'queue': self.get_pos_queue(config.id),
            }
        if current != expected_state:
            return {
                'ok': False,
                'message': _("%(token)s was already updated on another terminal: it is now %(state)s.",
                             token=entry.token, state=labels[current]),
                'state': current,
                'queue': self.get_pos_queue(config.id),
            }
        if new_state not in STATE_TRANSITIONS.get(current, ()):
            return {
                'ok': False,
                'message': _("%(token)s cannot go from %(old)s to %(new)s.", token=entry.token,
                             old=labels[current], new=labels.get(new_state, new_state)),
                'state': current,
                'queue': self.get_pos_queue(config.id),
            }

        entry.write({'state': new_state})  # also notifies every POS of this config
        return {
            'ok': True,
            'message': _("%(token)s is now %(state)s.", token=entry.token, state=labels[new_state]),
            'state': new_state,
            'queue': self.get_pos_queue(config.id),
        }

    @api.model
    def pos_set_share_table(self, config_id, entry_id, share_table):
        """Host / manager switches a waiting guest between a private table and sharing (RPC).

        Works both ways (``'private'`` <-> ``'share'``). Only waiting guests: once seated, the
        table arrangement is already decided. The row is locked like ``pos_change_state`` so
        two terminals cannot flip it at the same time. Returns ``{'ok', 'message', 'queue'}``.
        """
        config = self.env['pos.config'].browse(int(config_id)).exists()
        if not config:
            raise ValidationError(_("This Point of Sale no longer exists."))
        config.check_access('read')
        labels = dict(SHARE_TABLE_SELECTION)
        if share_table not in labels:
            raise ValidationError(_("Unknown table sharing choice."))

        entry = self.browse(int(entry_id)).exists()
        if not entry or entry.config_id != config:
            return {
                'ok': False,
                'message': _("This waitlist entry no longer exists."),
                'queue': self.get_pos_queue(config.id),
            }
        entry.check_access('write')

        self.flush_model(['state', 'share_table'])
        self.env.cr.execute(
            "SELECT state, share_table FROM pos_waitlist_entry WHERE id = %s FOR UPDATE", (entry.id,))
        current_state, current_share = self.env.cr.fetchone()
        entry.invalidate_recordset(['state', 'share_table'])

        if current_state != 'waiting':
            return {
                'ok': False,
                'message': _("%(token)s is no longer waiting: table sharing can no longer be changed.",
                             token=entry.token),
                'queue': self.get_pos_queue(config.id),
            }
        if current_share != share_table:
            entry.write({'share_table': share_table})  # also notifies every POS of this config
        return {
            'ok': True,
            'message': _("%(token)s: %(choice)s.", token=entry.token, choice=labels[share_table]),
            'queue': self.get_pos_queue(config.id),
        }

    # ------------------------------------------------------------------
    # Seating at an existing POS table
    # ------------------------------------------------------------------
    @api.model
    def _seatable_tables(self, config):
        """Tables a guest of ``config`` can be seated at: the POS's own floor plan.

        Inactive tables and merged child tables (whose orders live on the parent) are left out.
        """
        tables = config.sudo().floor_ids.filtered('active').table_ids
        return tables.filtered(lambda t: t.active and not t.parent_id)

    @api.model
    def _merged_tables(self, tables):
        """``({table_id: merged child tables}, {any table_id: its table in tables})``.

        Tables merged under a table of ``tables`` (POS floor plan merge, or tables combined
        for one waitlist party: ``restaurant.table.parent_id``, at any depth) are left out of
        ``_seatable_tables`` but their seats belong to that table: a party of 7 at 4 + 4
        merged tables still leaves 1 seat free there.
        """
        Table = self.env['restaurant.table'].sudo()
        groups = {t.id: Table for t in tables}
        roots = {t.id: t.id for t in tables}
        frontier = tables
        while frontier:
            children = Table.search([('parent_id', 'in', frontier.ids), ('id', 'not in', list(roots))])
            for child in children:
                root = roots[child.parent_id.id]
                roots[child.id] = root
                groups[root] |= child
            frontier = children
        return groups, roots

    @api.model
    def _group_seats(self, table, children):
        """Seats of ``table`` with the tables merged under it; 0 when any has no seat count."""
        seats = [table.seats or 0] + children.mapped('seats')
        return sum(seats) if all(seats) else 0

    @api.model
    def _release_stale_merges(self, tables, config):
        """Unmerge the leftover merged groups ``tables`` belong to before a guest is seated.

        A group nobody uses any more (no open order, no waitlist party holding it) is offered
        table by table (``_match_tables_full``); seating there must clear that old merge, else
        the POS would open the guest's order on the old main table. A group still in use is
        never touched. Returns the unmerges for the POS to replay
        (``[{'id', 'parent_id': None, 'parent_side': None}]``).
        """
        Table = self.env['restaurant.table'].sudo()
        roots = Table
        for table in tables:
            root = table
            while root.parent_id:
                root = root.parent_id
            roots |= root
        unmerged = []
        for root in roots:
            children = self._merged_tables(root)[0].get(root.id) or Table
            if not children:
                continue
            # Nobody there: the whole merge is a leftover. Someone there now: only the tables
            # merged for a visit that is already over (see _leftover_merged_children).
            leftovers = children if not self._table_occupancy(root) else self._leftover_merged_children(root, children)
            for child in leftovers:
                child.set_parent_id(None, None, config.id)
                unmerged.append({'id': child.id, 'parent_id': None, 'parent_side': None})
        return unmerged

    @api.model
    def _leftover_merged_children(self, root, children):
        """Tables merged under ``root`` for a visit that is over, while ``root`` is used again.

        A merge is released when its order is paid on the POS screen (pos_restaurant) or paid /
        cancelled elsewhere (pos.order write). A combined waitlist seating whose guests never got
        an order ("Seat Only", hold expired) or whose order was deleted leaves the tables
        merged. As soon as another guest opens an order on the main table, the old extra table
        would count as part of that new party: shown "with <main table>", its seats taken.

        A merged table is a leftover when no ongoing waitlist seating uses it and the group
        emptied out after it was merged and before the current guests arrived (an order on
        those tables closed, or a waitlist seating there ended, in between). A table the host
        merged on the floor plan for the current guests (merge, then open the order) is kept.
        """
        Table = self.env['restaurant.table'].sudo()
        if not children:
            return Table
        Order = self.env['pos.order'].sudo()
        group = root | children
        seatings = self.sudo().search([
            ('state', '=', 'seated'),
            '|', '|', ('table_id', 'in', group.ids), ('table_ids', 'in', group.ids),
            ('seat_ids.table_id', 'in', group.ids),
        ])
        covered = Table
        ended = self.sudo().browse()
        for seating in seatings:
            if seating._seating_active():
                covered |= seating._seated_tables() | seating.seat_ids.table_id
            else:
                ended |= seating
        candidates = children - covered
        if not candidates:
            return Table
        open_orders = Order.search([('table_id', 'in', group.ids), ('state', '=', 'draft')])
        if not open_orders:
            return candidates  # only a waitlist hold on the main table: the merge is not its own
        since = min(open_orders.mapped('create_date'))
        hold = timedelta(minutes=TABLE_HOLD_MINUTES)
        slack = timedelta(minutes=1)  # merge and seating are written in the same request

        def visit_end(seating):
            """When an ended seating's visit was over: its order closed, else its hold ran out."""
            order = seating._seating_order()
            if order:
                return order.write_date if order.state != 'draft' else None
            return seating.end_time + hold if seating.end_time else None

        def ended_before(seating, moment):
            end = visit_end(seating)
            return bool(end) and end <= moment

        leftovers = Table
        for child in candidates:
            merged_at = child.waitlist_merged_at
            if not merged_at:
                # Merged before the merge time was recorded: the waitlist seating that combined
                # this table under the main one is the evidence (its visit ended before the
                # guests there now arrived).
                combined = ended.filtered(lambda s: s.table_id == root and child in s.table_ids)
                if any(ended_before(s, since) for s in combined):
                    leftovers |= child
                continue
            if merged_at >= since:
                continue  # merged for the guests there now (order opened, then tables merged)
            closed = Order.search_count([
                ('table_id', 'in', group.ids), ('state', '!=', 'draft'),
                ('write_date', '>=', merged_at), ('write_date', '<=', since),
            ], limit=1)
            expired = any(
                s.end_time and merged_at - slack <= s.end_time and ended_before(s, since)
                for s in ended)
            if closed or expired:
                leftovers |= child
        return leftovers

    @api.model
    def _release_leftover_merges(self, config):
        """Unmerge, on ``config``'s floors, the tables left merged from a visit that is over.

        Run when the host opens the table picker, so the waitlist never offers or blocks a
        table because of an old merge. Every POS of those floors reloads its floor plan
        (standard FLOOR_PLAN_UPD), so the floor plan stops showing the old merge too.
        Returns the unmerges for the calling POS to apply at once.
        """
        Table = self.env['restaurant.table'].sudo()
        floors = config.sudo().floor_ids.filtered('active')
        roots = floors.table_ids.filtered(lambda t: t.active and not t.parent_id)
        merged = Table.search_count([('parent_id', 'in', roots.ids)], limit=1)
        if not merged:
            return []
        unmerged = []
        groups, _roots = self._merged_tables(roots)
        for root in roots:
            children = groups.get(root.id) or Table
            if not children or not self._table_occupancy(root):
                continue  # no merge, or nobody there: offered table by table, released at seating
            for child in self._leftover_merged_children(root, children):
                child.set_parent_id(None, None, config.id)
                unmerged.append({'id': child.id, 'parent_id': None, 'parent_side': None})
        if unmerged:
            for other in floors.pos_config_ids.filtered('module_pos_restaurant'):
                if other.current_session_id:
                    try:
                        other._notify('FLOOR_PLAN_UPD', {
                            'device_identifier': False,
                            'session_id': other.current_session_id.id,
                        })
                    except Exception:  # noqa: BLE001 - never block the picker on the bus
                        _logger.warning("Waitlist: could not notify floor plan update", exc_info=True)
        return unmerged

    @api.model
    def _merged_member_guests(self, root, children, total):
        """``{table_id: guests}``: the ``total`` guests of a merged group of tables, per table.

        Waitlist guests are placed where the host seated them: a combined party spread over
        its tables (``_combined_table_parts``: 7 at 4 + 4 -> 4 + 3), a guest seated at one of
        the tables (e.g. the spare seat of table 106) at that table, a split part at its
        table. Other guests (orders opened from the floor plan) fill the main table first,
        then the others. Never more than ``total`` guests in all.
        """
        members = root | children
        member_ids = set(members.ids)
        placed = dict.fromkeys(members.ids, 0)
        left = max(total, 0)

        def put(table_id, guests):
            nonlocal left
            if table_id in placed and guests > 0 and left > 0:
                guests = min(guests, left)
                placed[table_id] += guests
                left -= guests

        entries = self.sudo().search([
            ('state', '=', 'seated'),
            '|', ('table_id', 'in', members.ids), ('table_ids', 'in', members.ids),
        ], order='end_time, id')
        for entry in entries:
            if not entry._seating_active():
                continue
            parts = entry._split_parts()
            if parts:
                for part in parts.filtered(lambda p: p.table_id.id in member_ids and not p._part_paid()):
                    put(part.table_id.id, part.guests)
                continue
            combined = entry._combined_table_parts()
            if combined:
                for table, guests in combined:
                    put(table.id, guests)
            else:
                put(entry.table_id.id, max(entry.party_size, 1))
        for member in members:  # the others: main table first
            put(member.id, max((member.seats or 0) - placed[member.id], 0))
        if left:
            placed[root.id] += left  # more guests than seats: shown on the main table
        return placed

    @api.model
    def _table_occupancy(self, tables):
        """``{table_id: {'reason': str, 'guests': int, 'since': datetime}}`` for the tables that
        are NOT free (``since``: when the table was taken: its oldest open order or the hold).

        Reuses Odoo's own occupancy rule (a draft pos.order on the table, as in
        ``restaurant.table.are_orders_still_in_draft``) and adds the short hold of a guest
        seated from the waitlist whose order has not reached the server yet
        (TABLE_HOLD_MINUTES). ``guests`` counts the people already there: the draft
        orders' guest count plus the parties of guests still holding the table. Several parties
        may share one table, each with its own order: their guests add up.

        ``exclusive``: a waitlist guest who asked for a private table is seated there (order
        open or table hold). Nobody else is put on that table, even a guest willing to share.

        Split groups (``split_seating``) are counted per part, not from their orders: each part
        keeps its guests at its own table for the whole visit (``_seating_active``), also once
        the host merged the group's orders into one (that order's guest count is the whole
        group, on one table). So the other guests sharing those tables never see a part's
        seats as free while the group is still there.
        """
        if not tables:
            return {}
        Order = self.env['pos.order'].sudo()
        Table = self.env['restaurant.table'].sudo()
        Entry = self.sudo()
        busy = {}
        # Merged child tables count with the table they are merged under (one group of seats).
        groups, roots = self._merged_tables(tables)
        all_ids = list(roots)
        split_parts = self.env['pos.waitlist.seat'].sudo().search([
            ('table_id', 'in', all_ids), ('entry_id.state', '=', 'seated'),
            ('entry_id.split_seating', '=', True),
        ])
        split_entries = split_parts.entry_id
        split_uuids = set(split_entries.seat_ids.mapped('pos_order_uuid')) - {False}
        orders = Order.search([('table_id', 'in', all_ids), ('state', '=', 'draft')])
        for order in orders:
            if order.uuid in split_uuids:
                continue  # a split group's order: counted per part below
            root = Table.browse(roots[order.table_id.id])
            info = busy.setdefault(root.id, {
                'reason': _("Table %s has an open order.", root.table_number), 'guests': 0,
                'since': order.create_date})
            info['guests'] += order.customer_count or 0
            info['since'] = min(info['since'] or order.create_date, order.create_date)

        # Open orders of private waitlist seatings: the guest's own (linked) order, or the order
        # the host opened on their table from the floor plan (the seating's _seating_order).
        exclusive = set()
        linked = Entry.search([('pos_order_id', 'in', orders.ids)])
        exclusive.update(roots[tid] for tid in
                         linked.filtered(lambda e: e.share_table == 'private').pos_order_id.table_id.ids)
        unlinked = orders - linked.pos_order_id
        for table in unlinked.table_id:
            first = unlinked.filtered(lambda o: o.table_id == table).sorted(lambda o: (o.create_date, o.id))[:1]
            seating = Entry.search([
                ('state', '=', 'seated'), ('table_id', '=', table.id), ('end_time', '<=', first.create_date),
            ], order='end_time desc, id desc', limit=1)
            if seating.share_table == 'private' and seating._seating_order() == first:
                exclusive.add(roots[table.id])

        since = fields.Datetime.now() - timedelta(minutes=TABLE_HOLD_MINUTES)
        holds = Entry.search([
            ('state', '=', 'seated'), ('end_time', '>=', since),
            '|', ('table_id', 'in', all_ids), ('table_ids', 'in', all_ids),
        ])
        for entry in split_entries:
            if not entry._seating_active():
                continue
            for part in entry._split_parts():
                if part.table_id.id not in roots or part._part_paid():
                    continue  # another floor, or this part paid its own bill and left
                root = Table.browse(roots[part.table_id.id])
                info = busy.setdefault(root.id, {
                    'reason': _("Table %(table)s: %(guests)s guests of %(token)s's group are seated here.",
                                table=root.table_number, guests=part.guests, token=entry.token),
                    'guests': 0, 'since': entry.end_time})
                info['guests'] += part.guests
                info['since'] = min(info['since'] or entry.end_time, entry.end_time)
        for hold in holds:
            if hold.split_seating:
                continue  # counted per part above
            if hold.table_id and hold._seating_order():
                # The guest's own order is there now: counted with the draft orders. Extra
                # tables of a combined seating are merged under the main one (left out of
                # _seatable_tables) until that order is paid.
                continue
            # The party's tables as seen here (merged ones count with their main table), main
            # first. A combined party takes its seats table by table and the last table keeps
            # whatever is left: 7 guests at 4 + 4 seats leave 1 seat free (on the merged group,
            # or on the second table while not merged yet), never 0.
            held = Table.browse(list(dict.fromkeys(
                roots[t.id] for t in hold._seated_tables() if t.id in roots)))
            remaining = max(hold.party_size, 1)
            for index, table in enumerate(held):
                info = busy.setdefault(table.id, {
                    'reason': _("Table %(table)s was just given to %(token)s.",
                                table=table.table_number, token=hold.token),
                    'guests': 0, 'since': hold.end_time})
                seats = self._group_seats(table, groups.get(table.id, Table))
                guests = remaining if (index == len(held) - 1 or not seats) else min(seats, remaining)
                info['guests'] += guests
                remaining -= guests
                if hold.share_table == 'private':
                    exclusive.add(table.id)
        for table_id in exclusive & set(busy):
            busy[table_id]['exclusive'] = True
        return busy

    @api.model
    def _table_busy_reasons(self, tables):
        """``{table_id: reason}`` for the tables in ``tables`` that are NOT free right now."""
        return {table_id: info['reason'] for table_id, info in self._table_occupancy(tables).items()}

    @api.model
    def _match_tables(self, config, party_size=1, share_table='private', preferred_floor=None,
                      hint_floors=None):
        """Rows of ``_match_tables_full`` (every seatable table rated, best first)."""
        return self._match_tables_full(config, party_size, share_table, preferred_floor,
                                       hint_floors)['tables']

    @api.model
    def _match_tables_full(self, config, party_size=1, share_table='private', preferred_floor=None,
                           hint_floors=None):
        """Rate every seatable table of ``config`` for one guest and rank the seating
        arrangements that can hold the whole party right now. Never assigns anything.

        Always computed from the POS's current active floors and tables and their live
        occupancy (``_table_occupancy``: draft POS orders + waitlist holds), never cached.

        Each table is rated against the party's size on its **available** seats
        (``seats - occupied``):

        * free table, enough seats            -> ``match``
        * free table, fewer seats than party  -> ``too_small`` (only usable combined)
        * busy table, guest willing to share,
          enough seats still free             -> ``shared``
        * any other busy table                -> ``busy`` (a private guest never gets
                                                 seats at another customer's table)
        * table on another floor than the one
          the guest asked for (honoured)      -> ``other_floor``

        Arrangements (``_seating_arrangements``): one ``match`` / ``shared`` table, or a group
        of free tables of one floor whose seats add up to the party (merged like the POS floor
        plan). Never an arrangement short of seats. Ranked by, in order: capacity fit (fewest
        spare seats), fewer tables, own table before a shared one, hints, nearest (tables
        closest together on the floor plan), then floor / table order.

        The guest's preferred floor is honoured only when it has at least one arrangement;
        otherwise every floor is offered and ``preference_relaxed`` is set: a preference never
        forces an unsuitable table.

        Returns ``{'tables': rows, 'arrangements': [...], 'combinations': [...],
        'preference_relaxed': bool}``; ``combinations`` are the multi-table arrangements.
        Rows are ``{'id', 'table_number', 'floor_id', 'floor_name', 'floor_sequence', 'seats',
        'occupied', 'free_seats', 'status', 'reason', 'selectable', 'combinable', 'hint',
        'position'}``; ``free_seats`` = seats available to this guest now.

        A table without a seat count (0) is treated as big enough (but never as a close fit).
        """
        tables = self._seatable_tables(config)
        occupancy = self._table_occupancy(tables)
        groups, _roots = self._merged_tables(tables)
        party_size = max(int(party_size or 1), 1)
        hint_floors = hint_floors or self.env['restaurant.floor']
        rows = []
        # (table, merged children shown with it, seats, busy info, guests, main table number)
        units = []
        for table in tables:
            merged = groups.get(table.id) or table.browse()
            busy = occupancy.get(table.id)
            members = table | merged
            if busy and merged and all(members.mapped('seats')):
                # Merged tables in use: each table on its own, with the guests sitting there
                # (e.g. 7 guests at 103 + 106 -> 103 4 / 4 full, 106 3 / 4 with 1 seat free).
                placed = self._merged_member_guests(table, merged, busy['guests'])
                for member in members:
                    others = ' + '.join(str(n) for n in (members - member).mapped('table_number'))
                    info = dict(busy, reason=_(
                        "Table %(table)s (merged with %(others)s): %(guests)s / %(seats)s occupied.",
                        table=member.table_number, others=others,
                        guests=placed[member.id], seats=member.seats))
                    units.append((member, member.browse(), member.seats, info, placed[member.id],
                                  table.table_number if member != table else False))
            elif merged and not busy:
                # Nobody uses the merged tables any more (order paid / cancelled): a merge left
                # over from that visit. Each table is free on its own again, never shown as
                # merged; seating a guest there clears the old merge (pos_seat_guest).
                for member in members:
                    units.append((member, member.browse(), member.seats or 0, None, 0, False))
            else:
                units.append((table, merged, self._group_seats(table, merged), busy,
                              busy['guests'] if busy else 0, False))
        for table, merged, seats, busy, guests, merged_with in units:
            # A private party's table has no seats left for anyone else.
            free_seats = (0 if busy.get('exclusive') else max(seats - guests, 0)) if busy else seats
            if not busy:
                status = MATCH_TOO_SMALL if seats and seats < party_size else MATCH_OK
                reason = _("%(seats)s seats for a party of %(party)s: combine it with another free table.",
                           seats=seats, party=party_size) if status == MATCH_TOO_SMALL else ''
            elif share_table == 'share' and seats and guests and free_seats >= party_size:
                status = MATCH_SHARED
                reason = _("Shared: %(occupied)s / %(seats)s occupied, %(free)s seats available.",
                           occupied=guests, seats=seats, free=free_seats)
            else:
                status = MATCH_BUSY
                reason = busy['reason']
                if share_table == 'share' and busy.get('exclusive'):
                    reason = _("%(reason)s Private seating: not shared.", reason=reason)
                elif share_table == 'share' and seats and guests and free_seats:
                    reason = _("%(reason)s Only %(free)s seats available for a party of %(party)s.",
                               reason=reason, free=free_seats, party=party_size)
            # Seats this guest's group could take here if it is split across several tables
            # (guests willing to share only): a free table's seats, or the seats still free at a
            # table other guests are using (never a private party's table, never unknown seats).
            split_seats = 0
            if share_table == 'share' and seats:
                split_seats = free_seats if busy else seats
            rows.append({
                'split_seats': split_seats,
                'id': table.id,
                'table_number': table.table_number,
                'merged_numbers': merged.mapped('table_number'),
                'merged_with': merged_with,
                'floor_id': table.floor_id.id,
                'floor_name': table.floor_id.name,
                'floor_sequence': table.floor_id.sequence,
                'seats': seats,
                'occupied': guests,
                'free_seats': free_seats,
                'status': status,
                'reason': reason,
                'hint': table.floor_id in hint_floors,
                'position': self._table_position(table),
            })

        arrangements = self._seating_arrangements(rows, party_size)

        # A party willing to share may be split across several tables, but only when nothing
        # seats the whole party together.
        can_split = share_table == 'share' and party_size >= 2

        # The preferred floor, only when it can seat the party.
        preference_relaxed = False
        if preferred_floor:
            # Existing rule: a suitable table there, or (no single table fits anywhere) a
            # combination of its tables; else (nothing fits together anywhere) a split there.
            singles_fit = [a for a in arrangements if len(a['table_ids']) == 1]
            honour = any(a['floor_id'] == preferred_floor.id for a in (singles_fit or arrangements))
            if not honour and not arrangements and can_split:
                honour = bool(self._split_arrangements(
                    [r for r in rows if r['floor_id'] == preferred_floor.id], party_size))
            if honour:
                for row in rows:
                    if row['floor_id'] != preferred_floor.id:
                        row['status'] = MATCH_OTHER_FLOOR
                        row['reason'] = _("Guest asked for %s.", preferred_floor.name)
                        row['split_seats'] = 0  # a split stays on the floor the guest asked for
                arrangements = [a for a in arrangements if a['floor_id'] == preferred_floor.id]
            else:
                preference_relaxed = True
        splits = self._split_arrangements(rows, party_size) if can_split and not arrangements else []

        for row in rows:
            row['selectable'] = row['status'] in SELECTABLE_MATCHES
            row['combinable'] = row['status'] in COMBINABLE_MATCHES
            row['splittable'] = row['split_seats'] > 0
        # Best first: tables that seat the party (closest fit, own table, hints, floor / table
        # order), then tables only usable combined, then the ones that cannot be picked.
        rows.sort(key=lambda r: (_MATCH_RANK[r['status']],
                                 self._spare_seats(r['free_seats'], party_size) if r['selectable'] else 0,
                                 r['status'] == MATCH_SHARED,
                                 not r['hint'],
                                 r['floor_sequence'] or 0, r['floor_id'] or 0,
                                 r['table_number'] or 0, r['id']))
        arrangements = arrangements[:MAX_ARRANGEMENTS]
        for rank, arrangement in enumerate(arrangements):
            arrangement['rank'] = rank
        for rank, split in enumerate(splits):
            split['rank'] = rank
        return {
            'tables': rows,
            'arrangements': arrangements,
            'combinations': [a for a in arrangements if len(a['table_ids']) > 1],
            'splits': splits,
            'can_split': can_split,
            'preference_relaxed': preference_relaxed,
        }

    @api.model
    def _table_position(self, table):
        """Centre ``[x, y]`` of the table on its POS floor plan (``floor_plan_layout``, the
        layout the POS floor screen draws), or ``None`` when the table was never placed."""
        layout = table.floor_plan_layout or {}
        try:
            return [float(layout['left']) + float(layout.get('width') or 0) / 2,
                    float(layout['top']) + float(layout.get('height') or 0) / 2]
        except (KeyError, TypeError, ValueError):
            return None

    @api.model
    def _spare_seats(self, available, party_size):
        """Seats left over when ``party_size`` guests take ``available`` seats (capacity fit)."""
        return available - party_size if available else _UNKNOWN_FIT

    @api.model
    def _arrangement_spread(self, rows):
        """How far apart the tables of an arrangement are: ``(0, distance)`` from their
        floor-plan positions, ``(1, table-number gap)`` when a table was never placed (POS table
        order as the fallback), ``(0, 0)`` for one table."""
        if len(rows) < 2:
            return (0, 0)
        positions = [r['position'] for r in rows]
        if all(positions):
            distance = sum(((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2) ** 0.5
                           for i, a in enumerate(positions) for b in positions[i + 1:])
            return (0, round(distance, 2))
        numbers = [r['table_number'] or 0 for r in rows]
        return (1, max(numbers) - min(numbers))

    @api.model
    def _seating_arrangements(self, rows, party_size):
        """Every way to seat the whole party right now, best first.

        * one ``match`` table (free, enough seats) or ``shared`` table (enough seats still
          free at another party's table, only for a guest willing to share);
        * several free tables of one floor (``_table_combinations``), every one of them needed
          (a group with a spare table is never offered: the smaller group is).

        Ranking (``key``): capacity fit (fewest spare seats: party 4 -> a 4-seat table, then
        2 + 2, before a 6-seat table), fewer tables, own table before a shared one, hint
        floors, nearest (tables closest together on the floor plan), floor order, table
        numbers. Each arrangement: ``{'key', 'table_ids', 'table_numbers', 'floor_id',
        'floor_name', 'floor_sequence', 'available' (per table), 'seats' (total available),
        'occupied' (per table), 'capacity' (per table), 'spare', 'shared', 'hint'}``; the first
        table is the main one.
        """
        party_size = max(int(party_size or 1), 1)
        singles = [[r] for r in rows if r['status'] in SELECTABLE_MATCHES]
        groups = singles + [
            [r for r in rows if r['id'] in combo['table_ids']]
            for combo in self._table_combinations(rows, party_size)
        ]
        arrangements = []
        for group in groups:
            group.sort(key=lambda r: (r['table_number'] or 0, r['id']))
            unknown = any(not r['seats'] for r in group)
            total = sum(r['free_seats'] for r in group)
            spare = _UNKNOWN_FIT if unknown else total - party_size
            shared = any(r['status'] == MATCH_SHARED for r in group)
            hint = all(r['hint'] for r in group)
            arrangements.append({
                'key': '-'.join(str(r['id']) for r in group),
                'table_ids': [r['id'] for r in group],
                'table_numbers': [r['table_number'] for r in group],
                'floor_id': group[0]['floor_id'],
                'floor_name': group[0]['floor_name'],
                'floor_sequence': group[0]['floor_sequence'],
                'available': [r['free_seats'] for r in group],
                'occupied': [r['occupied'] for r in group],
                'capacity': [r['seats'] for r in group],
                'seats': 0 if unknown else total,
                'spare': 0 if unknown else spare,
                'shared': shared,
                'hint': hint,
                '_key': (spare, len(group), shared, not hint, self._arrangement_spread(group),
                         group[0]['floor_sequence'] or 0, group[0]['floor_id'] or 0,
                         [r['table_number'] or 0 for r in group], [r['id'] for r in group]),
            })
        arrangements.sort(key=lambda a: a['_key'])
        for arrangement in arrangements:
            del arrangement['_key']
        return arrangements

    @api.model
    def _table_combinations(self, rows, party_size, max_nodes=COMBO_SEARCH_NODES):
        """Groups of 2+ free tables of one floor whose seats add up to ``party_size``.

        Only free tables with a seat count (``match`` / ``too_small``), never busy, held or
        shared ones (another customer's table is never merged into this party), never across
        floors (they are merged under one main POS table). Every table of a group is needed:
        dropping any one leaves the party short (minimal groups), so 4 + 2 is never offered
        for a party of 4 when the 4-seat table alone fits.

        Depth-first over the floor's free tables, largest first, pruned when the remaining
        tables cannot reach the party; at most ``max_nodes`` tables visited per floor.
        Returns ``[{'floor_id', 'floor_name', 'floor_sequence', 'table_ids', 'table_numbers',
        'seats'}]`` (unordered; ``_seating_arrangements`` ranks them).
        """
        party_size = max(int(party_size or 1), 1)
        by_floor = {}
        for row in rows:
            if row['status'] in COMBINABLE_MATCHES and row['seats']:
                by_floor.setdefault(row['floor_id'], []).append(row)
        combinations = []
        for free in by_floor.values():
            free.sort(key=lambda r: (-r['seats'], r['table_number'] or 0, r['id']))
            remaining = [0] * (len(free) + 1)  # seats of free[i:]
            for index in reversed(range(len(free))):
                remaining[index] = remaining[index + 1] + free[index]['seats']
            if remaining[0] < party_size:
                continue
            found, budget = [], [max_nodes]

            def walk(start, chosen, total):
                for index in range(start, len(free)):
                    if budget[0] <= 0 or total + remaining[index] < party_size:
                        return
                    budget[0] -= 1
                    row = free[index]
                    if total + row['seats'] >= party_size:
                        if chosen:  # a single table is not a combination
                            found.append(chosen + [row])
                        continue  # minimal: never add a table once the party fits
                    walk(index + 1, chosen + [row], total + row['seats'])

            walk(0, [], 0)
            for group in found:
                group = sorted(group, key=lambda r: (r['table_number'] or 0, r['id']))
                combinations.append({
                    'floor_id': group[0]['floor_id'],
                    'floor_name': group[0]['floor_name'],
                    'floor_sequence': group[0]['floor_sequence'],
                    'table_ids': [r['id'] for r in group],
                    'table_numbers': [r['table_number'] for r in group],
                    'seats': sum(r['seats'] for r in group),
                })
        return combinations

    @api.model
    def _split_allocation(self, available, party_size):
        """Guests per table when ``party_size`` guests take seats at tables offering ``available``
        seats each (``sum(available) >= party_size``): every table filled, then the extra seats
        given back one at a time by the largest part, so the group is spread evenly
        (8 guests on 4 + 3 + 3 seats -> 3 + 3 + 2, never 4 + 3 + 1)."""
        parts = list(available)
        extra = sum(parts) - party_size
        while extra > 0:
            # Largest part gives a seat back; on a tie the last table (the main table stays fullest).
            index = max(range(len(parts)), key=lambda i: (parts[i], i))
            parts[index] -= 1
            extra -= 1
        return parts

    @api.model
    def _split_arrangements(self, rows, party_size, max_nodes=COMBO_SEARCH_NODES):
        """Ways to split a party willing to share across several tables right now, best first.

        Uses each table's ``split_seats`` (free table: its seats; table other guests use: its
        seats still free; never a private party's table or a table without a seat count).
        Groups of 2+ tables whose seats reach the party, every table needed (minimal groups,
        depth-first, largest first, at most ``max_nodes`` tables visited). Tables may be on
        several floors only when ``rows`` allows it (the caller drops the other floors when the
        guest's preferred floor is honoured).

        Ranking: fewer tables, one floor before several, fewest spare seats, nearest tables,
        floor order, table numbers. At most MAX_SPLIT_SUGGESTIONS are returned, each with the
        suggested ``guests`` per table (``_split_allocation``); the host may change them.
        """
        party_size = max(int(party_size or 1), 1)
        free = sorted((r for r in rows if r.get('split_seats', 0) > 0),
                      key=lambda r: (-r['split_seats'], r['floor_sequence'] or 0, r['table_number'] or 0, r['id']))
        remaining = [0] * (len(free) + 1)
        for index in reversed(range(len(free))):
            remaining[index] = remaining[index + 1] + free[index]['split_seats']
        if remaining[0] < party_size:
            return []
        found, budget = [], [max_nodes]

        def walk(start, chosen, total):
            for index in range(start, len(free)):
                if budget[0] <= 0 or total + remaining[index] < party_size:
                    return
                budget[0] -= 1
                row = free[index]
                if total + row['split_seats'] >= party_size:
                    if chosen:  # one table alone is a normal (shared) seating, not a split
                        found.append(chosen + [row])
                    continue
                walk(index + 1, chosen + [row], total + row['split_seats'])

        walk(0, [], 0)
        splits = []
        for group in found:
            group = sorted(group, key=lambda r: (r['floor_sequence'] or 0, r['table_number'] or 0, r['id']))
            available = [r['split_seats'] for r in group]
            floors = {r['floor_id'] for r in group}
            total = sum(available)
            splits.append({
                'key': 'split-' + '-'.join(str(r['id']) for r in group),
                'split': True,
                'table_ids': [r['id'] for r in group],
                'table_numbers': [r['table_number'] for r in group],
                'floor_id': group[0]['floor_id'],
                'floor_name': group[0]['floor_name'],
                'floor_names': list(dict.fromkeys(r['floor_name'] for r in group)),
                'available': available,
                'occupied': [r['occupied'] for r in group],
                'capacity': [r['seats'] for r in group],
                'guests': self._split_allocation(available, party_size),
                'seats': total,
                'spare': total - party_size,
                'shared': any(r['occupied'] for r in group),
                'hint': all(r['hint'] for r in group),
                '_key': (len(group), len(floors), total - party_size,
                         self._arrangement_spread(group) if len(floors) == 1 else (2, 0),
                         group[0]['floor_sequence'] or 0, [r['table_number'] or 0 for r in group],
                         [r['id'] for r in group]),
            })
        splits.sort(key=lambda s: s['_key'])
        splits = splits[:MAX_SPLIT_SUGGESTIONS]
        for split in splits:
            del split['_key']
        return splits

    # Words too generic to point at one floor when they appear in a guest's note.
    _HINT_STOP_WORDS = frozenset({
        'floor', 'area', 'zone', 'section', 'room', 'hall', 'level', 'side', 'table', 'tables',
        'seating', 'space', 'the', 'and',
    })

    def _hint_floors(self):
        """Floors suggested by this guest's context, used only to rank suitable tables:

        * the "Suggested Floors" of the guest's tags (configured per tag);
        * POS floors whose name the guest mentions in "Anything we should know"
          (e.g. "terrace please" -> floor "Terrace"), matched on the current floor names.
        """
        self.ensure_one()
        entry = self.sudo()
        floors = entry.tag_ids.floor_ids & entry.config_id.floor_ids
        words = set(re.findall(r'\w+', (entry.guest_note or '').lower()))
        if words:
            for floor in entry.config_id.floor_ids.filtered('active'):
                name_words = {w for w in re.findall(r'\w+', (floor.name or '').lower())
                              if len(w) >= 3 and not w.isdigit() and w not in self._HINT_STOP_WORDS}
                if name_words & words:
                    floors |= floor
        return floors

    def _match_my_tables_full(self):
        self.ensure_one()
        entry = self.sudo()
        return self._match_tables_full(entry.config_id, entry.party_size, entry.share_table,
                                       entry.preferred_floor_id, entry._hint_floors())

    def _match_my_tables(self):
        return self._match_my_tables_full()['tables']

    @api.model
    def get_seatable_tables(self, config_id, entry_id=False):
        """Server view of table availability for the POS table picker (RPC).

        With ``entry_id`` the tables are matched against that guest (party size, availability,
        floor, sharing, hints); ``tables`` then lists every table with its status, best first,
        and ``available_ids`` the ones the host may pick. ``floors`` are the POS's current
        active floors with a seatable table, read now from the server (a floor created or
        renamed after the POS session opened is included). ``arrangements`` are the ranked
        ways to seat the whole party right now (one table, a shared table, or free tables of
        one floor combined), closest capacity fit first; ``combinations`` the multi-table ones.
        The POS also treats tables with an unsynced open order on that terminal as taken.
        """
        config = self.env['pos.config'].browse(int(config_id))
        config.check_access('read')
        # An old merge (from a visit that is over) never makes a table look shared or taken.
        unmerged = self._release_leftover_merges(config)
        entry = self.browse(int(entry_id)).exists() if entry_id else self.browse()
        if entry and entry.config_id == config:
            entry.check_access('read')
            data = entry._match_my_tables_full()
        else:
            entry = self.browse()
            data = self._match_tables_full(config)
        rows = data['tables']
        floors = sorted({(r['floor_sequence'], r['floor_name'] or '', r['floor_id']) for r in rows})
        return {
            'available_ids': [r['id'] for r in rows if r['selectable']],
            'busy': {str(r['id']): r['reason'] for r in rows if r['status'] in (MATCH_BUSY, MATCH_SHARED)},
            'tables': rows,
            'floors': [{'id': floor_id, 'name': name, 'sequence': seq} for seq, name, floor_id in floors],
            'arrangements': data['arrangements'],
            'combinations': data['combinations'],
            # Party willing to share: split suggestions (only when nothing seats it together)
            # and whether the host may build a split by hand.
            'splits': data.get('splits', []),
            'can_split': bool(entry and data.get('can_split')),
            'preferred_floor_id': entry.preferred_floor_id.id if entry else False,
            'preference_relaxed': data['preference_relaxed'],
            'party_size': entry.party_size if entry else 0,
            'unmerged': unmerged,
        }

    @api.model
    def pos_seat_guest(self, config_id, entry_id, expected_state, table_id):
        """Seat a waiting guest at one or several existing POS tables (Waiting -> Seated).

        ``table_id`` is one table id, or a list of ids when the host combines tables for a
        party larger than one table (the first id is the main table).

        Safe against concurrent terminals: locks the entry, then every chosen table row in id
        order (always the same order, so no deadlock). The table rows are touched with a no-op
        UPDATE: two terminals seating anyone at the same table conflict on it, the second one
        fails with a serialization error and Odoo replays it on a fresh snapshot, where the
        table is now held and the seat is refused.

        The chosen tables are re-matched against the guest on the server (never trusted from
        the browser): each must still exist, be on one of this POS's floors, respect the
        guest's preferred floor when it is honoured, and be free, or (single table only) have
        enough free seats for a guest who accepted to share. A table short of seats is refused
        alone. Combined tables must all be free, on the same floor and add up to the party
        (each table re-rated now, under the locks: a stale picker is refused); the extra tables
        are merged under the main one exactly like the POS floor plan's table merge
        (``restaurant.table.set_parent_id``), so one order serves the whole party and the
        tables are released together when it is paid.

        Returns ``{'ok', 'message', 'state', 'table_id', 'table_ids', 'shared', 'tables',
        'queue', 'merged_tables'}``; ``tables`` is the fresh matching so the host can pick
        again, ``merged_tables`` the merges the POS replays on its floor plan.
        """
        config = self.env['pos.config'].browse(int(config_id)).exists()
        if not config:
            raise ValidationError(_("This Point of Sale no longer exists."))
        config.check_access('read')
        entry = self.browse(int(entry_id)).exists()

        def result(ok, message, state, table=False, shared=False, tables=None, merged=None, unmerged=None):
            return {
                'ok': ok, 'message': message, 'state': state, 'table_id': table, 'shared': shared,
                'table_ids': tables or ([table] if table else []),
                'merged_tables': merged or [],
                'unmerged_tables': unmerged or [],
                'tables': self.get_seatable_tables(
                    config.id, entry.id if entry and entry.config_id == config else False),
                'queue': self.get_pos_queue(config.id),
            }

        if not entry or entry.config_id != config:
            return result(False, _("This waitlist entry no longer exists."), False)
        entry.check_access('write')

        self.flush_model(['state'])
        self.env.cr.execute(
            "SELECT state FROM pos_waitlist_entry WHERE id = %s FOR UPDATE", (entry.id,))
        current = self.env.cr.fetchone()[0]
        entry.invalidate_recordset(['state'])
        labels = dict(STATE_SELECTION)
        if current != expected_state or current != 'waiting':
            if current != expected_state:
                message = _("%(token)s was already updated on another terminal: it is now %(state)s.",
                            token=entry.token, state=labels[current])
            else:
                message = _("Only waiting guests can be seated (%(token)s is %(state)s).",
                            token=entry.token, state=labels[current])
            return result(False, message, current)

        seatable = self._seatable_tables(config)
        # Tables merged under a seatable one may take a guest willing to share (its free seats);
        # the matching below decides, under the locks, what each table allows.
        seatable |= seatable.browse(list(self._merged_tables(seatable)[1]))
        Table = self.env['restaurant.table'].sudo()
        raw_ids = table_id if isinstance(table_id, (list, tuple)) else [table_id]
        try:
            table_ids = list(dict.fromkeys(int(t) for t in raw_ids if t))  # unique, host's order
        except (TypeError, ValueError):
            return result(False, _("This table is no longer available on this Point of Sale."), current)
        tables = Table.browse(table_ids)
        if not tables:
            if seatable:
                return result(False, _("Choose a table to seat %(token)s.", token=entry.token), current)
            entry.write({'state': 'seated', 'table_id': False})  # POS without floor plan
            return result(True, _("%(token)s is now %(state)s.", token=entry.token, state=labels['seated']),
                          'seated')

        if len(tables.exists()) != len(tables) or tables - seatable:
            return result(False, _("This table is no longer available on this Point of Sale."), current)
        # Lock every chosen table, always in id order (no deadlock between terminals).
        for locked_id in sorted(tables.ids):
            self.env.cr.execute(
                "UPDATE restaurant_table SET write_date = write_date WHERE id = %s", (locked_id,))
        # Re-rate the chosen tables now, under the locks: the picker's view may be stale.
        matches = {r['id']: r for r in entry._match_my_tables()}
        if any(t.id not in matches for t in tables):
            return result(False, _("This table is no longer available on this Point of Sale."), current)
        party = max(entry.party_size, 1)

        main = tables[0]
        shared = False
        if len(tables) > 1:
            if len(tables.floor_id) > 1:
                return result(False, _("Tables combined for one party must be on the same floor."), current)
            for table in tables:
                match = matches[table.id]
                if not match['combinable']:
                    if match['status'] in (MATCH_BUSY, MATCH_SHARED):
                        message = _("%(reason)s Only free tables can be combined. Choose another table.",
                                    reason=match['reason'] if match['status'] == MATCH_BUSY
                                    else _("Table %s is in use.", table.table_number))
                    else:
                        message = _("%s Choose another table.", match['reason'])
                    return result(False, message, current)
            seats = [matches[t.id]['seats'] for t in tables]
            if all(seats) and sum(seats) < party:
                return result(False, _(
                    "Tables %(tables)s have %(seats)s seats for a party of %(party)s. Add another "
                    "free table or choose another arrangement.",
                    tables=' + '.join(str(n) for n in tables.mapped('table_number')),
                    seats=sum(seats), party=party), current)
        else:
            match = matches[main.id]
            if not match['selectable']:
                if match['status'] == MATCH_TOO_SMALL:
                    message = _("Table %(table)s has %(seats)s seats for a party of %(party)s: "
                                "combine it with another free table or choose another table.",
                                table=main.table_number, seats=match['seats'], party=party)
                else:
                    message = _("%s Choose another table.", match['reason'])
                return result(False, message, current)
            shared = match['status'] == MATCH_SHARED

        # A merge left over from a finished visit: the chosen tables are free on their own.
        released = self._release_stale_merges(tables, config)

        # The guest's own order: the POS opens a new order on the table with this uuid, so a
        # shared table keeps one order (and one bill) per party, never a combined one.
        entry.sudo().seat_ids.unlink()  # parts of an earlier split seating (entry reopened)
        entry.write({'state': 'seated', 'table_id': main.id, 'table_ids': [fields.Command.set(tables.ids)],
                     'shared_seating': shared, 'pos_order_uuid': str(uuid.uuid4()),
                     'pos_order_id': False, 'split_seating': False})  # notifies every POS

        # Clear any stale child tables left merged under the chosen tables from an earlier
        # visit so only the host's newly chosen tables are linked together. Never at a shared
        # table (the merge belongs to the party already seated there, e.g. 7 guests at 4 + 4
        # whose spare seat this guest takes), nor when the party needs the merged seats.
        own_seats = tables.mapped('seats')
        stale_children = Table.browse()
        if not shared and all(own_seats) and sum(own_seats) >= party:
            stale_children = Table.search([
                ('parent_id', 'in', tables.ids),
                ('id', 'not in', tables.ids),
            ])
        unmerged = list(released)
        for child in stale_children:
            child.set_parent_id(None, None, config.id)
            unmerged.append({'id': child.id, 'parent_id': None, 'parent_side': None})

        merged = []
        extras = tables - main
        if extras:
            # Standard POS table merge: the extra tables become children of the main table.
            for index, extra in enumerate(extras):
                side = _MERGE_SIDES[index % len(_MERGE_SIDES)]
                extra.set_parent_id(main.id, side, config.id)
                merged.append({'id': extra.id, 'parent_id': main.id, 'parent_side': side})
            numbers = ' + '.join(str(n) for n in tables.mapped('table_number'))
            message = _("%(token)s seated at tables %(tables)s.", token=entry.token, tables=numbers)
        elif shared:
            message = _("%(token)s seated at shared table %(table)s.", token=entry.token, table=main.table_number)
        else:
            message = _("%(token)s seated at table %(table)s.", token=entry.token, table=main.table_number)
        res = result(True, message, 'seated', main.id, shared, tables.ids, merged, unmerged)
        res['order_uuid'] = entry.sudo().pos_order_uuid
        return res

    @api.model
    def pos_seat_guest_split(self, config_id, entry_id, expected_state, parts):
        """Seat a waiting party willing to share across several tables (Waiting -> Seated).

        ``parts`` is ``[{'table_id': int, 'guests': int}, ...]`` (the first part is the main
        table): the host's split, usually the server's suggestion (``splits`` of
        ``get_seatable_tables``), possibly changed by the host.

        Same safety as ``pos_seat_guest``: the entry row is locked and must still be waiting,
        every table row is locked in id order, and every part is re-checked now, under the
        locks, against the guest (never trusted from the browser):

        * only a party that accepted to share, at least 2 tables, one part per table;
        * every part seats at least one guest and the parts add up to exactly the party;
        * each table is one of this POS's tables with that many seats still free for this
          group (``split_seats``: a free table, or the free seats at a table other guests use,
          never a private party's table), on the guest's preferred floor when it is honoured.

        Each part gets its own POS order uuid: the part's order never lands on, or is merged
        into, the order of the other guests at that table. The tables are NOT merged (other
        guests sit there). Returns the ``pos_seat_guest`` result plus ``split_parts``:
        ``[{'table_id', 'table_number', 'guests', 'order_uuid'}]``.
        """
        config = self.env['pos.config'].browse(int(config_id)).exists()
        if not config:
            raise ValidationError(_("This Point of Sale no longer exists."))
        config.check_access('read')
        entry = self.browse(int(entry_id)).exists()

        def result(ok, message, state, split_parts=None, unmerged=None):
            parts_out = split_parts or []
            return {
                'ok': ok, 'message': message, 'state': state,
                'table_id': parts_out[0]['table_id'] if parts_out else False,
                'table_ids': [p['table_id'] for p in parts_out],
                'shared': bool(parts_out), 'split': bool(parts_out), 'split_parts': parts_out,
                'merged_tables': [],
                'unmerged_tables': unmerged or [],
                'order_uuid': parts_out[0]['order_uuid'] if parts_out else False,
                'tables': self.get_seatable_tables(
                    config.id, entry.id if entry and entry.config_id == config else False),
                'queue': self.get_pos_queue(config.id),
            }

        if not entry or entry.config_id != config:
            return result(False, _("This waitlist entry no longer exists."), False)
        entry.check_access('write')

        self.flush_model(['state'])
        self.env.cr.execute(
            "SELECT state FROM pos_waitlist_entry WHERE id = %s FOR UPDATE", (entry.id,))
        current = self.env.cr.fetchone()[0]
        entry.invalidate_recordset(['state'])
        labels = dict(STATE_SELECTION)
        if current != expected_state:
            return result(False, _("%(token)s was already updated on another terminal: it is now %(state)s.",
                                   token=entry.token, state=labels[current]), current)
        if current != 'waiting':
            return result(False, _("Only waiting guests can be seated (%(token)s is %(state)s).",
                                   token=entry.token, state=labels[current]), current)
        if entry.share_table != 'share':
            return result(False, _("%s asked for a private table: the group cannot be split across tables.",
                                   entry.token), current)

        try:
            wanted = [(int(p['table_id']), int(p['guests'])) for p in parts or []]
        except (KeyError, TypeError, ValueError):
            return result(False, _("This split is no longer valid. Choose the tables again."), current)
        table_ids = [t for t, _g in wanted]
        if len(wanted) < 2:
            return result(False, _("Choose at least two tables to split the group."), current)
        if len(set(table_ids)) != len(table_ids):
            return result(False, _("Each table can appear only once in a split."), current)
        if any(g < 1 for _t, g in wanted):
            return result(False, _("Every table of a split must seat at least one guest."), current)
        party = max(entry.party_size, 1)
        total = sum(g for _t, g in wanted)
        if total != party:
            return result(False, _("The split seats %(total)s guests for a party of %(party)s: "
                                   "adjust the guests per table.", total=total, party=party), current)

        Table = self.env['restaurant.table'].sudo()
        tables = Table.browse(table_ids)
        seatable = self._seatable_tables(config)
        seatable |= seatable.browse(list(self._merged_tables(seatable)[1]))  # merged ones too
        if len(tables.exists()) != len(tables) or tables - seatable:
            return result(False, _("This table is no longer available on this Point of Sale."), current)
        for locked_id in sorted(tables.ids):
            self.env.cr.execute(
                "UPDATE restaurant_table SET write_date = write_date WHERE id = %s", (locked_id,))
        rows = {r['id']: r for r in entry._match_my_tables()}
        for table_id, guests in wanted:
            row = rows.get(table_id)
            table = Table.browse(table_id)
            if not row:
                return result(False, _("This table is no longer available on this Point of Sale."), current)
            if row['status'] == MATCH_OTHER_FLOOR:
                return result(False, _("Table %(table)s: %(reason)s", table=table.table_number,
                                       reason=row['reason']), current)
            if row['split_seats'] < guests:
                if not row['split_seats']:
                    message = _("Table %(table)s has no free seats for this group. %(reason)s",
                                table=table.table_number, reason=row['reason'])
                else:
                    message = _("Table %(table)s has only %(free)s seats free for this group, not %(guests)s.",
                                table=table.table_number, free=row['split_seats'], guests=guests)
                return result(False, message, current)

        # A merge left over from a finished visit: those tables are free on their own.
        released = self._release_stale_merges(tables, config)
        split_parts = [{'table_id': table_id, 'table_number': Table.browse(table_id).table_number,
                        'guests': guests, 'order_uuid': str(uuid.uuid4())} for table_id, guests in wanted]
        entry.sudo().seat_ids.unlink()  # parts of an earlier split seating (entry reopened)
        entry.write({
            'state': 'seated', 'table_id': table_ids[0], 'table_ids': [fields.Command.set(table_ids)],
            'shared_seating': True, 'split_seating': True,
            'pos_order_uuid': split_parts[0]['order_uuid'], 'pos_order_id': False,
            'seat_ids': [
                fields.Command.create({'sequence': index, 'table_id': p['table_id'], 'guests': p['guests'],
                                       'pos_order_uuid': p['order_uuid']})
                for index, p in enumerate(split_parts)],
        })  # notifies every POS
        where = ', '.join(_("%(guests)s at Table %(table)s", guests=p['guests'], table=p['table_number'])
                          for p in split_parts)
        return result(True, _("%(token)s seated as a split group: %(where)s.", token=entry.token, where=where),
                      'seated', split_parts, released)

    @api.model
    def get_split_group(self, config_id, order_uuid):
        """The split group an open POS order belongs to, for the POS "Group Orders" dialog (RPC).

        Only that group's parts are returned (never the orders of other guests sharing those
        tables), so the host can only open or merge this group's own orders. ``False`` when
        the order is not part of a split group of this POS that is still at its tables.
        """
        config = self.env['pos.config'].browse(int(config_id))
        config.check_access('read')
        part = self.env['pos.waitlist.seat'].sudo().search([
            ('pos_order_uuid', '=', order_uuid), ('entry_id.config_id', '=', config.id),
            ('entry_id.split_seating', '=', True), ('entry_id.state', '=', 'seated'),
        ], limit=1)
        if not part:
            # The order the others were merged into keeps its own uuid: still found above.
            return False
        entry = part.entry_id
        if not entry._seating_active():
            return False
        result = []
        for p in entry._split_parts():
            order = p._part_order()
            result.append({
                'table_id': p.table_id.id,
                'table_number': p.table_id.table_number,
                'guests': p.guests,
                'order_uuid': p.pos_order_uuid,
                'order_state': order.state if order else False,  # False: not on the server yet
            })
        return {
            'entry_id': entry.id,
            'token': entry.token,
            'guest_name': entry.guest_name,
            'party_size': entry.party_size,
            'partner_id': entry.partner_id.id or False,
            'parts': result,
        }

    @api.model
    def get_split_order_uuids(self, config_id):
        """Order uuids of every split group of this POS still at its tables (RPC). The POS
        shows its "Group Orders" button only on these orders."""
        config = self.env['pos.config'].browse(int(config_id))
        config.check_access('read')
        entries = self.sudo().search([
            ('config_id', '=', config.id), ('state', '=', 'seated'), ('split_seating', '=', True),
            ('end_time', '>=', fields.Datetime.now() - timedelta(days=1)),
        ])
        return [uuid_ for entry in entries if entry._seating_active()
                for uuid_ in entry._split_parts().mapped('pos_order_uuid') if uuid_]

    # ------------------------------------------------------------------
    # POS integration (data + events)
    # ------------------------------------------------------------------
    def _pos_payload(self):
        share_labels = dict(SHARE_TABLE_SELECTION)
        # One queue replay per POS for all its entries (not one per entry).
        estimates = {config: self._queue_wait_estimates(config)
                     for config in self.filtered(lambda e: e.state == 'waiting').config_id}
        result = []
        for entry in self:
            data = {f: entry[f] for f in _POS_FIELDS}
            data['join_time'] = fields.Datetime.to_string(entry.join_time)
            data['id'] = entry.id
            data['tags'] = entry.tag_ids.mapped('name')
            data['position'] = entry.position
            data.update(entry._get_wait_info(estimates.get(entry.config_id, {})))
            data['preferred_floor_id'] = entry.sudo().preferred_floor_id.id or False
            data['partner_id'] = entry.sudo().partner_id.id or False
            data['guest_note'] = entry.guest_note or ''
            data['floor_pref_label'] = entry._floor_label()
            data['share_table_label'] = share_labels.get(entry.share_table, '')
            data['share_table_short'] = _(SHARE_TABLE_SHORT.get(entry.share_table, ''))  # noqa: INT001
            data['allowed_states'] = list(STATE_TRANSITIONS.get(entry.state, ()))
            result.append(data)
        return result

    @api.model
    def get_pos_queue(self, config_id):
        """Active queue + server clock for the POS Waitlist screen (RPC).

        ``server_time`` lets the POS compute "waited" times without trusting the
        terminal's own clock.
        """
        entries = self.get_active_entries(config_id)
        return {
            'entries': entries,
            # Orders of split groups still at their tables: the POS offers "Group Orders" there.
            'split_order_uuids': self.get_split_order_uuids(config_id),
            'enabled': self.env['pos.config'].sudo().browse(config_id).enable_qr_self_join,
            'server_time': fields.Datetime.to_string(fields.Datetime.now()),
        }

    def _notify_pos(self, event, payload=True):
        """Tell every screen showing these entries that they changed (best effort).

        The server-side record stays the single source of truth; this only says "reload":
        * POS Waitlist screens of the entry's config: bus event on the POS config channel
          (they reload the queue with get_pos_queue).
        * Backend Waitlist menu (list / form): bus event on the POS User group channel,
          which every POS user's backend tab is subscribed to (they reload the view).
        * Customer Track My Waitlist: polls /waitlist/s/<token>/json, nothing to push.
        """
        for config in self.sudo().config_id:
            entries = self.filtered(lambda e: e.config_id == config)
            try:
                config._notify(event, {'entries': entries._pos_payload() if payload else []})
            except Exception:  # noqa: BLE001 - the bus must never block a guest from joining
                pass
        self._notify_backend()

    def _notify_backend(self):
        """Ping open backend Waitlist views. Ids only: views re-read with the user's rights."""
        group = self.env.ref('point_of_sale.group_pos_user', raise_if_not_found=False)
        if not group or not self:
            return
        try:
            self.env['bus.bus'].sudo()._sendone(group, EVENT_BACKEND, {
                'entry_ids': self.ids,
                'company_ids': self.sudo().company_id.ids,
            })
        except Exception:  # noqa: BLE001 - never block a status change on the bus
            pass

    def unlink(self):
        # Deleted from the back office: every POS / backend view drops it right away.
        self.sudo().exists()._notify_pos(EVENT_UPDATED, payload=False)
        return super().unlink()

    @api.model
    def get_active_entries(self, config_id):
        """Active queue of one POS, for the POS / host screens (RPC)."""
        config = self.env['pos.config'].browse(config_id)
        config.check_access('read')
        entries = self.search([('config_id', '=', config.id), ('state', 'in', ACTIVE_STATES)])
        return entries._pos_payload()
