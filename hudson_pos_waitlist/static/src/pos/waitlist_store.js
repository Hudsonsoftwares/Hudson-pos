import { patch } from "@web/core/utils/patch";
import { PosStore } from "@point_of_sale/app/services/pos_store";
import { debounce } from "@web/core/utils/timing";
import { _t } from "@web/core/l10n/translation";
import { AlertDialog } from "@web/core/confirmation_dialog/confirmation_dialog";

const WAITLIST_MODEL = "pos.waitlist.entry";
// Bus events sent by pos.waitlist.entry._notify_pos on this POS config's channel.
const WAITLIST_EVENTS = ["waitlist_created", "waitlist_updated"];
// Safety net if a bus message is ever missed (e.g. websocket reconnect).
const FALLBACK_REFRESH_MS = 60000;

function parseServerDatetime(value) {
    // Odoo sends naive UTC "YYYY-MM-DD HH:MM:SS".
    return value ? new Date(value.replace(" ", "T") + "Z").getTime() : 0;
}

patch(PosStore.prototype, {
    async setup() {
        await super.setup(...arguments);
        this.waitlist = {
            enabled: false,
            loaded: false,
            entries: [],
            clockOffset: 0, // server time - terminal time, in ms
            busy: {}, // entry id -> true while a host action is in flight
            splitOrderUuids: new Set(), // orders of split groups still at their tables
        };
        this._waitlistReloadDebounced = debounce(() => this.loadWaitlist(), 250);
        for (const event of WAITLIST_EVENTS) {
            this.data.connectWebSocket(event, () => this._waitlistReloadDebounced());
        }
        this._waitlistTimer = setInterval(() => this.loadWaitlist(), FALLBACK_REFRESH_MS);
        // Never block the POS from opening on the waitlist.
        this.loadWaitlist();
    },

    get waitlistCount() {
        return this.waitlist?.entries.length || 0;
    },

    get showWaitlistButton() {
        return Boolean(this.waitlist && (this.waitlist.enabled || this.waitlistCount));
    },

    waitlistNow() {
        return Date.now() + (this.waitlist?.clockOffset || 0);
    },

    waitlistWaitedMinutes(entry) {
        const joined = parseServerDatetime(entry.join_time);
        return joined ? Math.max(0, Math.floor((this.waitlistNow() - joined) / 60000)) : 0;
    },

    _applyWaitlistQueue(queue) {
        if (!queue) {
            return;
        }
        this.waitlist.entries = queue.entries || [];
        this.waitlist.enabled = Boolean(queue.enabled);
        this.waitlist.splitOrderUuids = new Set(queue.split_order_uuids || []);
        if (queue.server_time) {
            this.waitlist.clockOffset = parseServerDatetime(queue.server_time) - Date.now();
        }
        this.waitlist.loaded = true;
    },

    async loadWaitlist() {
        if (!this.config?.id) {
            return;
        }
        try {
            const queue = await this.data.call(WAITLIST_MODEL, "get_pos_queue", [this.config.id]);
            this._applyWaitlistQueue(queue);
        } catch (error) {
            // Offline or no access: keep the last known queue.
            console.warn("Waitlist: could not load the queue", error);
        }
    },

    /**
     * Host action. The server validates the transition and locks the row; when another
     * terminal got there first it answers ok=false with the latest queue.
     */
    async changeWaitlistState(entry, newState) {
        if (this.waitlist.busy[entry.id]) {
            return false;
        }
        this.waitlist.busy[entry.id] = true;
        try {
            const result = await this.data.call(WAITLIST_MODEL, "pos_change_state", [
                this.config.id,
                entry.id,
                entry.state,
                newState,
            ]);
            this._applyWaitlistQueue(result.queue);
            this.notification.add(result.message, { type: result.ok ? "success" : "warning" });
            return result.ok;
        } catch (error) {
            this.dialog.add(AlertDialog, {
                title: _t("Waitlist"),
                body:
                    error?.data?.message ||
                    _t("The waitlist could not be updated. Check the connection and try again."),
            });
            await this.loadWaitlist();
            return false;
        } finally {
            delete this.waitlist.busy[entry.id];
        }
    },

    /** Only managers on this terminal may switch a guest between private and shared tables. */
    get canChangeWaitlistShare() {
        return this.accessRight?.loggedCashier?._role === "manager";
    },

    /**
     * Manager switches a waiting guest between a private table and a shared one (both ways).
     * The server locks the row and refuses once the guest is no longer waiting.
     */
    async setWaitlistShareTable(entry, shareTable) {
        if (this.waitlist.busy[entry.id]) {
            return false;
        }
        this.waitlist.busy[entry.id] = true;
        try {
            const result = await this.data.call(WAITLIST_MODEL, "pos_set_share_table", [
                this.config.id,
                entry.id,
                shareTable,
            ]);
            this._applyWaitlistQueue(result.queue);
            this.notification.add(result.message, { type: result.ok ? "success" : "warning" });
            return result.ok;
        } catch (error) {
            this.dialog.add(AlertDialog, {
                title: _t("Waitlist"),
                body:
                    error?.data?.message ||
                    _t("The waitlist could not be updated. Check the connection and try again."),
            });
            await this.loadWaitlist();
            return false;
        } finally {
            delete this.waitlist.busy[entry.id];
        }
    },

    /**
     * Server matching of the POS tables against one guest (party size, availability, floor,
     * sharing, hints): {available_ids, busy, tables: [{id, status, reason, ...}], floors,
     * combinations, preferred_floor_id, preference_relaxed}. Floors and tables are the
     * server's current ones, not the ones loaded when this POS session opened.
     */
    async loadSeatableTables(entry = null) {
        const data = await this.data.call(WAITLIST_MODEL, "get_seatable_tables", [
            this.config.id,
            entry?.id || false,
        ]);
        // The server released tables left merged from a visit that is over: this floor plan
        // drops the old merge too (the other terminals reload theirs on FLOOR_PLAN_UPD).
        if (data?.unmerged?.length) {
            await this.applyWaitlistTableMerge(data.unmerged);
        }
        return data;
    },

    /** Same rule the floor plan uses: a table with an open order on this terminal is taken. */
    waitlistTableHasLocalOrder(table) {
        try {
            return this.getTableOrders(table.id).some((order) => !order.finalized);
        } catch {
            return false;
        }
    },

    /**
     * Seat a waiting guest at one existing table, or at several tables combined for a large
     * party (Waiting -> Seated). The server re-checks the entry and every table under a lock;
     * on refusal the result carries fresh availability to pick again.
     */
    async seatWaitlistGuest(entry, tableIds) {
        const ids = (Array.isArray(tableIds) ? tableIds : [tableIds]).filter(Boolean);
        this.waitlist.busy[entry.id] = true;
        try {
            const result = await this.data.call(WAITLIST_MODEL, "pos_seat_guest", [
                this.config.id,
                entry.id,
                entry.state,
                ids.length > 1 ? ids : ids[0] || false,
            ]);
            this._applyWaitlistQueue(result.queue);
            if (result.ok && result.unmerged_tables?.length) {
                await this.applyWaitlistTableMerge(result.unmerged_tables);
            }
            if (result.ok && result.merged_tables?.length) {
                await this.applyWaitlistTableMerge(result.merged_tables);
            }
            this.notification.add(result.message, { type: result.ok ? "success" : "warning" });
            return result;
        } finally {
            delete this.waitlist.busy[entry.id];
        }
    },

    /**
     * Seat a party willing to share across several tables (split group). ``parts`` is
     * ``[{table_id, guests}]``, the first part being the main table. The server re-checks every
     * part under locks; on refusal the result carries fresh availability to pick again.
     */
    async seatWaitlistSplit(entry, parts) {
        this.waitlist.busy[entry.id] = true;
        try {
            const result = await this.data.call(WAITLIST_MODEL, "pos_seat_guest_split", [
                this.config.id,
                entry.id,
                entry.state,
                parts.map((p) => ({ table_id: p.table_id, guests: p.guests })),
            ]);
            this._applyWaitlistQueue(result.queue);
            // A merge left over from a finished visit was cleared: same on this floor plan,
            // so each part's order opens on its own table.
            if (result.ok && result.unmerged_tables?.length) {
                await this.applyWaitlistTableMerge(result.unmerged_tables);
            }
            this.notification.add(result.message, { type: result.ok ? "success" : "warning" });
            return result;
        } finally {
            delete this.waitlist.busy[entry.id];
        }
    },

    /** True when ``order`` belongs to a split group still at its tables. */
    isWaitlistSplitOrder(order) {
        return Boolean(order?.uuid && this.waitlist?.splitOrderUuids?.has(order.uuid));
    },

    /**
     * True for the own order of a waitlist party at a table other parties also use (shared
     * table, or one part of a split group). Such an order is never merged into, or cancelled
     * with, the other orders of its table: each party keeps its own order and bill.
     */
    isWaitlistSeparateOrder(order) {
        if (!order) {
            return false;
        }
        return ["shared", "split"].includes(order.waitlist_seating) || this.isWaitlistSplitOrder(order);
    },

    /** Orders list label: "W-003 · Shared table", "W-005 · Group 2/3", ... ("" otherwise). */
    waitlistOrderLabel(order) {
        if (!order?.waitlist_token) {
            return "";
        }
        const kind = {
            private: _t("Private table"),
            combined: _t("Combined tables"),
            shared: _t("Shared table"),
            split: order.waitlist_part ? _t("Group %s", order.waitlist_part) : _t("Group"),
        }[order.waitlist_seating];
        return kind ? `${order.waitlist_token} · ${kind}` : order.waitlist_token;
    },

    /** Label a waitlist party's order on this terminal at once (the server sets the same). */
    _labelWaitlistOrder(order, entry, seating, part = false) {
        if (!order || !entry) {
            return;
        }
        order.waitlist_token = entry.token || false;
        order.waitlist_seating = seating;
        order.waitlist_part = part || false;
    },

    /**
     * The local order of one part of a split group: the part's own order (by the uuid issued at
     * seating), created on its table when this terminal does not have it yet. Never another
     * party's order on that table.
     */
    async _waitlistPartOrder(part, partnerId, label = null) {
        let order = this.models["pos.order"].getBy("uuid", part.order_uuid);
        if (order) {
            return order;
        }
        let table = this.models["restaurant.table"]?.get(part.table_id);
        if (!table) {
            return null;
        }
        if (table.parent_id) {
            table = table.getParent();
        }
        order = this.addNewOrder({ table_id: table, uuid: part.order_uuid });
        if (label) {
            this._labelWaitlistOrder(order, label.entry, "split", label.part);
        }
        order.setCustomerCount(part.guests);
        order.uiState.guestSetted = true;
        order.uiState.booked = true;
        const partner = await this.getWaitlistPartner(partnerId);
        if (partner) {
            order.setPartner(partner);
        }
        return order;
    },

    /**
     * After seating a split group: one own order per part, on its table, with the part's guest
     * count and the waitlist customer, sent to the server at once (so every terminal, the
     * waitlist and the kitchen know them). With ``open``, the main part's order is opened.
     */
    async openWaitlistSplit(result, entry, open = true) {
        const created = [];
        const parts = result.split_parts || [];
        for (const [index, part] of parts.entries()) {
            const order = await this._waitlistPartOrder(part, entry.partner_id, {
                entry,
                part: `${index + 1}/${parts.length}`,
            });
            if (order) {
                created.push(order);
            }
        }
        if (created.length) {
            try {
                await this.syncAllOrders({ orders: created, force: true });
            } catch (error) {
                // Offline: the orders stay on this terminal and sync later (tables stay held).
                console.warn("Waitlist: could not sync the split group's orders", error);
            }
        }
        if (open && created.length) {
            await this.openWaitlistGroupOrder(created[0]);
        }
    },

    /** Open one order of a split group (its own table, never the other party's order there). */
    async openWaitlistGroupOrder(order) {
        const table = order.table_id;
        if (table) {
            await this.setTable(table, order.uuid);
        }
        this.setOrder(order);
        this.navigate("ProductScreen", { orderUuid: order.uuid });
    },

    /** The split group of ``order`` (server): only this group's parts, never other guests'. */
    async loadWaitlistSplitGroup(order) {
        return await this.data.call(WAITLIST_MODEL, "get_split_group", [this.config.id, order.uuid]);
    },

    /**
     * Merge orders of the same split group into ``destOrder`` with the standard POS merge
     * (``mergeOrders``: lines, kitchen tickets and guest counts move, the merged orders are
     * closed). Only uuids of this group are accepted: the other guests sharing those tables
     * keep their own orders untouched.
     */
    async mergeWaitlistGroupOrders(destOrder, group, sourceUuids) {
        const allowed = new Set(group.parts.map((p) => p.order_uuid));
        const uuids = sourceUuids.filter((u) => allowed.has(u) && u !== destOrder.uuid);
        if (!uuids.length) {
            return 0;
        }
        if (uuids.some((u) => !this.models["pos.order"].getBy("uuid", u))) {
            // Orders opened on another terminal: load the open orders from the server first.
            await this.getServerOrders();
        }
        let merged = 0;
        for (const uuid of uuids) {
            const source = this.models["pos.order"].getBy("uuid", uuid);
            if (!source || source.finalized || source.uuid === destOrder.uuid) {
                continue;
            }
            await this.mergeOrders(source, destOrder);
            merged++;
        }
        if (merged) {
            this.addPendingOrder([destOrder.id]);
            await this.syncAllOrders({ orders: [destOrder] });
        }
        await this.loadWaitlist();
        return merged;
    },

    /**
     * The server already merged the extra tables under the main one. Replay it through the
     * floor plan's own merge call so this terminal's floor plan (and the other devices, via
     * the standard device sync) show one combined table, released when its order is paid.
     */
    async applyWaitlistTableMerge(merges) {
        for (const merge of merges) {
            try {
                await this.data.callRelated("restaurant.table", "set_parent_id", [merge.id], {
                    parent_id: merge.parent_id,
                    parent_side: merge.parent_side,
                    config_id: this.config.id,
                });
            } catch (error) {
                console.warn("Waitlist: could not refresh merged table", merge.id, error);
            }
        }
    },

    /** The guest's res.partner (created / reused at QR join), loaded on demand. */
    async getWaitlistPartner(partnerId) {
        if (!partnerId) {
            return null;
        }
        const known = this.models["res.partner"]?.get(partnerId);
        if (known) {
            return known;
        }
        try {
            const found = await this.data.searchRead("res.partner", [["id", "=", partnerId]]);
            return found?.[0] || null;
        } catch {
            return null; // offline / no access: the order simply opens without a customer
        }
    },

    /**
     * Continue with the normal restaurant flow: open the table exactly as tapping it on the
     * floor plan does (setTableFromUi), so ordering, kitchen, payment are the standard ones.
     *
     * Free table: the guest's own order is created up front the same way setTable would
     * (addNewOrder with the table) carrying the party size, and flagged as "guests set" so the
     * standard guest-count popup does not overwrite the waitlist party size.
     * Shared table: the guest gets their OWN new order on the same table (never the other
     * party's order): separate bills, each paid on its own; the table stays taken until every
     * order on it is paid. The other orders of the table stay reachable from the order list.
     * Combined tables: the main table's order serves the whole party (the others are merged).
     * ``orderUuid`` is issued by the server when seating: it keeps this order separate on sync.
     * The waitlist customer is set on the guest's own order.
     */
    async openWaitlistTable(
        tableId,
        partySize,
        shared = false,
        partnerId = false,
        orderUuid = false,
        open = true,
        label = null
    ) {
        let table = this.models["restaurant.table"]?.get(tableId);
        if (!table) {
            return;
        }
        if (table.parent_id) {
            table = table.getParent();
        }
        const openOrders = this.getTableOrders(table.id).filter((o) => !o.finalized);
        if ((!openOrders.length || shared) && partySize) {
            const data = { table_id: table };
            if (orderUuid && !this.models["pos.order"].getBy("uuid", orderUuid)) {
                data.uuid = orderUuid;
            }
            const order = this.addNewOrder(data);
            if (label) {
                this._labelWaitlistOrder(order, label.entry, label.seating);
            }
            order.setCustomerCount(partySize);
            order.uiState.guestSetted = true;
            const partner = await this.getWaitlistPartner(partnerId);
            if (partner) {
                order.setPartner(partner);
            }
            try {
                await this.syncAllOrders({ orders: [order], force: true });
            } catch (error) {
                console.warn("Waitlist: could not sync the seated guest's order", error);
            }
            if (!open) {
                return;
            }
            if (shared) {
                // setTableFromUi would select the table's first order (the other party's).
                await this.setTable(table, order.uuid);
                this.setOrder(order);
                this.navigate("ProductScreen", { orderUuid: order.uuid });
                return;
            }
            await this.setTableFromUi(table, order.uuid);
            return;
        }
        if (!open) {
            return;
        }
        await this.setTableFromUi(table);
        const order = this.getOrder();
        if (order && order.table_id?.id === table.id && !order.finalized && partySize) {
            order.setCustomerCount(partySize);
            order.uiState.guestSetted = true;
        }
    },
});
