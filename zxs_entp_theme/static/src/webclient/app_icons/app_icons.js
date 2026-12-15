import { user } from "@web/core/user";

/**
 * Themed app icons: every app gets the same visual language, a Material
 * Symbols glyph on a rounded tile coloured by app family. Two variants:
 * - "themed": white filled glyph on a gradient tile
 * - "outline": coloured line glyph in an outlined, lightly tinted tile
 * The user picks the style (or Odoo's own module icons) in My Preferences
 * (res.users.settings.app_icon_style).
 *
 * Resolution order: exact menu xmlid > module of the menu xmlid > module of
 * the web_icon path > keyword in the app name > initials fallback.
 * Glyph names must exist in web/icons.py (the bundled font is a subset).
 */

// Gradient families [from, to]
export const ICON_PALETTES = {
    indigo: ["#818cf8", "#4f46e5"],
    blue: ["#60a5fa", "#2563eb"],
    sky: ["#38bdf8", "#0284c7"],
    teal: ["#2dd4bf", "#0d9488"],
    emerald: ["#34d399", "#059669"],
    amber: ["#fbbf24", "#d97706"],
    orange: ["#fb923c", "#ea580c"],
    rose: ["#fb7185", "#e11d48"],
    fuchsia: ["#e879f9", "#c026d3"],
    violet: ["#a78bfa", "#7c3aed"],
    slate: ["#94a3b8", "#475569"],
};

// Exact root-menu xmlids (apps sharing one module).
const BY_XMLID = {
    "dental_core.menu_dental_reception_desk": ["event_available", "teal"],
    "dental_core.menu_dental_dentist_workspace": ["medical_services", "teal"],
    "base.menu_management": ["apps", "slate"],
    "base.menu_administration": ["settings", "slate"],
    "base.menu_tests": ["bug_report", "slate"],
    "hudson_shopfloor.menu_hudson_shopfloor": ["factory", "orange"],
};

// Module technical name -> [glyph, palette]
const BY_MODULE = {
    // Productivity
    mail: ["forum", "violet"],
    calendar: ["calendar_today", "blue"],
    project_todo: ["checklist", "violet"],
    contacts: ["contact_page", "sky"],
    dms: ["folder_open", "sky"],
    documents: ["folder_open", "sky"],
    hudson_knowledge: ["book", "violet"],
    knowledge: ["book", "violet"],
    hudson_sign: ["edit_square", "indigo"],
    sign: ["edit_square", "indigo"],
    spreadsheet_dashboard: ["pie_chart", "violet"],
    hudson_ai: ["wand_stars", "fuchsia"],
    approvals: ["check_circle", "violet"],
    note: ["sticky_note_2", "amber"],
    utm: ["link", "sky"],
    survey: ["how_to_vote", "fuchsia"],
    im_livechat: ["chat_bubble", "violet"],
    // Sales & CRM
    crm: ["handshake", "indigo"],
    sale: ["sell", "indigo"],
    sale_management: ["sell", "indigo"],
    hudson_subscriptions: ["autorenew", "indigo"],
    sale_subscription: ["autorenew", "indigo"],
    hudson_rental: ["key", "blue"],
    sale_renting: ["key", "blue"],
    point_of_sale: ["storefront", "indigo"],
    hudson_kitchen_display: ["restaurant", "orange"],
    pos_restaurant: ["restaurant", "orange"],
    appointment: ["calendar_add_on", "blue"],
    website: ["public", "sky"],
    website_sale: ["shopping_bag", "sky"],
    website_slides: ["school", "sky"],
    event: ["event_available", "fuchsia"],
    loyalty: ["card_giftcard", "fuchsia"],
    // Marketing
    hudson_social_marketing: ["campaign", "fuchsia"],
    social: ["campaign", "fuchsia"],
    mass_mailing: ["mail", "fuchsia"],
    marketing_automation: ["rocket_launch", "fuchsia"],
    sms: ["phone", "fuchsia"],
    // Finance
    account: ["account_balance", "emerald"],
    account_accountant: ["account_balance", "emerald"],
    om_account_accountant: ["account_balance", "emerald"],
    hr_expense: ["receipt_long", "emerald"],
    hr_payroll: ["payments", "emerald"],
    payroll: ["payments", "emerald"],
    insurance_base: ["umbrella", "teal"],
    // Operations
    purchase: ["shopping_cart", "orange"],
    stock: ["inventory_2", "amber"],
    mrp: ["manufacturing", "amber"],
    hudson_shopfloor: ["factory", "orange"],
    hudson_plm: ["deployed_code", "amber"],
    mrp_plm: ["deployed_code", "amber"],
    hudson_quality: ["verified", "amber"],
    quality: ["verified", "amber"],
    quality_control: ["verified", "amber"],
    maintenance: ["tune", "amber"],
    repair: ["build", "orange"],
    barcode: ["barcode", "slate"],
    stock_barcode: ["barcode", "slate"],
    fleet: ["directions_car", "blue"],
    hudson_field_service: ["map", "orange"],
    industry_fsm: ["map", "orange"],
    delivery: ["local_shipping", "amber"],
    // Services
    project: ["view_kanban", "violet"],
    hr_timesheet: ["timer", "violet"],
    hudson_planning: ["view_timeline", "violet"],
    planning: ["view_timeline", "violet"],
    helpdesk: ["support", "sky"],
    // Human resources
    hr: ["group", "rose"],
    hr_attendance: ["badge", "rose"],
    hr_recruitment: ["person_add", "rose"],
    hr_holidays: ["flight", "rose"],
    hudson_activity_monitor: ["monitor", "rose"],
    hr_appraisal: ["trophy", "rose"],
    eh_hr_appraisal: ["trophy", "rose"],
    hr_skills: ["school", "rose"],
    lunch: ["coffee", "rose"],
    // Healthcare
    dental_base: ["stethoscope", "teal"],
    dental_core: ["stethoscope", "teal"],
    dental_appointment: ["event_available", "teal"],
    abdm_base: ["cardiology", "teal"],
    abdm_hip: ["cardiology", "teal"],
    abdm_nhcx: ["cardiology", "teal"],
    // Technical
    base: ["settings", "slate"],
    base_setup: ["settings", "slate"],
    mcp_server: ["terminal", "slate"],
    data_recycle: ["recycling", "slate"],
};

