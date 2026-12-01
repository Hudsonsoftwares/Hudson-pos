import { markup } from "@odoo/owl";
import { patch } from "@web/core/utils/patch";
import { DialogPlugin } from "@web/core/dialog/dialog_plugin";

/**
 * POS dialogs never mention "Odoo": core POS code opens dialogs such as
 * "Odoo Server Error" or "... Odoo Point of Sale will operate with limited functionality".
 * Every dialog goes through DialogPlugin.add, so the text props are cleaned once here
 * instead of overriding each caller. Loaded only in the POS bundle.
 */
const ODOO_WORD = /\bOdoo\s+/g;
const TEXT_PROPS = ["title", "body", "confirmLabel", "cancelLabel"];

const Markup = markup("").constructor;

export function debrandText(value) {
    if (value === null || value === undefined) {
        return value;
    }
    const text = String(value); // _t() gives a lazy translated string: use its text
    if (!text.includes("Odoo")) {
        return value;
    }
    const cleaned = text.replace(ODOO_WORD, "");
    return value instanceof Markup ? markup(cleaned) : cleaned;
}

function debrandProps(props) {
    if (!props) {
        return props;
    }
    const cleaned = { ...props };
    for (const key of TEXT_PROPS) {
        if (key in cleaned) {
            cleaned[key] = debrandText(cleaned[key]);
        }
    }
    return cleaned;
}

patch(DialogPlugin.prototype, {
    add(dialogClass, props, options) {
        return super.add(dialogClass, debrandProps(props), options);
    },
});
