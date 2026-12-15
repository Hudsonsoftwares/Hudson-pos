import { Component, t, useProps } from "@odoo/owl";
import { Dialog } from "@web/core/dialog/dialog";

/**
 * Asked when staff open a free table whose reservation time has arrived:
 * "Open Table for <guest>?". Resolves (through getPayload) with:
 *  - "confirm": the arriving guest is the reservation's guest (check in, open the table);
 *  - "another_guest": a different walk-in guest (normal walk-in flow, reservation untouched);
 *  - "discard" (or closing the dialog): do nothing.
 */
export class BookingTableOpenDialog extends Component {
    static template = "hudson_pos_booking.BookingTableOpenDialog";
    static components = { Dialog };
    props = useProps({
        title: t.string(),
        body: t.string(),
        getPayload: t.function(),
        close: t.function(),
    });

    choose(choice) {
        this.props.getPayload(choice);
        this.props.close();
    }
}