// Keyword fallbacks on the app name (lower case), first match wins.
const BY_KEYWORD = [
    [/dental|dentist|clinic|patient|medical|health/, ["stethoscope", "teal"]],
    [/insur/, ["umbrella", "teal"]],
    [/account|invoice|financ|bank|tax/, ["account_balance", "emerald"]],
    [/payroll|salary|pay slip|payslip/, ["payments", "emerald"]],
    [/expense/, ["receipt_long", "emerald"]],
    [/sale|quotation/, ["sell", "indigo"]],
    [/crm|lead|pipeline/, ["handshake", "indigo"]],
    [/subscription/, ["autorenew", "indigo"]],
    [/pos\b|point of sale|shop$|store/, ["storefront", "indigo"]],
    [/kitchen|restaurant|food/, ["restaurant", "orange"]],
    [/rent/, ["key", "blue"]],
    [/purchase|procure|vendor/, ["shopping_cart", "orange"]],
    [/inventory|stock|warehouse/, ["inventory_2", "amber"]],
    [/manufactur|mrp|production|shop ?floor|factory/, ["factory", "amber"]],
    [/quality/, ["verified", "amber"]],
    [/maintenance/, ["tune", "amber"]],
    [/repair/, ["build", "orange"]],
    [/fleet|vehicle/, ["directions_car", "blue"]],
    [/deliver|shipping|logistic|field service/, ["local_shipping", "amber"]],
    [/project|task/, ["view_kanban", "violet"]],
    [/plan|schedul|gantt/, ["view_timeline", "violet"]],
    [/timesheet|time track/, ["timer", "violet"]],
    [/attendance|check.?in/, ["badge", "rose"]],
    [/time ?off|leave|holiday/, ["flight", "rose"]],
    [/recruit|applicant|job/, ["person_add", "rose"]],
    [/apprais|review|skill/, ["trophy", "rose"]],
    [/employee|hr\b|people|team/, ["group", "rose"]],
    [/activity|monitor|track/, ["monitor", "rose"]],
    [/document|file|dms/, ["folder_open", "sky"]],
    [/knowledge|wiki|article/, ["book", "violet"]],
    [/sign/, ["edit_square", "indigo"]],
    [/calendar|appointment|booking/, ["calendar_today", "blue"]],
    [/discuss|chat|message/, ["forum", "violet"]],
    [/contact|partner|customer/, ["contact_page", "sky"]],
    [/dashboard|report|analytic|insight/, ["pie_chart", "violet"]],
    [/social|marketing|campaign/, ["campaign", "fuchsia"]],
    [/mail|email|newsletter/, ["mail", "fuchsia"]],
    [/survey|poll|vote/, ["how_to_vote", "fuchsia"]],
    [/event/, ["event_available", "fuchsia"]],
    [/website|web site|portal/, ["public", "sky"]],
    [/elearning|course|school|training/, ["school", "sky"]],
    [/helpdesk|support|ticket/, ["support", "sky"]],
    [/ai\b|assistant|copilot|agent/, ["wand_stars", "fuchsia"]],
    [/barcode|scan/, ["barcode", "slate"]],
    [/todo|to-do|checklist/, ["checklist", "violet"]],
    [/setting|config/, ["settings", "slate"]],
    [/link/, ["link", "sky"]],
];

