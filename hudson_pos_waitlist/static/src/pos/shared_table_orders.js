import { patch } from "@web/core/utils/patch";
import { _t } from "@web/core/l10n/translation";
import DevicesSynchronisation from "@point_of_sale/app/utils/devices_synchronisation";
import { TicketScreen } from "@point_of_sale/app/screens/ticket_screen/ticket_screen";

/**
 * Shared tables: several parties on one table, each with its own order.
 *
 * Seating scenarios (pos.order.waitlist_seating):
 * - private  : a party alone at a free table -> one order on that table.
 * - combined : a large private party on free tables merged under one table -> one order on
 *              the main table.
 * - shared   : a party that accepted to share, seated at a table another party already uses
 *              -> its OWN order on that table, next to the other party's order.
 * - split    : a sharing party spread over several tables -> one own order per table, linked
 *              by its waitlist number ("Group Orders" opens / merges them).
 *
 * "shared" and "split" orders are separate orders on a table other parties also use. Two
 * standard rules would destroy them:
 * 1. pos_restaurant's device sync keeps ONE open order per table: it moves every other order's
 *    lines into one and deletes the rest. The seated party's order vanished from the Orders
 *    list (or the other party's order was merged into it).
 * 2. hudson_pos_booking's table auto-release cancels the other empty orders of a table when
 *    one order there is paid: the party just seated lost its order.
 * Both now leave a shared table's orders alone (rule 2: see hudson_pos_booking, which asks
 * pos.isWaitlistSeparateOrder / pos.order.waitlist_seating).
 */
patch(DevicesSynchronisation.prototype, {
    /**
     * Same as pos_restaurant's processDynamicRecords (one open order per table, the case of two
     * waiters opening the same table), except that a table holding a waitlist party's own order
     * (shared table / split group) is never collapsed into one order.
     *
     * Reimplemented instead of calling super: pos_restaurant's version is the only patch on
     * this method (point_of_sale's base just connects the data), and its merge cannot be
     * skipped table by table from outside.
     */
    async processDynamicRecords(dynamicRecords) {
        const result = await this.models.connectNewData(dynamicRecords);
        if (!dynamicRecords["pos.order"]?.length || !this.pos.config.module_pos_restaurant) {
            return result;
        }
        const orderByTableId = this.models["pos.order"].reduce((acc, order) => {
            // Floating order doesn't need to be verified.
            if (!order.finalized && order.table_id?.id) {
                acc[order.table_id.id] = acc[order.table_id.id] || [];
                acc[order.table_id.id].push(order);
            }
            return acc;
        }, {});

        for (const orders of Object.values(orderByTableId)) {
            if (orders.length <= 1) {
                continue;
            }
            if (orders.some((order) => this.pos.isWaitlistSeparateOrder?.(order))) {
                // A shared table: every party keeps its own order and bill.
                continue;
            }
            // Several waiters on the same table: keep one order, as pos_restaurant does.
            const localOrders = orders.filter((order) => !order.isSynced);
            const syncedOrder = orders
                .filter((order) => order.isSynced)
                .sort((a, b) => a.id - b.id);

            if (
                (syncedOrder.length === 0 || localOrders.length === 0) &&
                syncedOrder.length <= 1 &&
                localOrders.length <= 1
            ) {
                continue;
            }

            const uniqOrder = syncedOrder.pop();
            for (const order of [...localOrders, ...syncedOrder]) {
                const linesIds = order.lines.map((line) => line.id);
                for (const id of linesIds) {
                    order.models["pos.order.line"].get(id).update({
                        order_id: uniqOrder,
                    });
                }
            }

            const localIds = [
                ...localOrders.map((order) => order.uuid),
                ...syncedOrder.map((order) => order.uuid),
            ];
            if (localIds.includes(this.pos.selectedOrderUuid)) {
                this.pos.setOrder(uniqOrder);
                this.pos.addPendingOrder([uniqOrder.id]);
            }

            await this.pos.deleteOrders([...syncedOrder, ...localOrders]);
        }
        return result;
    },
});

/** Orders list: tell the parties of a shared table apart, and find them by waitlist number. */
patch(TicketScreen.prototype, {
    waitlistOrderLabel(order) {
        return this.pos.waitlistOrderLabel(order);
    },
    waitlistOrderBadgeClass(order) {
        return this.pos.isWaitlistSeparateOrder(order) ? "text-bg-warning" : "text-bg-info";
    },
    _getSearchFields() {
        const fields = super._getSearchFields(...arguments);
        fields.WAITLIST = {
            repr: (order) => order.waitlist_token || "",
            displayName: _t("Waitlist No."),
            modelFields: ["waitlist_token"],
        };
        return fields;
    },
});
