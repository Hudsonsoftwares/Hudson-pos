import { Component, proxy, t, useProps, onWillStart } from "@odoo/owl";
import { Dialog } from "@web/core/dialog/dialog";
import { usePos } from "@point_of_sale/app/hooks/pos_hook";
import { patch } from "@web/core/utils/patch";
import { _t } from "@web/core/l10n/translation";
import { ControlButtons } from "@point_of_sale/app/screens/product_screen/control_buttons/control_buttons";

/**
 * Orders of one split group (a party willing to share, seated across several tables, one own
 * order per table). Opened from the "Group Orders" button of any of the group's orders.
 *
 * Lists ONLY this group's parts (server: pos.waitlist.entry.get_split_group), never the orders
 * of the other guests sharing those tables, so the host can:
 * - open the order of another part of the group (its own order, on its own table);
 * - merge selected parts' orders into the current one with the standard POS merge
 *   (mergeOrders): one bill for the group. The merged order stays on this table; every part
 *   keeps its seats at its own table until that order is paid.
 */
export class WaitlistGroupOrders extends Component {
    static template = "hudson_pos_waitlist.WaitlistGroupOrders";
    static components = { Dialog };
    props = useProps({
        order: t.object(),
        close: t.function(),
    });

    setup() {
        this.pos = usePos();
        this.state = proxy({ loading: true, group: null, selected: [], message: "", saving: false });
        onWillStart(() => this.refresh());
    }

    get title() {
        const group = this.state.group;
        return group
            ? _t("Group orders · %(token)s · %(guest)s", { token: group.token, guest: group.guest_name })
            : _t("Group orders");
    }

    get parts() {
        return this.state.group?.parts || [];
    }

    isCurrent(part) {
        return part.order_uuid === this.props.order.uuid;
    }

    localOrder(part) {
        return this.pos.models["pos.order"].getBy("uuid", part.order_uuid);
    }

    /** Still an open order of this group (on the server, or only on this terminal yet). */
    isOpen(part) {
        const local = this.localOrder(part);
        if (local) {
            return !local.finalized;
        }
        return part.order_state === "draft";
    }

    canMerge(part) {
        return !this.isCurrent(part) && this.isOpen(part);
    }

    stateLabel(part) {
        if (this.isCurrent(part)) {
            return _t("This order");
        }
        if (this.isOpen(part)) {
            return _t("Open");
        }
        if (part.order_state === false && !this.localOrder(part)) {
            return _t("No order yet");
        }
        return _t("Merged / closed");
    }

    amount(part) {
        const local = this.localOrder(part);
        return local && !local.finalized ? this.pos.formatCurrency(local.priceIncl || 0) : "";
    }

    isSelected(part) {
        return this.state.selected.includes(part.order_uuid);
    }

    toggle(part) {
        if (!this.canMerge(part)) {
            return;
        }
        this.state.selected = this.isSelected(part)
            ? this.state.selected.filter((u) => u !== part.order_uuid)
            : [...this.state.selected, part.order_uuid];
    }

    selectAll() {
        this.state.selected = this.parts.filter((p) => this.canMerge(p)).map((p) => p.order_uuid);
    }

    get currentPart() {
        return this.parts.find((p) => this.isCurrent(p));
    }

    async refresh() {
        this.state.loading = true;
        try {
            this.state.group = await this.pos.loadWaitlistSplitGroup(this.props.order);
            if (!this.state.group) {
                this.state.message = _t("This order is no longer part of a waitlist group at its tables.");
            }
        } catch {
            this.state.message = _t("Could not load the group. Check the connection.");
        } finally {
            this.state.loading = false;
        }
        this.state.selected = this.state.selected.filter((u) => this.parts.some((p) => p.order_uuid === u && this.canMerge(p)));
    }

    async openPart(part) {
        const group = this.state.group;
        const order = await this.pos._waitlistPartOrder(part, group.partner_id, {
            entry: { token: group.token },
            part: `${group.parts.indexOf(part) + 1}/${group.parts.length}`,
        });
        if (!order) {
            this.state.message = _t("Table %s is not on this Point of Sale's floor plan.", part.table_number);
            return;
        }
        this.props.close();
        await this.pos.openWaitlistGroupOrder(order);
    }

    async merge() {
        if (!this.state.selected.length || this.state.saving) {
            return;
        }
        this.state.saving = true;
        try {
            const merged = await this.pos.mergeWaitlistGroupOrders(
                this.props.order,
                this.state.group,
                this.state.selected
            );
            this.pos.notification.add(
                _t("%(count)s order(s) of %(token)s merged into Table %(table)s.", {
                    count: merged,
                    token: this.state.group.token,
                    table: this.currentPart?.table_number || "",
                }),
                { type: "success" }
            );
            this.props.close();
        } catch (error) {
            this.state.message = error?.data?.message || _t("The orders could not be merged. Check the connection and try again.");
            await this.refresh();
        } finally {
            this.state.saving = false;
        }
    }
}

patch(ControlButtons.prototype, {
    /** A split group's order: offer its group's orders (open / merge). */
    get showWaitlistGroupOrders() {
        return this.pos.isWaitlistSplitOrder(this.pos.getOrder());
    },
    openWaitlistGroupOrders() {
        const order = this.pos.getOrder();
        if (!order) {
            return;
        }
        this.dialog.add(WaitlistGroupOrders, { order });
    },
});
