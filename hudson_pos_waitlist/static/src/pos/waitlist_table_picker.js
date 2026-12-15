import { Component, proxy, t, useProps, onWillStart } from "@odoo/owl";
import { Dialog } from "@web/core/dialog/dialog";
import { usePos } from "@point_of_sale/app/hooks/pos_hook";
import { _t } from "@web/core/l10n/translation";

// Server statuses (pos.waitlist.entry._match_tables_full). These seat the whole party alone.
const SELECTABLE = ["match", "shared"];
// Only free tables can be combined for one party (merged under the first one). A too-small
// table is only usable combined: never offered alone.
const COMBINABLE = ["match", "too_small"];

/**
 * Pick existing POS table(s) for a waiting guest (Waiting -> Seated). The host always chooses.
 *
 * The picker answers "what is the closest suitable seating arrangement right now?": the
 * server ranks every arrangement that seats the whole party (one table, a shared table for a
 * guest willing to share, or free tables of one floor combined) by capacity fit, then fewer
 * tables, own table before shared, hints, then nearest on the floor plan. They are listed as
 * "Recommended" above the floor plan; an arrangement short of seats is never offered.
 *
 * Floors and tables come from the server on every refresh (pos.waitlist.entry
 * get_seatable_tables), so a floor or table created / renamed after this POS session opened
 * is offered too. Each table is rated by the server against the guest in this order: party
 * size, availability (open orders + waitlist holds), preferred floor (only when it can seat
 * the party), table sharing, then hints from the guest's tags / note. Suitable tables come
 * first, too-small and shared ones are marked, occupied tables and tables on another floor
 * than the guest asked for are shown but cannot be picked. A table with an unsynced open
 * order on this terminal is treated as occupied too.
 *
 * A party larger than every free table can be seated at several free tables of one floor:
 * the server suggests a combination, and the host may also add tables one by one while the
 * selection is still too small. The server re-checks and merges them like the floor plan.
 *
 * Split group (party willing to share only): when nothing seats the whole party together, the
 * picker opens in split mode with the server's suggested split (e.g. 2 + 3 + 3 over the free
 * seats of three tables, some already used by other guests). The host may keep it, change the
 * guests per table, or add / remove tables (each table up to its seats still free for this
 * group). Every part gets its own order; the tables are not merged.
 */
export class WaitlistTablePicker extends Component {
    static template = "hudson_pos_waitlist.WaitlistTablePicker";
    static components = { Dialog };
    props = useProps({
        entry: t.object(),
        onSeated: t.function().optional(() => {}),
        close: t.function(),
    });

    setup() {
        this.pos = usePos();
        this.state = proxy({
            loading: true,
            floorId: null,
            selected: [], // table ids, the first one is the main table
            matches: {}, // table id -> server row {status, reason, free_seats, ...}
            floors: [], // server floors [{id, name, sequence}]
            arrangements: [], // server ranked arrangements, best first
            preferenceRelaxed: false,
            message: "",
            saving: false,
            // Split group (party willing to share)
            canSplit: false,
            splits: [], // server suggested splits, best first
            splitMode: false,
            splitTouched: false, // the host chose the mode: refreshes do not switch it back
            split: [], // [{table_id, guests}] in the host's order, the first part is the main table
        });
        onWillStart(() => this.refresh());
    }

    get title() {
        const { token, guest_name } = this.props.entry;
        return _t("Choose a table for %(token)s · %(guest)s", { token, guest: guest_name });
    }

    get partySize() {
        return this.props.entry.party_size || 1;
    }

    /**
     * The guest as the live queue sees it now. The queue is refreshed over the bus on every
     * change (POS, back office, guest), so a guest cancelled elsewhere while this picker is
     * open is noticed here at once.
     */
    get liveEntry() {
        return this.pos.waitlist.entries.find((e) => e.id === this.props.entry.id);
    }

    get stillWaiting() {
        return this.liveEntry?.state === "waiting";
    }

    get staleMessage() {
        const live = this.liveEntry;
        return live
            ? _t("%(token)s is now %(state)s on another screen.", {
                  token: live.token,
                  state: live.state,
              })
            : _t("%s is no longer on the waitlist (updated on another screen).", this.props.entry.token);
    }

    get guestNote() {
        return (this.liveEntry || this.props.entry).guest_note || "";
    }

    get guestTags() {
        return (this.liveEntry || this.props.entry).tags || [];
    }

