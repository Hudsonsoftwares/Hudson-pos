import { patch } from "@web/core/utils/patch";
import { OrderSummary } from "@point_of_sale/app/screens/product_screen/order_summary/order_summary";
import { PosStore } from "@point_of_sale/app/services/pos_store";

/**
 * "Release table" (pos_restaurant unbookTable) only cancels the table's empty order: the tables
 * merged under it stay merged. Odoo unmerges them after a payment only, so a merged group that
 * never gets paid (empty order released, or a merge left from an earlier visit) could never be
 * split again from the POS. Once nothing is open on the group any more, release its tables too.
 */
patch(PosStore.prototype, {
    async releaseMergedTables(table) {
        if (!table) {
            return;
        }
        const root = table.getParent?.() || table;
        const children = root.children || [];
        if (!children.length) {
            return;
        }
        const groupIds = new Set([root.id, ...children.map((t) => t.id)]);
        const stillOpen = this.models["pos.order"].some(
            (o) => !o.finalized && o.state === "draft" && groupIds.has(o.table_id?.id)
        );
        if (stillOpen) {
            return; // someone is still seated there: keep the merge
        }
        try {
            // Same call the standard POS makes after a payment (afterOrderValidation).
            await this.data.write(
                "restaurant.table",
                children.map((t) => t.id),
                { parent_id: null }
            );
        } catch (error) {
            console.warn("Could not unmerge the released tables", error);
        }
    },
});

patch(OrderSummary.prototype, {
    async unbookTable() {
        const table = this.pos.selectedTable || this.pos.getOrder()?.table_id;
        await super.unbookTable(...arguments);
        await this.pos.releaseMergedTables(table);
    },
});
