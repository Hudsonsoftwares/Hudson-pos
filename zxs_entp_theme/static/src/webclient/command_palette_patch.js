import { onWillDestroy } from "@odoo/owl";
import { CommandPalette } from "@web/core/commands/command_palette";
import { patch } from "@web/core/utils/patch";

/**
 * Odoo's command palette runs its search through a debounce timer that is never
 * cancelled when the palette closes. Typing in the palette (or in the home menu
 * search, which opens it) and pressing Enter to open an app before the timer
 * fires runs the search on the closed palette:
 *   "OwlError: Cannot run a callback in a destroyed scope"
 * Cancel the pending search on close, and ignore searches that still arrive.
 */
patch(CommandPalette.prototype, {
    setup() {
        super.setup(...arguments);
        this._isClosed = false;
        onWillDestroy(() => {
            this._isClosed = true;
            this.lastDebounceSearch?.cancel?.();
        });
    },

    async search() {
        if (this._isClosed) {
            return;
        }
        return super.search(...arguments);
    },

    async setCommands() {
        if (this._isClosed) {
            return;
        }
        return super.setCommands(...arguments);
    },
});