    get preferredFloorId() {
        return this.props.entry.preferred_floor_id || false;
    }

    /** The preferred floor is honoured only when it can seat the party (server decision). */
    get preferenceHonoured() {
        return Boolean(this.preferredFloorId) && !this.state.preferenceRelaxed;
    }

    get preferredFloorName() {
        return this.props.entry.floor_pref_label || "";
    }

    get floors() {
        // The guest's preferred floor first, then the POS order.
        return [...this.state.floors].sort(
            (a, b) =>
                (b.id === this.preferredFloorId) - (a.id === this.preferredFloorId) ||
                (a.sequence || 0) - (b.sequence || 0) ||
                a.id - b.id
        );
    }

    get currentFloor() {
        return this.floors.find((f) => f.id === this.state.floorId) || this.floors[0];
    }

    isPreferred(floor) {
        return Boolean(this.preferredFloorId) && floor.id === this.preferredFloorId;
    }

    isOtherFloor(floor) {
        return this.preferenceHonoured && floor?.id !== this.preferredFloorId;
    }

    /** Server status, downgraded to "busy" when this terminal has an unsynced order there. */
    status(row) {
        if (!row) {
            return "hidden";
        }
        if (
            (row.status === "match" || row.status === "too_small") &&
            this.pos.waitlistTableHasLocalOrder({ id: row.id })
        ) {
            return "busy";
        }
        return row.status;
    }

    reason(row) {
        if (this.status(row) === "busy" && row.status !== "busy") {
            return _t("Table %s has an open order on this terminal.", row.table_number);
        }
        return row.reason || "";
    }

    /** Seats the whole party on its own. */
    isSelectable(row) {
        return SELECTABLE.includes(this.status(row));
    }

    isCombinable(row) {
        return COMBINABLE.includes(this.status(row)) && Boolean(row.seats);
    }

    /**
     * Another party's table with seats still free, too few for this whole party: a party
     * willing to share can still take those seats (the group is split, see startSplitWith).
     * A private party's table, a full table and a table with an unsynced order here are not.
     */
    isPartlyFree(row) {
        return this.state.canSplit && this.status(row) === "busy" && this.isSplittable(row);
    }

    /** May be tapped: alone, as part of a combination, or (sharing party) as part of a split. */
    isPickable(row) {
        return this.isSelectable(row) || this.isCombinable(row) || this.isPartlyFree(row);
    }

    /** Seats a guest takes at this table now (free seats of a shared table). */
    availableSeats(row) {
        return this.status(row) === "shared" ? row.free_seats : row.seats;
    }

    isSelected(row) {
        return this.state.selected.includes(row.id);
    }

    /** Every table of the floor, best first (server rank). */
    tablesOf(floor) {
        if (!floor) {
            return [];
        }
        return Object.values(this.state.matches)
            .filter((row) => row.floor_id === floor.id)
            .sort((a, b) => this.isSelectable(b) - this.isSelectable(a) || a.rank - b.rank);
    }

    /**
     * Tables drawn in the grid: free tables, and (guest willing to share) tables other guests
     * use that still have seats for this party. Fully occupied tables are left out to keep
     * the picker short; a table is back here as soon as its order is paid (server refresh).
     */
    visibleTables(floor) {
        return this.tablesOf(floor).filter(
            (row) =>
                this.isTableActive(row) ||
                (this.state.splitMode ? this.isSplittable(row) : this.isPickable(row)) ||
                (row.status === "other_floor" && !row.occupied)
        );
    }

    /** "1 seat available" / "3 seats available" at a table other guests already use. */
    seatsAvailableLabel(row) {
        const free = this.state.splitMode ? this.splitSeats(row) : row.free_seats;
        return free === 1 ? _t("1 seat available") : _t("%s seats available", free);
    }

    availableTables(floor) {
        return this.tablesOf(floor).filter((row) => this.isPickable(row));
    }

    availableCount(floor) {
        return this.availableTables(floor).length;
    }

    suitableCount(floor) {
        return this.tablesOf(floor).filter((r) => ["match", "shared"].includes(this.status(r))).length;
    }

    get selectedRows() {
        return this.state.selected.map((id) => this.state.matches[id]).filter(Boolean);
    }

    /** Seats of the selection; 0 when a table has no seat count (treated as big enough). */
    get selectedSeats() {
        const rows = this.selectedRows;
        if (rows.some((r) => !r.seats)) {
            return 0;
        }
        return rows.reduce((sum, r) => sum + this.availableSeats(r), 0);
    }

