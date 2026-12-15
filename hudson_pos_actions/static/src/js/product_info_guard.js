import { patch } from "@web/core/utils/patch";
import { PosStore } from "@point_of_sale/app/services/pos_store";
import { _t } from "@web/core/l10n/translation";

/**
 * Product info (long press on a product / the "i" button) reads the current order's
 * pricelist, fiscal position and totals. The product screen can stay open after its order is
 * gone: paid, cancelled or released on another device (device sync removes it here), a table
 * released, a booking checked out. The standard code then crashes with "Cannot read
 * properties of undefined (reading 'pricelist_id')". Never open the info without an order.
 */
patch(PosStore.prototype, {
    async onProductInfoClick(productTemplate, productProduct = false) {
        if (!this.getOrder()) {
            if (this.config.module_pos_restaurant) {
                // No table selected any more: back to the floor plan to pick one.
                this.notification.add(
                    _t("This order was closed or released. Open a table to continue."),
                    { type: "warning" }
                );
                const page = this.defaultPage;
                this.navigate(page.page, page.params);
                return;
            }
            this.addNewOrder();
        }
        return await super.onProductInfoClick(...arguments);
    },
});