const FALLBACK_PALETTES = ["indigo", "blue", "teal", "violet", "sky", "emerald", "fuchsia", "orange"];

function hash(str) {
    let h = 0;
    for (let i = 0; i < str.length; i++) {
        h = (h * 31 + str.charCodeAt(i)) | 0;
    }
    return Math.abs(h);
}

function initials(name) {
    const words = (name || "?").trim().split(/\s+/).filter(Boolean);
    const letters = words.length > 1 ? words[0][0] + words[1][0] : (words[0] || "?").slice(0, 2);
    return letters.toUpperCase();
}

export const APP_ICON_STYLES = ["odoo", "themed", "outline"];

/** Current user's icon style: "odoo" | "themed" | "outline". */
export function getAppIconStyle() {
    const style = user.settings?.app_icon_style;
    return APP_ICON_STYLES.includes(style) ? style : "themed";
}

function hexToRgba(hex, alpha) {
    const h = hex.replace("#", "");
    const n = parseInt(h.length === 3 ? h.replace(/./g, "$&$&") : h, 16);
    return `rgba(${(n >> 16) & 255}, ${(n >> 8) & 255}, ${n & 255}, ${alpha})`;
}

/**
 * @param {Object} app menu object (needs xmlid, name; webIcon optional)
 * @returns {{icon: string|null, text: string|null, variant: string, filled: boolean,
 *            className: string, style: string}|null} null = use Odoo's own icon
 */
export function getThemedAppIcon(app) {
    const variant = getAppIconStyle();
    if (!app || variant === "odoo") {
        return null;
    }
    const xmlid = app.xmlid || "";
    const module = xmlid.split(".")[0];
    const iconModule = typeof app.webIcon === "string" ? app.webIcon.split(",")[0] : "";
    const name = (app.label || app.name || "").toLowerCase();

    let match = BY_XMLID[xmlid] || BY_MODULE[module] || BY_MODULE[iconModule];
    if (!match && module) {
        match = BY_MODULE[module.toLowerCase()];
    }
    if (!match) {
        const hit = BY_KEYWORD.find(([re]) => re.test(name));
        match = hit && hit[1];
    }
    let icon = null;
    let text = null;
    let paletteName;
    if (match) {
        [icon, paletteName] = match;
    } else {
        text = initials(app.label || app.name);
        paletteName = FALLBACK_PALETTES[hash(xmlid || name) % FALLBACK_PALETTES.length];
    }
    const [from, to] = ICON_PALETTES[paletteName] || ICON_PALETTES.indigo;
    return {
        icon,
        text,
        from,
        to,
        variant,
        filled: variant === "themed",
        className: `o_zxs_app_tile--${variant}`,
        style: `--zi-from: ${from}; --zi-to: ${to}; --zi-tint: ${hexToRgba(to, 0.08)}; --zi-tint-2: ${hexToRgba(from, 0.16)};`,
    };
}