    /** The selection seats the whole party: one suitable table, or free tables that add up. */
    get selectionFits() {
        const rows = this.selectedRows;
        if (rows.length === 1) {
            return this.isSelectable(rows[0]);
        }
        return (
            rows.length > 1 &&
            rows.every((r) => this.isCombinable(r) && r.floor_id === rows[0].floor_id) &&
            (!this.selectedSeats || this.selectedSeats >= this.partySize)
        );
    }

    get canConfirm() {
        if (this.state.splitMode) {
            return this.splitFits && !this.state.saving && this.stillWaiting;
        }
        return this.selectionFits && !this.state.saving && this.stillWaiting;
    }

    // ------------------------------------------------------------------
    // Split group
    // ------------------------------------------------------------------
    /** Seats this group can take at the table in a split (server), 0 when not usable. */
    splitSeats(row) {
        if (!row || !row.split_seats) {
            return 0;
        }
        // A free table with an unsynced order on this terminal: its guests are unknown here.
        if (this.status(row) === "busy" && row.status !== "busy") {
            return 0;
        }
        return row.split_seats;
    }

    isSplittable(row) {
        return this.splitSeats(row) > 0;
    }

    splitPart(row) {
        return this.state.split.find((p) => p.table_id === row.id);
    }

    get splitRows() {
        return this.state.split
            .map((p) => ({ part: p, row: this.state.matches[p.table_id] }))
            .filter((x) => x.row);
    }

    get splitTotal() {
        return this.state.split.reduce((sum, p) => sum + p.guests, 0);
    }

    get splitRemaining() {
        return this.partySize - this.splitTotal;
    }

    /** Two tables or more, every part within its free seats, exactly the whole party. */
    get splitFits() {
        const rows = this.splitRows;
        return (
            rows.length >= 2 &&
            rows.length === this.state.split.length &&
            rows.every(({ part, row }) => part.guests >= 1 && part.guests <= this.splitSeats(row)) &&
            this.splitTotal === this.partySize
        );
    }

    get splitStatusLabel() {
        const remaining = this.splitRemaining;
        if (this.state.split.length < 2) {
            return _t("Choose at least two tables.");
        }
        if (remaining > 0) {
            return _t("%s guest(s) still to place: add a table or raise a count.", remaining);
        }
        if (remaining < 0) {
            return _t("%s guest(s) too many: lower a count.", -remaining);
        }
        return "";
    }

    splitTitle(split) {
        return split.table_numbers
            .map((n, i) => _t("%(guests)s at Table %(table)s", { guests: split.guests[i], table: n }))
            .join(" · ");
    }

    splitDetail(split) {
        const floors = split.floor_names?.length > 1 ? " · " + split.floor_names.join(" + ") : "";
        return (
            _t("%(parts)s free · Total: %(total)s free", {
                parts: split.available.join(" + "),
                total: split.seats,
            }) + floors
        );
    }

    isSplitSelected(split) {
        const current = this.state.split;
        return (
            this.state.splitMode &&
            current.length === split.table_ids.length &&
            split.table_ids.every((id, i) => current.some((p) => p.table_id === id && p.guests === split.guests[i]))
        );
    }

    selectSplit(split) {
        this.state.split = split.table_ids.map((id, i) => ({ table_id: id, guests: split.guests[i] }));
        this.state.floorId = split.floor_id;
        this.state.message = "";
    }

    /**
     * Switch tab. The tables already picked follow the host: one table that seats the whole
     * party becomes the "Seat together" choice, the picked tables become the split.
     */
    setSplitMode(on) {
        if (on && !this.state.splitMode) {
            const rows = this.selectedRows.filter((r) => this.isSplittable(r));
            if (rows.length && !this.state.split.length) {
                this.state.split = this._splitFor(rows);
            }
        } else if (!on && this.state.splitMode) {
            this._syncTogetherFromSplit();
        }
        this.state.splitMode = on;
        this.state.splitTouched = true;
        this.state.message = "";
    }

    /** Guests per table for these tables: everyone placed, at least one guest per table. */
    _splitFor(rows) {
        let remaining = this.partySize;
        const parts = [];
        rows.forEach((r, index) => {
            const left = rows.length - index - 1; // tables after this one keep 1 guest each
            const guests = Math.max(1, Math.min(this.splitSeats(r), remaining - left));
            parts.push({ table_id: r.id, guests });
            remaining -= guests;
        });
        return parts;
    }

    /** One table left in the split that seats the whole party: it is the "together" choice. */
    _syncTogetherFromSplit() {
        const rows = this.splitRows.map(({ row }) => row);
        if (rows.length === 1 && this.isSelectable(rows[0])) {
            this.state.selected = [rows[0].id];
        }
    }

    /** Back to a single table that seats the whole party: switch to "Seat together". */
    _autoTogether() {
        if (this.state.split.length !== 1) {
            return;
        }
        const row = this.state.matches[this.state.split[0].table_id];
        if (row && this.isSelectable(row)) {
            this.state.selected = [row.id];
            this.state.split = [];
            this.state.splitMode = false;
            this.state.splitTouched = true;
            this.state.message = "";
        }
    }

    /** Tap a table in split mode: add it (with as many guests as still fit) or remove it. */
    toggleSplitTable(row) {
        if (this.splitPart(row)) {
            this.state.split = this.state.split.filter((p) => p.table_id !== row.id);
            this._autoTogether();
            return;
        }
        if (!this.state.split.length && this.isSelectable(row)) {
            // A single table that seats the whole party: that is seating together.
            this.state.selected = [row.id];
            this.state.splitMode = false;
            this.state.splitTouched = true;
            this.state.message = "";
            return;
        }
        if (!this.isSplittable(row)) {
            this.state.message = this.reason(row) || _t("Table %s has no free seats for this group.", row.table_number);
            return;
        }
        this.state.message = "";
        const guests = Math.max(1, Math.min(this.splitSeats(row), this.splitRemaining));
        this.state.split = [...this.state.split, { table_id: row.id, guests }];
    }

    changeSplitGuests(tableId, delta) {
        const part = this.state.split.find((p) => p.table_id === tableId);
        const row = this.state.matches[tableId];
        if (!part || !row) {
            return;
        }
        part.guests = Math.max(1, Math.min(this.splitSeats(row), part.guests + delta));
    }

    removeSplitPart(tableId) {
        this.state.split = this.state.split.filter((p) => p.table_id !== tableId);
        this._autoTogether();
    }

    onTableClick(row) {
        if (this.state.splitMode) {
            this.toggleSplitTable(row);
        } else {
            this.selectTable(row);
        }
    }

    isTableEnabled(row) {
        return this.state.splitMode ? this.isSplittable(row) || Boolean(this.splitPart(row)) : this.isPickable(row);
    }

    isTableActive(row) {
        return this.state.splitMode ? Boolean(this.splitPart(row)) : this.isSelected(row);
    }

    get selectionLabel() {
        const rows = this.selectedRows;
        if (!rows.length) {
            return "";
        }
        const numbers = rows.map((r) => r.table_number).join(" + ");
        const label = rows.length > 1 ? _t("Tables %s", numbers) : _t("Table %s", numbers);
        return this.selectedSeats
            ? _t("%(tables)s · %(seats)s seats for %(party)s guests", {
                  tables: label,
                  seats: this.selectedSeats,
                  party: this.partySize,
              })
            : label;
    }

    /** Server-ranked arrangements, still valid on this terminal (no unsynced local order). */
    get arrangements() {
        return this.state.arrangements.filter((a) => {
            const rows = a.table_ids.map((id) => this.state.matches[id] || null);
            return rows.length === 1
                ? this.isSelectable(rows[0])
                : rows.every((row) => this.isCombinable(row));
        });
    }

    isArrangementSelected(arrangement) {
        const selected = this.state.selected;
        return (
            selected.length === arrangement.table_ids.length &&
            arrangement.table_ids.every((id) => selected.includes(id))
        );
    }

    arrangementTitle(arrangement) {
        const numbers = arrangement.table_numbers.join(" + ");
        return arrangement.table_ids.length > 1 ? _t("Tables %s", numbers) : _t("Table %s", numbers);
    }

    /** Why it suits the guest: occupancy / available seats per table and the total. */
    arrangementDetail(arrangement) {
        if (arrangement.table_ids.length > 1) {
            return _t("%(parts)s available · Total: %(total)s available", {
                parts: arrangement.available.join(" + "),
                total: arrangement.seats,
            });
        }
        if (!arrangement.capacity[0]) {
            return _t("Seats not set");
        }
        // A shared table too: only the seats available, no occupancy details.
        return _t("%s seats available", arrangement.available[0]);
    }

    arrangementFit(arrangement) {
        if (!arrangement.seats) {
            return "";
        }
        return arrangement.spare ? _t("%s spare", arrangement.spare) : _t("Exact fit");
    }

    /** Seats line of a table tile: capacity, or occupied / capacity. */
    tableSeatsLabel(row) {
        if (!row.seats) {
            return "";
        }
        if (row.occupied) {
            return _t("%(occupied)s / %(seats)s occupied", { occupied: row.occupied, seats: row.seats });
        }
        return _t("%s seats", row.seats);
    }

    _applyTables(data) {
        const matches = {};
        (data?.tables || []).forEach((row, index) => {
            matches[row.id] = { ...row, rank: index };
        });
        this.state.matches = matches;
        this.state.floors = data?.floors || [];
        this.state.arrangements = data?.arrangements || [];
        this.state.preferenceRelaxed = Boolean(data?.preference_relaxed);
        // Drop selected tables that are gone or can no longer be picked.
        this.state.selected = this.state.selected.filter((id) => this.isPickable(matches[id]));
        this.state.canSplit = Boolean(data?.can_split);
        this.state.splits = data?.splits || [];
        // Split parts whose table is gone / full now: dropped, the others capped to the seats left.
        this.state.split = this.state.split
            .filter((p) => this.isSplittable(matches[p.table_id]))
            .map((p) => ({ ...p, guests: Math.min(p.guests, this.splitSeats(matches[p.table_id])) }));
        if (!this.state.canSplit) {
            this.state.splitMode = false;
            this.state.split = [];
        } else if (!this.state.splitTouched) {
            // Nothing seats the whole party together but a split does: start in split mode
            // without auto-selecting extra tables so the host picks only what they want.
            const splitOnly = !this.arrangements.length && this.state.splits.length > 0;
            this.state.splitMode = splitOnly;
        }
    }

    async refresh() {
        this.state.loading = true;
        try {
            this._applyTables(await this.pos.loadSeatableTables(this.props.entry));
        } catch {
            this.state.message = _t("Could not load table availability. Check the connection.");
        } finally {
            this.state.loading = false;
        }
        this._pickDefaultFloor();
    }

    _pickDefaultFloor() {
        if (this.state.splitMode) {
            const firstId = this.state.split[0]?.table_id || this.state.splits[0]?.table_ids?.[0];
            const first = this.state.matches[firstId];
            if (first) {
                this.state.floorId = first.floor_id;
                return;
            }
        }
        if (this.state.floorId && this.availableCount(this.currentFloor)) {
            return;
        }
        const preferred = this.preferenceHonoured && this.floors.find((f) => this.isPreferred(f));
        const top = this.arrangements[0];
        const best =
            preferred ||
            (top && this.floors.find((f) => f.id === top.floor_id)) ||
            this.floors.find((f) => this.suitableCount(f)) ||
            this.floors.find((f) => this.availableCount(f));
        this.state.floorId = (best || this.floors[0])?.id || null;
    }

    selectFloor(floor) {
        this.state.floorId = floor.id;
        // A combination never spans floors (a split may: the server allows it only when the
        // guest has no honoured floor preference).
        if (!this.state.splitMode && this.selectedRows.some((r) => r.floor_id !== floor.id)) {
            this.state.selected = [];
        }
    }

    /**
     * Tap a table: select it, or unselect it. While the current selection is too small for
     * the party, tapping another free table of the same floor adds it (combined tables);
     * otherwise the tap replaces the selection, as with a single table. A too-small table
     * starts a combination: Seat stays disabled until the selection holds the whole party.
     */
    selectTable(row) {
        if (this.isPartlyFree(row)) {
            this.startSplitWith(row);
            return;
        }
        if (!this.isPickable(row)) {
            this.state.message = this.reason(row);
            return;
        }
        this.state.message = "";
        if (this.isSelected(row)) {
            this.state.selected = this.state.selected.filter((id) => id !== row.id);
            return;
        }
        const current = this.selectedRows;
        // Party willing to share, a table already picked, another table tapped: the host is
        // seating the group across different tables, so switch to "Split across tables".
        if (
            this.state.canSplit &&
            current.length &&
            this.isSplittable(row) &&
            current.every((r) => this.isSplittable(r)) &&
            current.length + 1 <= this.partySize
        ) {
            this.state.split = this._splitFor([...current, row]);
            this.state.selected = [];
            this.state.splitMode = true;
            this.state.splitTouched = true;
            return;
        }
        const canAdd =
            current.length &&
            !this.selectionFits &&
            this.isCombinable(row) &&
            current.every((r) => this.isCombinable(r) && r.floor_id === row.floor_id);
        this.state.selected = canAdd ? [...this.state.selected, row.id] : [row.id];
    }

    /**
     * A sharing party tapped a partly occupied table it does not fit at alone: switch to a
     * split that uses its free seats. Free tables already picked (still short of the party)
     * stay in the split first, so the main table remains the party's own; the host then adds
     * tables or adjusts the counts for the guests still to place.
     */
    startSplitWith(row) {
        const rows = this.selectionFits ? [row] : [...this.selectedRows, row];
        let remaining = this.partySize;
        const split = [];
        for (const r of rows) {
            const seats = this.splitSeats(r);
            if (seats && remaining > 0) {
                const guests = Math.min(seats, remaining);
                split.push({ table_id: r.id, guests });
                remaining -= guests;
            }
        }
        this.state.split = split;
        this.state.selected = [];
        this.state.splitMode = true;
        this.state.splitTouched = true;
        this.state.message = "";
    }

    selectArrangement(arrangement) {
        this.state.floorId = arrangement.floor_id;
        this.state.selected = [...arrangement.table_ids];
        this.state.message = "";
    }

    clearSelection() {
        this.state.selected = [];
    }

    async confirmSplit(openOrder) {
        if (!this.splitFits || this.state.saving || !this.stillWaiting) {
            this.state.message = this.splitStatusLabel || this.state.message;
            return;
        }
        this.state.saving = true;
        let result;
        try {
            result = await this.pos.seatWaitlistSplit(this.props.entry, this.state.split);
        } catch (error) {
            this.state.message =
                error?.data?.message || _t("The group could not be seated. Check the connection and try again.");
            await this.refresh();
            return;
        } finally {
            this.state.saving = false;
        }
        if (result.ok) {
            this.props.close();
            this.props.onSeated({ openOrder, tableId: result.table_id, tableIds: result.table_ids });
            // Every part needs its own order now (opening a shared table later from the floor
            // plan would show the other party's order); "Seat Only" just does not open it.
            await this.pos.openWaitlistSplit(result, this.props.entry, openOrder);
            return;
        }
        if (result.state !== "waiting") {
            this.props.close();
            return;
        }
        this.state.message = result.message;
        this._applyTables(result.tables);
    }

    async confirm(openOrder) {
        if (this.state.splitMode) {
            return this.confirmSplit(openOrder);
        }
        const rows = this.selectedRows;
        if (!rows.length || this.state.saving || !this.stillWaiting) {
            return;
        }
        const unavailable = rows.find((r) => (rows.length > 1 ? !this.isCombinable(r) : !this.isSelectable(r)));
        if (unavailable) {
            this.state.message = _t("Table %s is no longer available. Choose another table.", unavailable.table_number);
            this.state.selected = [];
            return;
        }
        if (!this.selectionFits) {
            this.state.message = _t("Not enough seats for a party of %s: add another free table.", this.partySize);
            return;
        }
        this.state.saving = true;
        let result;
        try {
            result = await this.pos.seatWaitlistGuest(
                this.props.entry,
                rows.map((r) => r.id)
            );
        } catch (error) {
            this.state.message =
                error?.data?.message || _t("The guest could not be seated. Check the connection and try again.");
            await this.refresh();
            return;
        } finally {
            this.state.saving = false;
        }
        if (result.ok) {
            // Always create & sync the order (so it appears in the Orders tab with the
            // customer and guest count); only navigate to it when "Seat & Open Table" was chosen.
            this.props.close();
            this.props.onSeated({ openOrder, tableId: result.table_id, tableIds: result.table_ids });
            await this.pos.openWaitlistTable(
                result.table_id,
                this.props.entry.party_size,
                result.shared,
                this.props.entry.partner_id,
                result.order_uuid,
                openOrder,
                {
                    entry: this.props.entry,
                    seating: result.shared
                        ? "shared"
                        : (result.table_ids || []).length > 1
                        ? "combined"
                        : "private",
                }
            );
            return;
        }
        if (result.state !== "waiting") {
            // Someone else already seated / cancelled this guest: nothing left to pick.
            this.props.close();
            return;
        }
        this.state.message = result.message;
        this.state.selected = [];
        this._applyTables(result.tables);
    }
}
