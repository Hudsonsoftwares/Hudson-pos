import { Component, effect, proxy, onMounted, onPatched, onWillUnmount, signal, t, untrack, useProps } from "@odoo/owl";
import { useDateTimePicker } from "@web/core/datetime/datetime_picker_hook";
import { areDatesEqual } from "@web/core/l10n/dates";
import { ensureArray } from "@web/core/utils/arrays";
import { useLayoutEffect } from "@web/owl2/utils";
import { registry } from "@web/core/registry";
import { usePos } from "@point_of_sale/app/hooks/pos_hook";
import { _t } from "@web/core/l10n/translation";
import { AlertDialog, ConfirmationDialog } from "@web/core/confirmation_dialog/confirmation_dialog";
import { useService } from "@web/core/utils/hooks";
import { useChart } from "@web/core/utils/chart_hook";
import { getColor } from "@web/core/colors/colors";

// Odoo-style search filters, same entries as Odoo's POS booking search panel.
// Filters in the same group are OR-ed, groups are AND-ed (standard Odoo semantics).
// "Completed" and "Prepaid Food" are kept for this module's check-out and pre-order flows.
const BOOKING_FILTERS = [
    { key: "unassigned", group: 0, label: _t("Unassigned"), match: (b) => !bookingTableIdList(b).length },
    { key: "confirmed", group: 1, label: _t("Booked"), match: (b) => b.state === "confirmed" || b.state === "booked" },
    { key: "checked_in", group: 1, label: _t("Checked-In"), match: (b) => b.state === "checked_in" },
    { key: "checked_out", group: 1, label: _t("Completed"), match: (b) => b.state === "checked_out" || b.state === "completed" },
    { key: "no_show", group: 1, label: _t("No Show"), match: (b) => b.state === "no_show" },
    { key: "morning", group: 2, label: _t("Morning"), match: (b) => bookingStartHour(b) < 12 },
    { key: "afternoon", group: 2, label: _t("Afternoon"), match: (b) => bookingStartHour(b) >= 12 && bookingStartHour(b) < 18 },
    { key: "evening", group: 2, label: _t("Evening"), match: (b) => bookingStartHour(b) >= 18 },
    { key: "my_bookings", group: 3, label: _t("My Bookings"), match: (b, uid) => !!uid && b.pos_responsible_id === uid },
];

/** Ids of the tables of a booking (table_ids may hold records or ids). */
function bookingTableIdList(b) {
    const raw = b.table_ids;
    const list = Array.isArray(raw) ? raw : raw instanceof Set ? [...raw] : raw ? [raw] : [];
    const ids = list.map((t) => (typeof t === "object" && t ? t.id : parseInt(t))).filter(Boolean);
    return ids.length ? ids : (b.tableRecords || []).map((t) => t.id);
}

/** Local start hour of a booking (NaN when it has no start). */
function bookingStartHour(b) {
    return b.startTimestamp ? luxon.DateTime.fromMillis(b.startTimestamp).hour : NaN;
}

// Group By entries of the search panel; the others are offered under "Custom Group".
const SEARCH_GROUPBYS = ["responsible", "guests", "status"];

// Fields offered by "Custom Filter..." (Odoo's domain editor, simplified to field / operator / value).
const CUSTOM_FILTER_FIELDS = [
    { key: "customer", label: _t("Customer"), type: "char", get: (b) => b.customerDisplayName || "" },
    { key: "phone", label: _t("Phone"), type: "char", get: (b) => b.customerDisplayPhone || b.customer_phone || "" },
    { key: "email", label: _t("Email"), type: "char", get: (b) => b.customerDisplayEmail || b.customer_email || "" },
    { key: "notes", label: _t("Notes"), type: "char", get: (b) => b.guest_details || "" },
    { key: "resources", label: _t("Resources"), type: "char", get: (b) => bookingResourceLabel(b) },
    { key: "responsible", label: _t("Responsible"), type: "char", get: (b) => b.pos_responsible_name || "" },
    { key: "guests", label: _t("Amount of guests"), type: "number", get: (b) => Number(b.party_size) || 0 },
    { key: "date", label: _t("Arrival date"), type: "date", get: (b) => b.startDateStr || "" },
    { key: "status", label: _t("Status"), type: "selection", get: (b) => statusGroupOf(b).key },
];

const CUSTOM_FILTER_OPERATORS = {
    char: [
        { key: "ilike", label: _t("contains"), test: (v, x) => v.toLowerCase().includes(x.toLowerCase()) },
        { key: "not_ilike", label: _t("does not contain"), test: (v, x) => !v.toLowerCase().includes(x.toLowerCase()) },
        { key: "eq", label: _t("is equal to"), test: (v, x) => v.toLowerCase() === x.toLowerCase() },
        { key: "set", label: _t("is set"), noValue: true, test: (v) => !!v },
        { key: "not_set", label: _t("is not set"), noValue: true, test: (v) => !v },
    ],
    number: [
        { key: "eq", label: "=", test: (v, x) => v === Number(x) },
        { key: "ne", label: "!=", test: (v, x) => v !== Number(x) },
        { key: "gt", label: ">", test: (v, x) => v > Number(x) },
        { key: "ge", label: ">=", test: (v, x) => v >= Number(x) },
        { key: "lt", label: "<", test: (v, x) => v < Number(x) },
        { key: "le", label: "<=", test: (v, x) => v <= Number(x) },
    ],
    date: [
        { key: "eq", label: _t("is equal to"), test: (v, x) => v === x },
        { key: "gt", label: _t("is after"), test: (v, x) => !!v && v > x },
        { key: "lt", label: _t("is before"), test: (v, x) => !!v && v < x },
    ],
    selection: [
        { key: "eq", label: _t("is"), test: (v, x) => v === x },
        { key: "ne", label: _t("is not"), test: (v, x) => v !== x },
    ],
};

// View switcher entries: same icons as Odoo 20's control panel
// (web/models/ir_ui_view.py _get_view_info; gantt uses the timeline glyph).
const VIEW_SWITCHER_ENTRIES = [
    { type: "gantt", name: _t("Gantt"), icon: "view_timeline" },
    { type: "kanban", name: _t("Kanban"), icon: "oi_view-kanban" },
    { type: "list", name: _t("List"), icon: "reorder" },
    { type: "calendar", name: _t("Calendar"), icon: "calendar_today" },
    { type: "pivot", name: _t("Pivot"), icon: "oi_view-pivot" },
    { type: "graph", name: _t("Graph"), icon: "bar_chart" },
];

// Status groups used as kanban columns, pivot/graph groups and list badges.
const BOOKING_STATUS_GROUPS = [
    { key: "booked", label: _t("Booked"), states: ["confirmed", "booked", "pending_payment"] },
    { key: "checked_in", label: _t("Checked-In"), states: ["checked_in"] },
    { key: "checked_out", label: _t("Completed"), states: ["checked_out", "completed"] },
    { key: "no_show", label: _t("No Show"), states: ["no_show"] },
];

function statusGroupOf(booking) {
    return BOOKING_STATUS_GROUPS.find((g) => g.states.includes(booking.state)) || BOOKING_STATUS_GROUPS[0];
}

const LIST_LIMIT = 80;

// Gantt time increment for drag selection / moves (15 minutes), and the pointer
// distance that turns a press into a drag (below it, it is a click).
const GANTT_SNAP_HOURS = 0.25;
const GANTT_DRAG_THRESHOLD_PX = 6;
// Statuses a booking can be moved / resized in (the server applies the same rule).
const GANTT_MOVABLE_STATES = ["confirmed", "booked", "pending_payment", "checked_in"];
// Statuses counted by the gantt Total row (No Show and cancelled bookings are excluded).
// Booking states that may not be placed on a table occupied by a walk-in guest (server: WALKIN_CHECK_STATES).
const WALKIN_CHECK_STATES = ["confirmed", "booked", "pending_payment"];
const GANTT_TOTAL_STATES = ["confirmed", "booked", "pending_payment", "checked_in", "checked_out"];

const BOOKING_MEASURES = [
    { key: "count", label: _t("Count") },
    { key: "guests", label: _t("Guests") },
];

function measureValue(records, measure) {
    if (measure === "guests") {
        return records.reduce((sum, b) => sum + (Number(b.party_size) || 0), 0);
    }
    return records.length;
}

function bookingResourceLabel(b) {
    return (b.tableRecords || []).map((tbl) => `${_t("Table")} ${tbl.table_number || tbl.name || ""}`.trim()).join(", ");
}

// Natural sort ("Table 2" before "Table 10"); empty keys ("None") last, like Odoo.
const naturalCompare = (a, b) => {
    if (!a !== !b) return a ? -1 : 1;
    return String(a).localeCompare(String(b), undefined, { numeric: true });
};

// Group-bys offered by the pivot headers (same idea as Odoo's pivot group-by menu).
const PIVOT_GROUPBYS = {
    month: {
        label: _t("Arrival: Month"),
        key: (b) => (b.startDateStr || "").slice(0, 7),
        title: (k) => (k ? luxon.DateTime.fromISO(`${k}-01`).toFormat("LLLL yyyy") : _t("None")),
        compare: naturalCompare,
    },
    day: {
        label: _t("Arrival: Day"),
        key: (b) => b.startDateStr || "",
        title: (k) => (k ? luxon.DateTime.fromISO(k).toFormat("dd LLL yyyy") : _t("None")),
        compare: naturalCompare,
    },
    resource: {
        label: _t("Resources"),
        key: (b) => bookingResourceLabel(b),
        title: (k) => k || _t("None"),
        compare: naturalCompare,
    },
    status: {
        label: _t("Status"),
        key: (b) => statusGroupOf(b).key,
        title: (k) => BOOKING_STATUS_GROUPS.find((g) => g.key === k)?.label || k,
        compare: (a, b) =>
            BOOKING_STATUS_GROUPS.findIndex((g) => g.key === a) - BOOKING_STATUS_GROUPS.findIndex((g) => g.key === b),
    },
    responsible: {
        label: _t("Responsible"),
        key: (b) => b.pos_responsible_name || "",
        title: (k) => k || _t("None"),
        compare: naturalCompare,
    },
    guests: {
        label: _t("Amount of guests"),
        key: (b) => String(Number(b.party_size) || 0),
        title: (k) => k,
        compare: (a, b) => Number(a) - Number(b),
    },
    customer: {
        label: _t("Customer"),
        key: (b) => b.customerDisplayName || "",
        title: (k) => k || _t("None"),
        compare: naturalCompare,
    },
    event_type: {
        label: _t("Event Type"),
        key: (b) => b.eventTypeName || "",
        title: (k) => k || _t("None"),
        compare: naturalCompare,
    },
};

// Chart.js canvas for the graph view (Odoo's useChart hook loads web.chartjs_lib).
export class BookingGraph extends Component {
    static template = "hudson_pos_booking.BookingGraph";
    props = useProps({ config: t.any() });
    chart = useChart(() => this.props.config);
}

// Start -> End of the booking dialogs: works like Odoo's own date range field (the
// "Create Booking" form of Odoo's POS). Both dates are inputs of Odoo's date range
// picker (calendar with week numbers, start / end times and Apply). The date that is
// not being edited is shown short ("15 Dec, 1:00 pm", or "3:00 pm" for an end on the
// same day); clicking it turns it into the editable date and time, so the end date
// can be changed as easily as the start.
export class BookingDateRangeInput extends Component {
    static template = "hudson_pos_booking.BookingDateRangeInput";
    props = useProps({
        start: t.any(),
        end: t.any(),
        onApply: t.function(),
    });
    rootRef = signal.ref();
    startRef = signal.ref();
    endRef = signal.ref();

    setup() {
        const getValue = () => [this.props.start || false, this.props.end || false];
        const dateTimePicker = useDateTimePicker({
            target: this.rootRef,
            inputRefs: [this.startRef, this.endRef],
            get pickerProps() {
                return { value: getValue(), type: "datetime", range: true };
            },
            onClose: () => {
                this.ui.activeInput = "";
            },
            onApply: () => {
                // The picker's own state holds the range as picked (both dates and times).
                const [start, end] = ensureArray(this.state.value);
                if (!start) {
                    return;
                }
                if (areDatesEqual(start, this.props.start) && areDatesEqual(end || false, this.props.end || false)) {
                    return;
                }
                this.props.onApply(start, end || false);
            },
        });
        // Subscribe to the picker state (value / focused date) like Odoo's field
        this.state = proxy(dateTimePicker.state);
        this.ui = proxy({ activeInput: "" });
        this.openPicker = dateTimePicker.open;
        this.isPickerOpen = dateTimePicker.isOpen;

        // Clicking the short date swaps it for its input: focus it and open the picker on it.
        useLayoutEffect(
            () => {
                [this.startRef, this.endRef].forEach((ref, index) => {
                    const el = ref();
                    if (el?.getAttribute("data-field") === this.ui.activeInput) {
                        el.focus();
                        if (this.openPickerOnNextPatch) {
                            this.openPicker(index);
                            this.openPickerOnNextPatch = false;
                        }
                    }
                });
            },
            () => [untrack(this.startRef)?.tagName, untrack(this.endRef)?.tagName, this.ui.activeInput]
        );

        // Keep the picker on the dialog's values (e.g. after Apply, or a new booking).
        useLayoutEffect(
            () =>
                effect(() => {
                    this.state.value = getValue();
                }),
            () => []
        );
    }

    get values() {
        return ensureArray(this.state.value);
    }

    /** Short label of the start (0) or end (1): "15 Dec, 1:00 pm" / "3:00 pm". */
    getLabel(index) {
        const values = this.values;
        const value = values[index];
        if (!value) {
            return "";
        }
        const time = value.toFormat("h:mm a").toLowerCase();
        if (index === 1 && values[0] && values[0].hasSame(value, "day")) {
            return time;
        }
        const now = luxon.DateTime.now();
        return `${value.toFormat(value.hasSame(now, "year") ? "d MMM" : "d MMM yyyy")}, ${time}`;
    }

    onInputBlured() {
        if (!this.isPickerOpen()) {
            this.ui.activeInput = "";
        }
    }
}

export class BookingScreen extends Component {
    static template = "hudson_pos_booking.BookingScreen";
    static components = { BookingGraph, BookingDateRangeInput };
    // Like Odoo's Orders (TicketScreen) and Tables (FloorScreen) screens, the booking
    // screen is not "where an order is": never save it as the order's screen, or the
    // navbar Register button would navigate straight back here.
    static storeOnOrder = false;

    setup() {
        this.pos = usePos();
        this.dialog = useService("dialog");
        const initialDate = luxon.DateTime.now().startOf("day");

        this.state = proxy({
            isOnline: navigator.onLine,
            currentDate: initialDate,
            viewMode: "gantt", // Default to 'gantt' timeline view matching latest screenshot
            calendarPeriod: "day", // 'day', 'week', 'month', 'quarter', 'year', 'custom'
            showPeriodDropdown: false,
            customStartDate: initialDate.toFormat("yyyy-MM-dd"),
            customEndDate: initialDate.toFormat("yyyy-MM-dd"),
            showFilterDropdown: false,
            activeFilters: [], // keys of BOOKING_FILTERS
            foldedKanbanColumns: [],
            listOffset: 0,
            showMeasuresDropdown: false,
            pivotMenu: null,
            pivot: {
                measures: ["count"],
                rowGroupBys: ["month", "resource"],
                colGroupBys: ["status"],
                rowCollapsed: [],
                colCollapsed: [],
            },
            graph: { measure: "count", mode: "bar", stacked: true, order: null, allDates: false },
            favorites: this._loadFavorites(),
            activeFavoriteId: null,
            showSaveFavorite: false,
            favoriteName: "",
            searchQuery: "",
            hideResourcesFacet: false,
            showAllDates: false,
            showBookingModal: false,
            showClosingDayModal: false,
            closing: null, // Add Closing Day dialog values
            savingBooking: false, // booking dialog Save in progress
            editingBookingId: null,
            draggedBookingId: null,
            ganttSelection: null, // {rowKey, from, to} while drag-selecting a range
            ganttDrag: null, // {bookingId, deltaHours, rowKey, originRowKey} while moving a card
            ganttPopover: null, // booking details popover
            tablePicker: { open: false, query: "", showAll: false }, // table field of the booking dialog
            groupBy: [], // search panel Group By (list, kanban, pivot, graph)
            customFilters: [], // [{id, field, operator, value}] from "Custom Filter..."
            customFilterDialog: null, // {rules: [{field, operator, value}]} while the dialog is open
            listOpenGroups: [], // unfolded groups of the grouped list (folded by default, like Odoo)
            currentTimeHourFraction: this._getCurrentHourFraction(),
            // Gantt: hours unfolded by the user, and open hours per date from the server.
            expandedGanttHours: [],
            availabilityByDate: {},
            newBooking: {
                appointment_type_id: "",
                customer_name: "",
                customer_partner: "",
                customer_phone: "",
                customer_email: "",
                celebrant_name: "",
                occasion_title: "",
                occasion_date: "",
                party_size: 2,
                table_id: "",
                date_str: initialDate.toFormat("yyyy-MM-dd"),
                start_time: "16:00",
                duration_hours: 2.0,
                notes: "",
                state: "confirmed",
            },
        });

        this.hours = [
            { hour: 0, label: "12am" },
            { hour: 1, label: "1am" },
            { hour: 2, label: "2am" },
            { hour: 3, label: "3am" },
            { hour: 4, label: "4am" },
            { hour: 5, label: "5am" },
            { hour: 6, label: "6am" },
            { hour: 7, label: "7am" },
            { hour: 8, label: "8am" },
            { hour: 9, label: "9am" },
            { hour: 10, label: "10am" },
            { hour: 11, label: "11am" },
            { hour: 12, label: "12pm" },
            { hour: 13, label: "1pm" },
            { hour: 14, label: "2pm" },
            { hour: 15, label: "3pm" },
            { hour: 16, label: "4pm" },
            { hour: 17, label: "5pm" },
            { hour: 18, label: "6pm" },
            { hour: 19, label: "7pm" },
            { hour: 20, label: "8pm" },
            { hour: 21, label: "9pm" },
            { hour: 22, label: "10pm" },
            { hour: 23, label: "11pm" },
        ];

        this.slotWidth = 80; // minimum px per visible hour column
        this.foldWidth = 44; // px of a folded (collapsed) hour range
        this._availabilityRequests = new Set();
        this._availabilityFailed = {};

        onMounted(() => {
            this._onlineHandler = () => {
                this.state.isOnline = true;
                this._availabilityFailed = {};
            };
            this._offlineHandler = () => { this.state.isOnline = false; };
            window.addEventListener("online", this._onlineHandler);
            window.addEventListener("offline", this._offlineHandler);

            this._timer = setInterval(() => {
                this.state.currentTimeHourFraction = this._getCurrentHourFraction();
            }, 60000);

            this._clickOutsideHandler = (ev) => {
                if (!ev.target.closest(".pos-booking-period-dropdown-container")) {
                    this.state.showPeriodDropdown = false;
                }
                if (!ev.target.closest(".pos-booking-filter-dropdown-container")) {
                    this.state.showFilterDropdown = false;
                }
                if (!ev.target.closest(".o_report_measures_container")) {
                    this.state.showMeasuresDropdown = false;
                }
                if (!ev.target.closest(".o_pivot_groupby_menu, .o_pivot_header_cell_closed")) {
                    this.state.pivotMenu = null;
                }
                if (!ev.target.closest(".o_bk_table_field")) {
                    this.closeTablePicker();
                }
                if (!ev.target.closest(".o_bk_popover, .pos-gantt-pill, .modal, .o_dialog")) {
                    this.state.ganttPopover = null;
                }
            };
            window.addEventListener("click", this._clickOutsideHandler);
            this._scrollGanttToToday();
        });

        // When the gantt range or scale changes, bring today (or the range start) into view.
        onPatched(() => this._scrollGanttToToday());

        onWillUnmount(() => {
            if (this._activeDragCleanup) {
                this._activeDragCleanup();
            }
            window.removeEventListener("online", this._onlineHandler);
            window.removeEventListener("offline", this._offlineHandler);
            if (this._clickOutsideHandler) {
                window.removeEventListener("click", this._clickOutsideHandler);
            }
            if (this._timer) clearInterval(this._timer);
        });
    }

    _scrollGanttToToday() {
        if (this.state.viewMode !== "gantt") {
            this._ganttScrollKey = null;
            return;
        }
        const range = this.ganttRange;
        if (range.cell === "hour") {
            // Day view keeps its existing scroll behaviour.
            this._ganttScrollKey = null;
            return;
        }
        const key = `${range.startMs}|${range.endMs}|${range.cell}`;
        if (key === this._ganttScrollKey) return;
        const scroller = document.querySelector(".pos-booking-screen .pos-gantt-scrollable");
        if (!scroller) return;
        this._ganttScrollKey = key;
        const today = scroller.querySelector(".pos-gantt-hours-row .o_gantt_today");
        if (!today) {
            scroller.scrollLeft = 0;
            return;
        }
        const resource = scroller.querySelector(".pos-gantt-resource-header");
        const offset = today.getBoundingClientRect().left - scroller.getBoundingClientRect().left;
        // Keep a few columns before today visible, as Odoo does.
        scroller.scrollLeft += offset - (resource?.offsetWidth || 0) - 2 * today.offsetWidth;
    }

    _getCurrentHourFraction() {
        const now = luxon.DateTime.now();
        return now.hour + now.minute / 60.0;
    }

    get isOnline() {
        return this.state.isOnline;
    }

    get isViewingToday() {
        return this.state.currentDate.hasSame(luxon.DateTime.now(), "day");
    }

    // ==========================================
    // Gantt layout (same as Odoo's gantt). The time axis follows the period:
    //  - Day: hour columns, empty hours folded into narrow grey columns,
    //    current hour highlighted, closed hours greyed;
    //  - Week / Month / Quarter: one column per day (top row: week, month(s));
    //  - Year: one column per month;
    //  - Custom range: hours for one day, days up to ~4 months, months beyond.
    // Positions on the axis are "fractions": hours since the start of the range
    // (wall-clock hours 0..24 in the Day scale).
    // ==========================================

    /** Range shown by the gantt for the selected period, and the unit of its columns. */
    get ganttRange() {
        const p = this.state.calendarPeriod;
        const cur = this.state.currentDate;
        let start = cur.startOf("day");
        let end = start.plus({ days: 1 });
        if (p === "week" || p === "month" || p === "quarter" || p === "year") {
            start = cur.startOf(p);
            end = start.plus({ [`${p}s`]: 1 });
        } else if (p === "custom") {
            const s = luxon.DateTime.fromISO(this.state.customStartDate || "");
            const e = luxon.DateTime.fromISO(this.state.customEndDate || "");
            if (s.isValid && e.isValid && e >= s) {
                start = s.startOf("day");
                end = e.startOf("day").plus({ days: 1 });
            }
        }
        const days = Math.round(end.diff(start, "days").days);
        let cell = "hour";
        if (p === "year" || (p === "custom" && days > 124)) {
            cell = "month";
        } else if (days > 1) {
            cell = "day";
        }
        const startMs = start.toMillis();
        const endMs = end.toMillis();
        return {
            period: p,
            start,
            end,
            startMs,
            endMs,
            days,
            cell,
            totalHours: cell === "hour" ? 24 : (endMs - startMs) / 3600000,
        };
    }

    /**
     * Day drawn by the hour scale: the selected date for the Day period (unchanged),
     * or the day of a one-day custom range.
     */
    get ganttDayDate() {
        return this.state.calendarPeriod === "custom" ? this.ganttRange.start : this.state.currentDate;
    }

    get _ganttViewingToday() {
        return this.ganttDayDate.hasSame(luxon.DateTime.now(), "day");
    }

    /** True when the gantt shows hour columns (a single day). */
    get ganttIsHourScale() {
        return this.ganttRange.cell === "hour";
    }

    /** Minimum px of one column (one weight unit) for the current scale. */
    _ganttCellPx(range) {
        if (range.cell === "hour") return this.slotWidth;
        if (range.cell === "month") return 120;
        return range.period === "week" ? 160 : 60;
    }

    get ganttColumns() {
        const range = this.ganttRange;
        return range.cell === "hour" ? this._ganttHourColumns() : this._ganttCellColumns(range);
    }

    _ganttHourColumns() {
        const visible = new Set(this.state.expandedGanttHours);
        for (const b of this.ganttBookings) {
            const span = this._ganttSpan(b);
            for (let h = Math.floor(span.from); h < Math.min(Math.ceil(span.to), 24); h++) {
                visible.add(h);
            }
        }
        if (this._ganttViewingToday) {
            visible.add(Math.floor(this.state.currentTimeHourFraction));
        }
        const { start: dayStart, end: dayEnd } = this.ganttDayBounds;
        for (const occ of this.ganttTodayOccupancy) {
            if (!(occ.startTimestamp < dayEnd && occ.endTimestamp > dayStart)) continue;
            const span = this._ganttSpan(occ);
            for (let h = Math.floor(span.from); h < Math.min(Math.ceil(span.to), 24); h++) {
                visible.add(h);
            }
        }
        const showAll = visible.size === 0;
        const currentHour = this._ganttViewingToday ? Math.floor(this.state.currentTimeHourFraction) : -1;
        const columns = [];
        for (const h of this.hours) {
            if (showAll || visible.has(h.hour)) {
                columns.push({
                    type: "hour",
                    key: `h${h.hour}`,
                    hour: h.hour,
                    from: h.hour,
                    to: h.hour + 1,
                    weight: 1,
                    label: h.label,
                    title: h.label,
                    isCurrent: h.hour === currentHour,
                });
            } else {
                const last = columns[columns.length - 1];
                if (last && last.type === "fold") {
                    last.to = h.hour + 1;
                } else {
                    columns.push({ type: "fold", key: `f${h.hour}`, from: h.hour, to: h.hour + 1 });
                }
            }
        }
        return columns;
    }

    /** Day or month columns covering the range (multi-day scales). */
    _ganttCellColumns(range) {
        const unit = range.cell; // "day" | "month"
        const now = luxon.DateTime.now();
        const cellPx = this._ganttCellPx(range);
        const unitHours = unit === "month" ? 24 * 30 : 24;
        const columns = [];
        let d = range.start;
        while (d < range.end) {
            const next = luxon.DateTime.min(d.startOf(unit).plus({ [`${unit}s`]: 1 }), range.end);
            const from = (d.toMillis() - range.startMs) / 3600000;
            const to = (next.toMillis() - range.startMs) / 3600000;
            const weight = (to - from) / unitHours;
            let label;
            if (unit === "month") {
                label = d.toFormat("MMMM");
            } else if (range.period === "week") {
                label = d.toFormat("cccc d");
            } else {
                label = d.toFormat("dd");
            }
            columns.push({
                type: "cell",
                key: `c${d.toMillis()}`,
                from,
                to,
                weight,
                date: d.toFormat("yyyy-MM-dd"),
                label,
                title: unit === "month" ? d.toFormat("MMMM yyyy") : d.toFormat("cccc, MMMM d, yyyy"),
                isCurrent: d.hasSame(now, unit),
                style: `flex: ${weight} 1 0px; min-width: ${Math.round(weight * cellPx)}px;`,
            });
            d = next;
        }
        return columns;
    }

    /**
     * Labels of the top header row, each spanning its columns, like Odoo's gantt:
     * the date (Day), the week (Week), the month(s) (Month, Quarter, custom ranges
     * in days) or the year(s) (Year, long custom ranges).
     */
    get ganttHeaderGroups() {
        const range = this.ganttRange;
        const layout = this.ganttLayout;
        if (range.cell === "hour") {
            return [{ key: "day", label: range.start.toFormat("EEEE, MMMM d, yyyy"), style: "left: 0; right: 0;" }];
        }
        if (range.period === "week") {
            const last = range.end.minus({ days: 1 });
            return [{
                key: "week",
                label: `${_t("Week")} ${range.start.weekNumber}, ${range.start.toFormat("dd MMM")} - ${last.toFormat("dd MMM yyyy")}`,
                style: "left: 0; right: 0;",
            }];
        }
        const groupUnit = range.cell === "month" ? "year" : "month";
        const groups = [];
        let d = range.start;
        while (d < range.end) {
            const next = luxon.DateTime.min(d.startOf(groupUnit).plus({ [`${groupUnit}s`]: 1 }), range.end);
            const from = (d.toMillis() - range.startMs) / 3600000;
            const to = (next.toMillis() - range.startMs) / 3600000;
            groups.push({
                key: `g${d.toMillis()}`,
                label: groupUnit === "year" ? d.toFormat("yyyy") : d.toFormat("MMMM yyyy"),
                style: this._ganttSpanStyle(from, to, layout),
            });
            d = next;
        }
        return groups;
    }

    get ganttLayout() {
        const range = this.ganttRange;
        // Day / month columns only depend on the range (and on today, for the highlighted
        // column): build them once instead of once per table row on every redraw, which
        // froze the screen on Month / Quarter views with many tables.
        if (range.cell !== "hour") {
            const cacheKey = `${range.cell}|${range.period}|${range.startMs}|${range.endMs}|${luxon.DateTime.now().toISODate()}|${this.foldWidth}`;
            if (this._ganttLayoutCache?.key !== cacheKey) {
                this._ganttLayoutCache = { key: cacheKey, layout: this._buildGanttLayout(range) };
            }
            return this._ganttLayoutCache.layout;
        }
        return this._buildGanttLayout(range);
    }

    _buildGanttLayout(range) {
        const columns = range.cell === "hour" ? this.ganttColumns : this._ganttCellColumns(range);
        const cellPx = this._ganttCellPx(range);
        let unitCount = 0;
        let folds = 0;
        for (const col of columns) {
            if (col.type === "fold") {
                folds += 1;
            } else {
                unitCount += col.weight;
            }
        }
        unitCount = unitCount || 1;
        const foldPx = folds * this.foldWidth;
        return {
            columns,
            unitCount,
            foldPx,
            cell: range.cell,
            totalHours: range.totalHours,
            minWidth: Math.round(unitCount * cellPx) + foldPx,
        };
    }

    /** [visible weight units, px of folds] position of a fraction on the gantt. */
    _ganttOffset(fraction, layout) {
        const columns = layout.columns;
        const f = Math.min(layout.totalHours, Math.max(0, fraction));
        let units = 0;
        let px = 0;
        for (let i = 0; i < columns.length; i++) {
            const col = columns[i];
            if (f < col.to || i === columns.length - 1) {
                const ratio = Math.min(1, Math.max(0, (f - col.from) / (col.to - col.from)));
                return col.type === "fold" ? [units, px + ratio * this.foldWidth] : [units + ratio * col.weight, px];
            }
            if (col.type === "fold") {
                px += this.foldWidth;
            } else {
                units += col.weight;
            }
        }
        return [units, px];
    }

    _ganttCss([units, px], layout) {
        return `calc((100% - ${layout.foldPx}px) * ${units / layout.unitCount} + ${px}px)`;
    }

    _ganttSpanStyle(fromFraction, toFraction, layout) {
        const start = this._ganttOffset(fromFraction, layout);
        const end = this._ganttOffset(toFraction, layout);
        const width = [end[0] - start[0], end[1] - start[1]];
        return `left: ${this._ganttCss(start, layout)}; width: ${this._ganttCss(width, layout)};`;
    }

    get ganttTrackStyle() {
        return `min-width: ${this.ganttLayout.minWidth}px;`;
    }

    /**
     * Stack the cards of a row in lanes so bookings drawn in the same day cell
     * (multi-day scales) never hide each other; the row grows with its lanes.
     */
    ganttRowLanes(bookings) {
        const laneOf = {};
        if (this.ganttIsHourScale || !bookings?.length) {
            return { count: 1, laneOf, rowStyle: "" };
        }
        const laneEnds = [];
        const spans = bookings
            .map((b) => ({ id: b.id, ...this._ganttSpan(b) }))
            .sort((a, b) => a.from - b.from || a.to - b.to);
        for (const sp of spans) {
            let lane = laneEnds.findIndex((end) => end <= sp.from + 1e-6);
            if (lane === -1) {
                lane = laneEnds.length;
                laneEnds.push(sp.to);
            } else {
                laneEnds[lane] = sp.to;
            }
            laneOf[sp.id] = lane;
        }
        const count = Math.max(1, laneEnds.length);
        const height = Math.max(62, 12 + count * 38);
        return { count, laneOf, rowStyle: count > 1 ? `height: ${height}px;` : "" };
    }

    toggleGanttFold(col) {
        const hours = [];
        for (let h = col.from; h < col.to; h++) {
            hours.push(h);
        }
        this.state.expandedGanttHours = [...new Set([...this.state.expandedGanttHours, ...hours])];
    }

    get ganttAvailability() {
        return this._availabilityForDate(this.ganttDayDate.toFormat("yyyy-MM-dd"));
    }

    _availabilityForDate(dateStr) {
        if (!dateStr) return null;
        const cached = this.state.availabilityByDate[dateStr];
        const failedAt = this._availabilityFailed?.[dateStr];
        const inBackoff = failedAt && (Date.now() - failedAt < 30000);
        if (!cached && !this._availabilityRequests.has(dateStr) && !inBackoff) {
            this._availabilityRequests.add(dateStr);
            this._loadAvailability(dateStr);
        }
        return cached || null;
    }

    async _loadAvailability(dateStr) {
        try {
            const orm = this.pos.data?.orm || this.env?.services?.orm;
            const res = orm
                ? await orm.call("pos.config", "pos_get_booking_availability", [this.pos.config.id, dateStr, luxon.DateTime.local().zoneName])
                : await this.pos.data.call("pos.config", "pos_get_booking_availability", [this.pos.config.id, dateStr, luxon.DateTime.local().zoneName]);
            if (this._availabilityFailed) {
                delete this._availabilityFailed[dateStr];
            }
            this.state.availabilityByDate = { ...this.state.availabilityByDate, [dateStr]: res || {} };
        } catch {
            // Back off retries for 30s so redraws do not trigger an infinite retry loop.
            this._availabilityFailed = { ...(this._availabilityFailed || {}), [dateStr]: Date.now() };
        } finally {
            this._availabilityRequests.delete(dateStr);
        }
    }

    /** Grey blocks for the closed hours of a gantt row (table id, or 0 for Unassigned). */
    getGanttClosedBlocks(tableId, layout = null) {
        // Opening hours are per day: only drawn on the hour scale.
        if (!(layout ? layout.cell === "hour" : this.ganttIsHourScale)) return [];
        const availability = this.ganttAvailability;
        if (!availability) return [];
        const open = availability[String(tableId || 0)];
        if (!open) return [];
        // The gantt passes the layout it computed once per draw (rebuilding it for
        // every row made opening the Booking screen lag with many tables / orders).
        layout = layout || this.ganttLayout;
        const blocks = [];
        let cursor = 0;
        for (const [from, to] of open) {
            if (from > cursor) {
                blocks.push([cursor, from]);
            }
            cursor = Math.max(cursor, to);
        }
        if (cursor < 24) {
            blocks.push([cursor, 24]);
        }
        return blocks.map(([from, to], index) => ({
            key: index,
            style: this._ganttSpanStyle(from, to, layout),
        }));
    }

    // ==========================================
    // Walk-in occupancy (live from the POS): a table with an open order that is not
    // linked to a booking is occupied from the order's start until its expected end
    // (start + the table's booking duration), and at least for the next 15 minutes
    // while the guest is still seated. Same rule as the server check
    // (pos.order._hudson_walkin_occupancy), which refuses bookings on such tables.
    // ==========================================
    get tableOccupancy() {
        // Read so the occupancy end is re-evaluated by the minute timer.
        void this.state.currentTimeHourFraction;
        const nowMs = luxon.DateTime.now().toMillis();
        const model = this.pos.models?.["pos.order"];
        const orders = model ? (typeof model.getAll === "function" ? model.getAll() : [...model]) : [];
        const occupancy = [];
        for (const o of orders) {
            if (!o || o.finalized || (o.state && o.state !== "draft") || o.isRefund || o.is_refund) continue;
            const tableId = typeof o.table_id === "object" && o.table_id ? o.table_id.id : o.table_id;
            if (!tableId || o.booking_id) continue;
            if (!(o.lines?.length > 0) && !(parseInt(o.customer_count) > 0)) continue;
            const d = o.date_order;
            let startMs = nowMs;
            if (d && typeof d.toMillis === "function") {
                startMs = d.toMillis();
            } else if (typeof d === "string") {
                const parsed = luxon.DateTime.fromSQL(d, { zone: "utc" });
                if (parsed.isValid) startMs = parsed.toMillis();
            }
            const typeId = this.getTableOwnerAppointmentTypeId(tableId) || this.defaultAppointmentTypeId;
            const durationMs = this.getTypeDurationHours(typeId) * 3600000;
            occupancy.push({
                key: o.uuid || o.id,
                tableIds: this.getRelatedTableIds(tableId),
                startTimestamp: startMs,
                endTimestamp: Math.max(startMs + durationMs, nowMs + 15 * 60000),
                party_size: parseInt(o.customer_count) || 0,
            });
        }
        return occupancy;
    }

    /**
     * Walk-in occupancy as drawn on the gantt: today only. Past days show none, and an
     * order left open from an earlier day is drawn from the current time (the table is
     * still occupied now, but its past is not shown). Display only: the booking checks
     * keep using tableOccupancy.
     */
    get ganttTodayOccupancy() {
        const now = luxon.DateTime.now();
        const nowMs = now.toMillis();
        const todayStart = now.startOf("day").toMillis();
        const todayEnd = now.startOf("day").plus({ days: 1 }).toMillis();
        const result = [];
        for (const occ of this.tableOccupancy) {
            const carriedOver = occ.startTimestamp < todayStart;
            const startTimestamp = carriedOver ? nowMs : occ.startTimestamp;
            const endTimestamp = Math.min(occ.endTimestamp, todayEnd);
            if (endTimestamp <= startTimestamp) continue;
            result.push({ ...occ, startTimestamp, endTimestamp, carriedOver, openSinceMs: occ.startTimestamp });
        }
        return result;
    }

    /** Walk-in occupancy of a table (or a table merged with it) overlapping [startMs, endMs). */
    _tableOccupancyIn(tableIds, startMs, endMs) {
        const ids = new Set(tableIds);
        return this.tableOccupancy.filter(
            (occ) => occ.startTimestamp < endMs && occ.endTimestamp > startMs && occ.tableIds.some((id) => ids.has(id))
        );
    }

    /** Brown blocks of the time a gantt row's table is occupied by a walk-in guest. */
    getGanttOccupiedBlocks(tableId, layout = null, occupancy = null) {
        if (!tableId) return [];
        const { start, end } = this.ganttDayBounds;
        // Layout and walk-in occupancy are computed once per draw by the gantt and
        // passed in: recomputing them per row looped over every POS order each time.
        layout = layout || this.ganttLayout;
        const ids = new Set([tableId]);
        return (occupancy || this.ganttTodayOccupancy)
            .filter((occ) => occ.startTimestamp < end && occ.endTimestamp > start && occ.tableIds.some((id) => ids.has(id)))
            .map((occ) => {
                const span = this._ganttSpan(occ);
                return {
                    key: occ.key,
                    style: this._ganttSpanStyle(span.from, span.to, layout),
                    tooltip: occ.carriedOver
                        ? _t("This table is currently occupied (order open since %(since)s). Close the order if the guest has left.", {
                              since: luxon.DateTime.fromMillis(occ.openSinceMs).toFormat("dd MMM HH:mm"),
                          })
                        : _t("This table is currently occupied"),
                };
            });
    }

    // ==========================================
    // Gantt: bookings of the displayed day, occupancy shading, pointer drag
    // (create by selecting a range, reschedule by moving a card), details popover
    // ==========================================

    /** Local start/end (ms) of the range shown in the gantt (a day, week, month, ...). */
    get ganttDayBounds() {
        const range = this.ganttRange;
        return { start: range.startMs, end: range.endMs };
    }

    /**
     * Shift a timestamp by a gantt drag delta. Whole-day deltas (multi-day scales)
     * keep the wall-clock time across DST changes.
     */
    _shiftMillis(ms, deltaHours) {
        if (!deltaHours) return ms;
        if (!this.ganttIsHourScale && Number.isInteger(deltaHours / 24)) {
            return luxon.DateTime.fromMillis(ms).plus({ days: deltaHours / 24 }).toMillis();
        }
        return ms + deltaHours * 3600000;
    }

    _bookingEndMillis(b) {
        if (b.endTimestamp) return b.endTimestamp;
        return b.startTimestamp + (parseFloat(b.duration) || 1.5) * 3600000;
    }

    _bookingDurationHours(b) {
        if (b.startTimestamp && b.endTimestamp && b.endTimestamp > b.startTimestamp) {
            return (b.endTimestamp - b.startTimestamp) / 3600000;
        }
        return parseFloat(b.duration) || 1.5;
    }

    /** Ids of the tables a booking is assigned to. */
    _bookingTableIds(b) {
        const raw = b.table_ids;
        const list = Array.isArray(raw) ? raw : raw instanceof Set ? [...raw] : raw ? [raw] : [];
        const ids = list.map((t) => (typeof t === "object" && t ? t.id : parseInt(t))).filter(Boolean);
        if (!ids.length && b.tableRecords?.length) {
            return b.tableRecords.map((t) => t.id);
        }
        return ids;
    }

    /**
     * Bookings drawn on the gantt: every non-cancelled booking that overlaps the
     * displayed range (the day, week, month, quarter, year or custom range;
     * also ones that start before it and end inside it).
     */
    get ganttBookings() {
        const { start, end } = this.ganttDayBounds;
        return this.allBookings.filter((b) => {
            if (!b.startTimestamp) return false;
            if (!(b.startTimestamp < end && this._bookingEndMillis(b) > start)) return false;
            return this._matchesActiveFilters(b) && this._matchesQuery(b);
        });
    }

    /** Gantt fraction of a timestamp: wall-clock hour (Day scale) or hours since the range start. */
    _wallHourFraction(ms) {
        const range = this.ganttRange;
        if (ms <= range.startMs) return 0;
        if (ms >= range.endMs) return range.totalHours;
        if (range.cell !== "hour") {
            return (ms - range.startMs) / 3600000;
        }
        const dt = luxon.DateTime.fromMillis(ms);
        return dt.hour + dt.minute / 60 + dt.second / 3600;
    }

    /**
     * Fractions [from, to] of a booking on the displayed range, clipped to it.
     * On multi-day scales the card covers whole cells like Odoo's gantt: half
     * days (Week) or days (Month, Quarter, Year, custom ranges).
     */
    _ganttSpan(b, deltaHours = 0, endDeltaHours = deltaHours) {
        let s = this._shiftMillis(b.startTimestamp, deltaHours);
        let e = this._shiftMillis(this._bookingEndMillis(b), endDeltaHours);
        const range = this.ganttRange;
        if (range.cell !== "hour") {
            const roundHours = range.period === "week" ? 12 : 24;
            const floor = (ms) => {
                const dt = luxon.DateTime.fromMillis(ms);
                const day = dt.startOf("day");
                return roundHours === 12 && dt.hour >= 12 ? day.set({ hour: 12 }) : day;
            };
            const startDt = floor(s);
            let endDt = floor(Math.max(e - 1, s));
            endDt = roundHours === 12 && endDt.hour === 0 ? endDt.set({ hour: 12 }) : endDt.startOf("day").plus({ days: 1 });
            s = startDt.toMillis();
            e = endDt.toMillis();
        }
        const from = this._wallHourFraction(s);
        const to = this._wallHourFraction(e);
        return { from, to: Math.max(to, Math.min(range.totalHours, from + 0.25)) };
    }

    /** [start delta, end delta] in hours of a gantt drag (move: both equal; resize: one edge). */
    _dragDeltas(drag) {
        if (drag.mode === "resize-start" || drag.mode === "resize-end") {
            return [drag.startDelta || 0, drag.endDelta || 0];
        }
        return [drag.deltaHours || 0, drag.deltaHours || 0];
    }

    isGanttMovable(booking) {
        return GANTT_MOVABLE_STATES.includes(booking.state);
    }

    /**
     * Gantt Total row, like Odoo's: one bar per period with the same number of bookings,
     * its height proportional to that number (read only).
     */
    get ganttTotals() {
        return this.getGanttTotals();
    }

    /** Totals row; the gantt passes the layout / bookings it already computed for this draw. */
    getGanttTotals(layout = null, bookings = null) {
        layout = layout || this.ganttLayout;
        const { start } = this.ganttDayBounds;
        const spans = (bookings || this.ganttBookings)
            .filter((b) => GANTT_TOTAL_STATES.includes(b.state))
            .map((b) => ({ ...this._ganttSpan(b), guests: Number(b.party_size) || 0 }))
            .filter((sp) => sp.to > sp.from);
        if (layout.cell !== "hour") {
            // Multi-day scales: one bar per day / month column, like Odoo's gantt.
            const perColumn = layout.columns.map((col) => {
                const hits = spans.filter((sp) => sp.from < col.to && sp.to > col.from);
                return { col, count: hits.length, guests: hits.reduce((sum, sp) => sum + sp.guests, 0) };
            }).filter((c) => c.count);
            // Bars are sized and labelled by guests (covers), not by number of bookings.
            const maxGuests = Math.max(1, ...perColumn.map((c) => c.guests));
            return perColumn.map(({ col, count, guests }) => ({
                key: col.key,
                from: col.from,
                to: col.to,
                count,
                guests,
                title: `${col.title}: ${count} booking(s), ${guests} guest(s)`,
                style: `${this._ganttSpanStyle(col.from, col.to, layout)} height: ${Math.round((guests / maxGuests) * 100)}%;`,
            }));
        }
        const points = [...new Set(spans.flatMap((sp) => [sp.from, sp.to]))].sort((a, b) => a - b);
        const segments = [];
        for (let i = 0; i < points.length - 1; i++) {
            const [from, to] = [points[i], points[i + 1]];
            const hits = spans.filter((sp) => sp.from < to && sp.to > from);
            if (!hits.length) continue;
            const guests = hits.reduce((sum, sp) => sum + sp.guests, 0);
            const last = segments[segments.length - 1];
            if (last && last.to === from && last.guests === guests) {
                last.to = to;
                last.count = Math.max(last.count, hits.length);
            } else {
                segments.push({ from, to, count: hits.length, guests });
            }
        }
        const max = Math.max(1, ...segments.map((sg) => sg.guests));
        const clock = (h) => this._formatClock(start + h * 3600000);
        return segments.map((sg) => ({
            key: `${sg.from}-${sg.to}`,
            from: sg.from,
            to: sg.to,
            count: sg.count,
            guests: sg.guests,
            title: `${clock(sg.from)} - ${clock(sg.to)}: ${sg.guests} guest(s), ${sg.count} booking(s)`,
            style: `${this._ganttSpanStyle(sg.from, sg.to, layout)} height: ${Math.round((sg.guests / max) * 100)}%;`,
        }));
    }
    /** Number of bookings shown by the current view (the badge in the control panel). */
    get viewBookingCount() {
        switch (this.state.viewMode) {
            case "gantt":
                return this.ganttBookings.length;
            case "list":
                return this.listAllRecords.length;
            case "graph":
                return this.graphRecords.length;
            default:
                return this.dateBookings.length;
        }
    }

    /** States that block a table, same as the server's double-booking check. */
    get _occupyingStates() {
        return ["confirmed", "checked_in"];
    }

    getBookingStyle(booking, lanes = null, layout = null) {
        if (!booking.startTimestamp) return "display: none;";
        const span = this._ganttSpan(booking);
        let style = this._ganttSpanStyle(span.from, span.to, layout || this.ganttLayout);
        if (lanes && lanes.count > 1) {
            style += ` top: ${6 + (lanes.laneOf[booking.id] || 0) * 38}px;`;
        }
        return style;
    }

    /** Gantt fraction under a client X coordinate of a timeline track. */
    _ganttFractionFromClientX(track, clientX) {
        const rect = track.getBoundingClientRect();
        const layout = this.ganttLayout;
        const x = Math.min(rect.width, Math.max(0, clientX - rect.left));
        const unitWidth = Math.max(1, (rect.width - layout.foldPx) / layout.unitCount);
        let cursor = 0;
        const columns = layout.columns;
        for (let i = 0; i < columns.length; i++) {
            const col = columns[i];
            const width = col.type === "fold" ? this.foldWidth : unitWidth * col.weight;
            if (x <= cursor + width || i === columns.length - 1) {
                const ratio = Math.min(1, Math.max(0, (x - cursor) / width));
                return col.from + ratio * (col.to - col.from);
            }
            cursor += width;
        }
        return 0;
    }

    _snapDown(hours) {
        return Math.floor(hours / GANTT_SNAP_HOURS + 1e-9) * GANTT_SNAP_HOURS;
    }

    _snapUp(hours) {
        return Math.ceil(hours / GANTT_SNAP_HOURS - 1e-9) * GANTT_SNAP_HOURS;
    }

    _snapRound(hours) {
        return Math.round(hours / GANTT_SNAP_HOURS) * GANTT_SNAP_HOURS;
    }

    _formatHourFraction(hours) {
        const total = Math.round(hours * 60);
        return `${String(Math.floor(total / 60)).padStart(2, "0")}:${String(total % 60).padStart(2, "0")}`;
    }

    _formatClock(millis) {
        return luxon.DateTime.fromMillis(millis).toFormat("hh:mm a").replace("AM", "am").replace("PM", "pm");
    }

    _rowKeyFromElement(el) {
        const track = el?.closest?.(".pos-gantt-timeline-track");
        if (!track || track.dataset.rowKey === undefined) return null;
        return parseInt(track.dataset.rowKey) || 0;
    }

    /** Drag on an empty part of a row: select a time range, then open the create form. */
    onGanttTrackPointerDown(ev, table) {
        if (ev.button !== undefined && ev.button !== 0) return;
        if (ev.target.closest(".pos-gantt-pill, .pos-gantt-fold-slot, .pos-gantt-resize-handle, .pos-gantt-ghost, .pos-gantt-occupied")) return;
        const track = ev.currentTarget;
        const rowKey = table ? table.id : 0;
        const anchor = this._ganttFractionFromClientX(track, ev.clientX);
        const startX = ev.clientX;
        let moved = false;
        this.state.ganttPopover = null;

        if (!this.ganttIsHourScale) {
            // Multi-day scales: a click on a day (or month) opens the create form on that day.
            const startY = ev.clientY;
            const onCellUp = (e) => {
                window.removeEventListener("pointerup", onCellUp);
                if (Math.hypot(e.clientX - startX, e.clientY - startY) >= GANTT_DRAG_THRESHOLD_PX) return;
                const range = this.ganttRange;
                const day = luxon.DateTime.fromMillis(range.startMs + anchor * 3600000).startOf("day");
                this.openCreateModal(day.toFormat("yyyy-MM-dd"), table ? table.id : "", { autoAssignTable: false });
            };
            window.addEventListener("pointerup", onCellUp);
            return;
        }

        const update = (clientX) => {
            const f = this._ganttFractionFromClientX(track, clientX);
            const from = this._snapDown(Math.min(anchor, f));
            let to = this._snapUp(Math.max(anchor, f));
            if (to <= from) to = Math.min(24, from + GANTT_SNAP_HOURS);
            this.state.ganttSelection = { rowKey, from, to };
        };
        const cleanup = () => {
            window.removeEventListener("pointermove", onMove);
            window.removeEventListener("pointerup", onUp);
            window.removeEventListener("pointercancel", onCancel);
            window.removeEventListener("keydown", onKey);
            if (this._activeDragCleanup === cleanup) {
                this._activeDragCleanup = null;
            }
        };
        if (this._activeDragCleanup) {
            this._activeDragCleanup();
        }
        this._activeDragCleanup = cleanup;
        const onMove = (e) => {
            if (!moved && Math.abs(e.clientX - startX) < GANTT_DRAG_THRESHOLD_PX) return;
            moved = true;
            update(e.clientX);
        };
        const onUp = (e) => {
            cleanup();
            if (!moved) {
                this.state.ganttSelection = null;
                this.onSlotClick(table, Math.floor(anchor));
                return;
            }
            update(e.clientX);
            const selection = this.state.ganttSelection;
            this.state.ganttSelection = null;
            if (selection) {
                this._openCreateFromSelection(table, selection);
            }
        };
        const onCancel = () => {
            cleanup();
            this.state.ganttSelection = null;
        };
        const onKey = (e) => {
            if (e.key === "Escape") onCancel();
        };
        window.addEventListener("pointermove", onMove);
        window.addEventListener("pointerup", onUp);
        window.addEventListener("pointercancel", onCancel);
        window.addEventListener("keydown", onKey);
    }

    get ganttSelectionInfo() {
        const sel = this.state.ganttSelection;
        if (!sel) return null;
        return {
            ...sel,
            style: this._ganttSpanStyle(sel.from, sel.to, this.ganttLayout),
            label: `${this._formatHourFraction(sel.from)} - ${this._formatHourFraction(sel.to % 24)}`,
        };
    }

    /** Open the existing create form prefilled with the selected resource, date, start and duration. */
    _openCreateFromSelection(table, selection) {
        this.openCreateModal(this.ganttDayDate.toFormat("yyyy-MM-dd"), table ? table.id : "", {
            autoAssignTable: false,
        });
        this.state.newBooking.start_time = this._formatHourFraction(selection.from);
        this.state.newBooking.duration_hours = String(selection.to - selection.from);
    }

    /** Press on a card: a click opens the details popover, a drag moves the booking. */
    onGanttPillPointerDown(ev, booking, table, mode = "move") {
        if (ev.button !== undefined && ev.button !== 0) return;
        // Multi-day scales: cards move by whole days (same time), no resizing.
        const hourScale = this.ganttIsHourScale;
        if (!hourScale) {
            mode = "move";
        }
        const pill = ev.currentTarget.closest(".pos-gantt-pill");
        const track = pill.closest(".pos-gantt-timeline-track");
        const originRowKey = table ? table.id : 0;
        const movable = this.isGanttMovable(booking);
        // Moving to another row only for single-table bookings: the server assigns one table.
        const canChangeRow = mode === "move" && this._bookingTableIds(booking).length <= 1;
        const duration = this._bookingDurationHours(booking);
        const grab = this._ganttFractionFromClientX(track, ev.clientX);
        const startX = ev.clientX;
        const startY = ev.clientY;
        let dragging = false;

        const cleanup = () => {
            window.removeEventListener("pointermove", onMove);
            window.removeEventListener("pointerup", onUp);
            window.removeEventListener("pointercancel", onCancel);
            window.removeEventListener("keydown", onKey);
            if (this._activeDragCleanup === cleanup) {
                this._activeDragCleanup = null;
            }
        };
        if (this._activeDragCleanup) {
            this._activeDragCleanup();
        }
        this._activeDragCleanup = cleanup;
        const compute = (e) => {
            const raw = this._ganttFractionFromClientX(track, e.clientX) - grab;
            const delta = hourScale ? this._snapRound(raw) : Math.round(raw / 24) * 24;
            const minLength = GANTT_SNAP_HOURS;
            if (mode === "resize-end") {
                const endDelta = Math.max(delta, minLength - duration);
                this.state.ganttDrag = { bookingId: booking.id, mode, startDelta: 0, endDelta, rowKey: originRowKey, originRowKey };
                return;
            }
            if (mode === "resize-start") {
                const startDelta = Math.min(delta, duration - minLength);
                this.state.ganttDrag = { bookingId: booking.id, mode, startDelta, endDelta: 0, rowKey: originRowKey, originRowKey };
                return;
            }
            let rowKey = originRowKey;
            if (canChangeRow) {
                const hit = this._rowKeyFromElement(document.elementFromPoint(e.clientX, e.clientY));
                if (hit !== null) rowKey = hit;
            }
            this.state.ganttDrag = { bookingId: booking.id, mode: "move", deltaHours: delta, rowKey, originRowKey };
        };
        const onMove = (e) => {
            if (!movable) return;
            if (!dragging && Math.hypot(e.clientX - startX, e.clientY - startY) < GANTT_DRAG_THRESHOLD_PX) return;
            if (!dragging) {
                dragging = true;
                this.state.ganttPopover = null;
            }
            compute(e);
        };
        const onUp = async (e) => {
            cleanup();
            if (!dragging) {
                // A plain click (also on a resize edge) only opens the summary.
                this.openBookingPopover(booking, pill);
                return;
            }
            compute(e);
            const drag = this.state.ganttDrag;
            this.state.ganttDrag = null;
            await this._rescheduleBooking(booking, drag);
        };
        const onCancel = () => {
            cleanup();
            this.state.ganttDrag = null;
        };
        const onKey = (e) => {
            if (e.key === "Escape") onCancel();
        };
        window.addEventListener("pointermove", onMove);
        window.addEventListener("pointerup", onUp);
        window.addEventListener("pointercancel", onCancel);
        window.addEventListener("keydown", onKey);
    }
    /** Ghost card drawn on the target row while a booking is dragged. */
    getGanttGhost(rowKey) {
        const drag = this.state.ganttDrag;
        if (!drag || drag.rowKey !== rowKey) return null;
        const booking = this.allBookings.find((b) => b.id === drag.bookingId);
        if (!booking) return null;
        const [startDelta, endDelta] = this._dragDeltas(drag);
        const span = this._ganttSpan(booking, startDelta, endDelta);
        const startMs = this._shiftMillis(booking.startTimestamp, startDelta);
        const endMs = this._shiftMillis(this._bookingEndMillis(booking), endDelta);
        const dayPrefix = this.ganttIsHourScale ? "" : `${luxon.DateTime.fromMillis(startMs).toFormat("ccc d MMM")} `;
        const tableId = drag.rowKey !== drag.originRowKey ? drag.rowKey : null;
        const problem = this._rescheduleProblem(booking, drag);
        return {
            booking,
            style: this._ganttSpanStyle(span.from, span.to, this.ganttLayout),
            label: `${booking.customerDisplayName} · ${booking.party_size || 0}p · ${dayPrefix}${this._formatClock(startMs)} - ${this._formatClock(endMs)}`,
            invalid: Boolean(problem),
            title: problem || "",
            tableId,
        };
    }
    isGanttDragged(booking) {
        return this.state.ganttDrag?.bookingId === booking.id;
    }

    /**
     * Client-side check before saving (the server checks again, with row locks):
     * conflicts with bookings on the target tables (and merged/linked ones), ignoring
     * the booking itself, and party size against the target table capacity.
     * @returns {string|null} a message describing the problem, or null when valid
     */
    _rescheduleProblem(booking, drag) {
        if (!this.isGanttMovable(booking)) {
            return _t("Only Booked or Checked-In bookings can be moved or resized.");
        }
        const [startDelta, endDelta] = this._dragDeltas(drag);
        const startMs = this._shiftMillis(booking.startTimestamp, startDelta);
        const endMs = this._shiftMillis(this._bookingEndMillis(booking), endDelta);
        if (endMs - startMs < GANTT_SNAP_HOURS * 3600000 - 1) {
            return _t("A booking must last at least 15 minutes.");
        }
        const rowChanged = drag.rowKey !== drag.originRowKey;
        const targetTableIds = rowChanged ? (drag.rowKey ? [drag.rowKey] : []) : this._bookingTableIds(booking);
        const blocked = new Set(targetTableIds.flatMap((id) => this.getRelatedTableIds(id)));
        const conflict = targetTableIds.length && this.allBookings.find(
            (b) =>
                b.id !== booking.id &&
                this._occupyingStates.includes(b.state) &&
                b.startTimestamp < endMs &&
                this._bookingEndMillis(b) > startMs &&
                this._bookingTableIds(b).some((id) => blocked.has(id))
        );
        if (conflict) {
            return _t("%(table)s is already booked from %(start)s to %(end)s for %(guest)s.", {
                table: conflict.tableDisplayNames,
                start: this._formatClock(conflict.startTimestamp),
                end: this._formatClock(this._bookingEndMillis(conflict)),
                guest: conflict.customerDisplayName,
            });
        }
        if (WALKIN_CHECK_STATES.includes(booking.state) && targetTableIds.length) {
            const occupied = this._tableOccupancyIn([...blocked], startMs, endMs)[0];
            if (occupied) {
                return _t("This table is currently occupied by a walk-in guest (seated since %(start)s, expected to be free around %(end)s).", {
                    start: this._formatClock(occupied.startTimestamp),
                    end: this._formatClock(occupied.endTimestamp),
                });
            }
        }
        if (rowChanged && drag.rowKey) {
            const tables = this.activeTables.filter((t) => blocked.has(t.id));
            const capacity = tables.reduce((sum, t) => sum + (parseInt(t.seats) || 0), 0);
            const party = parseInt(booking.party_size) || 0;
            if (capacity && party > capacity) {
                return _t("Party size (%(party)s) exceeds the capacity of the selected table (%(capacity)s seats).", {
                    party,
                    capacity,
                });
            }
        }
        // Opening hours / closing days of the target row (the server checks again on save).
        // Day view: the displayed day, as before. Multi-day scales: the day the booking lands on.
        const hourScale = this.ganttIsHourScale;
        const targetDay = luxon.DateTime.fromMillis(startMs).startOf("day");
        const open = hourScale
            ? this._ganttOpenSpans(drag.rowKey)
            : this._ganttOpenSpans(drag.rowKey, targetDay.toFormat("yyyy-MM-dd"));
        if (open) {
            const start = hourScale ? this.ganttDayBounds.start : targetDay.toMillis();
            const from = (startMs - start) / 3600000;
            const to = (endMs - start) / 3600000;
            const inside = from >= 0 && to <= 24 ? open.some(([a, b]) => a <= from + 1e-6 && to <= b + 1e-6) : true;
            if (!inside) {
                return _t("This table is closed between %(start)s and %(end)s (outside opening hours or on a closing day).", {
                    start: this._formatClock(startMs),
                    end: this._formatClock(endMs),
                });
            }
        }
        return null;
    }

    /** Merged open [from, to] hour spans of a gantt row on a day (default: the displayed day), or null if unknown. */
    _ganttOpenSpans(rowKey, dateStr = null) {
        const availability = dateStr
            ? this._availabilityForDate(dateStr)
            : this.state.availabilityByDate?.[this.ganttDayDate.toFormat("yyyy-MM-dd")];
        const spans = availability && availability[String(rowKey || 0)];
        if (!spans) return null;
        const merged = [];
        for (const [a, b] of [...spans].sort((x, y) => x[0] - y[0])) {
            const last = merged[merged.length - 1];
            if (last && a <= last[1] + 1e-6) {
                last[1] = Math.max(last[1], b);
            } else {
                merged.push([a, b]);
            }
        }
        return merged;
    }
    async _rescheduleBooking(booking, drag) {
        if (!drag) return;
        const [startDelta, endDelta] = this._dragDeltas(drag);
        const rowChanged = drag.rowKey !== drag.originRowKey;
        if (!startDelta && !endDelta && !rowChanged) return;
        const problem = this._rescheduleProblem(booking, drag);
        if (problem) {
            // Nothing was saved: the block goes back to its place.
            this.pos.dialog.add(AlertDialog, { title: _t("Cannot change booking"), body: problem });
            return;
        }
        const duration = this._bookingDurationHours(booking) + endDelta - startDelta;
        const vals = {
            schedule_check: true, // server: booking state, opening hours, closing days
            duration: Math.round(duration * 3600) / 3600,
        };
        if (startDelta) {
            const newStart = luxon.DateTime.fromMillis(this._shiftMillis(booking.startTimestamp, startDelta));
            vals.start_datetime = newStart.toFormat("yyyy-MM-dd HH:mm:ss");
        }
        if (rowChanged) {
            vals.table_id = drag.rowKey || false;
        }
        // On a server refusal updateBookingFromPos shows the reason and the store keeps the old values.
        await this.pos.updateBookingFromPos(booking.id, vals);
    }
    // ---- Booking details popover (card click) ----
    openBookingPopover(booking, pillEl) {
        const rect = pillEl.getBoundingClientRect();
        const width = Math.min(440, window.innerWidth - 16);
        const anchorX = Math.min(Math.max(rect.left + 40, 8), window.innerWidth - 8);
        const left = Math.min(Math.max(anchorX - width / 2, 8), window.innerWidth - width - 8);
        const below = rect.bottom + 300 < window.innerHeight;
        this.state.ganttPopover = {
            bookingId: booking.id,
            left,
            width,
            top: below ? rect.bottom + 10 : rect.top - 10,
            placement: below ? "bottom" : "top",
            arrowLeft: Math.min(Math.max(anchorX - left, 20), width - 20),
        };
    }

    closeBookingPopover() {
        this.state.ganttPopover = null;
    }

    get popoverBooking() {
        const p = this.state.ganttPopover;
        if (!p) return null;
        return this.allBookings.find((b) => b.id === p.bookingId) || null;
    }

    get popoverStyle() {
        const p = this.state.ganttPopover;
        if (!p) return "";
        const transform = p.placement === "top" ? "transform: translateY(-100%);" : "";
        return `left: ${p.left}px; top: ${p.top}px; width: ${p.width}px; ${transform}`;
    }

    popoverTimeLabel(b) {
        return `${this._formatClock(b.startTimestamp)} - ${this._formatClock(this._bookingEndMillis(b))}`;
    }

    async popoverSetState(booking, state) {
        if (!booking || booking.state === state) return;
        await this.pos.updateBookingFromPos(booking.id, { state });
    }

    popoverEdit(booking) {
        this.closeBookingPopover();
        this.openEditModal(booking);
    }

    popoverDelete(booking) {
        this.pos.dialog.add(ConfirmationDialog, {
            title: _t("Delete booking"),
            body: _t("Remove the booking of %s from the schedule? It is cancelled and its table is freed.", booking.customerDisplayName),
            confirmLabel: _t("Delete"),
            confirm: async () => {
                const res = await this.pos.updateBookingFromPos(booking.id, { state: "cancelled" });
                if (res) this.closeBookingPopover();
            },
            cancel: () => { },
        });
    }

    // ---- Event / Celebration fields follow the selected booking type ----
    get modalIsEventType() {
        const typeId = parseInt(this.state.newBooking.appointment_type_id);
        const type = typeId && this.allAppointmentTypes.find((t) => t.id === typeId);
        return Boolean(type && type.is_event_booking);
    }

    getBookingColorClass(booking) {
        switch (booking.state) {
            case "checked_in":
                return "o_bk_pill_attended";
            case "no_show":
                return "o_bk_pill_no_show";
            case "checked_out":
                return "o_bk_pill_done";
            case "pending_payment":
                return "o_bk_pill_pending";
            default: {
                // Booked, start time passed and guest not checked in yet: late (orange).
                const late = booking.startTimestamp && booking.startTimestamp < luxon.DateTime.now().toMillis();
                return late ? "o_bk_pill_booked o_bk_pill_late" : "o_bk_pill_booked";
            }
        }
    }

    get calendarPeriodLabel() {
        const p = this.state.calendarPeriod;
        if (p === "day") return _t("Day");
        if (p === "week") return _t("Week");
        if (p === "month") return _t("Month");
        if (p === "quarter") return _t("Quarter");
        if (p === "year") return _t("Year");
        if (p === "custom") return _t("Custom Range");
        return _t("Day");
    }

    // ---- Odoo-style search panel (Filters / Group By / Favorites) ----

    get filterItems() {
        let prevGroup = null;
        return BOOKING_FILTERS.map((f) => {
            const item = {
                key: f.key,
                label: f.label,
                isActive: this.state.activeFilters.includes(f.key),
                separatorBefore: prevGroup !== null && prevGroup !== f.group,
            };
            prevGroup = f.group;
            return item;
        });
    }

    get activeFilterLabels() {
        return BOOKING_FILTERS.filter((f) => this.state.activeFilters.includes(f.key)).map((f) => f.label);
    }

    get activeFavorite() {
        return this.state.favorites.find((f) => f.id === this.state.activeFavoriteId) || null;
    }

    get _currentUserId() {
        return this.pos?.user?.id || null;
    }

    _matchesActiveFilters(b) {
        const active = BOOKING_FILTERS.filter((f) => this.state.activeFilters.includes(f.key));
        const uid = this._currentUserId;
        const groups = {};
        for (const f of active) (groups[f.group] ||= []).push(f);
        if (!Object.values(groups).every((fs) => fs.some((f) => f.match(b, uid)))) return false;
        return (this.state.customFilters || []).every((cf) => this._matchesCustomFilter(b, cf));
    }

    // ---- Custom Filter... ----
    _customFilterField(key) {
        return CUSTOM_FILTER_FIELDS.find((f) => f.key === key) || CUSTOM_FILTER_FIELDS[0];
    }

    customFilterOperators(fieldKey) {
        return CUSTOM_FILTER_OPERATORS[this._customFilterField(fieldKey).type];
    }

    _customFilterOperator(rule) {
        const ops = this.customFilterOperators(rule.field);
        return ops.find((o) => o.key === rule.operator) || ops[0];
    }

    _matchesCustomFilter(b, rule) {
        const field = this._customFilterField(rule.field);
        return this._customFilterOperator(rule).test(field.get(b), rule.value ?? "");
    }

    customFilterLabel(rule) {
        const field = this._customFilterField(rule.field);
        const op = this._customFilterOperator(rule);
        if (op.noValue) return `${field.label} ${op.label}`;
        let value = rule.value;
        if (field.type === "selection") value = BOOKING_STATUS_GROUPS.find((g) => g.key === value)?.label || value;
        return `${field.label} ${op.label} ${value}`;
    }

    get customFilterFields() {
        return CUSTOM_FILTER_FIELDS;
    }

    get bookingStatusGroups() {
        return BOOKING_STATUS_GROUPS;
    }

    _newCustomRule() {
        return { field: "customer", operator: "ilike", value: "" };
    }

    openCustomFilterDialog() {
        this.state.showFilterDropdown = false;
        this.state.customFilterDialog = { rules: [this._newCustomRule()] };
    }

    closeCustomFilterDialog() {
        this.state.customFilterDialog = null;
    }

    addCustomRule() {
        this.state.customFilterDialog.rules.push(this._newCustomRule());
    }

    removeCustomRule(index) {
        this.state.customFilterDialog.rules.splice(index, 1);
    }

    onCustomRuleField(rule, fieldKey) {
        rule.field = fieldKey;
        rule.operator = this.customFilterOperators(fieldKey)[0].key;
        rule.value = this._customFilterField(fieldKey).type === "selection" ? BOOKING_STATUS_GROUPS[0].key : "";
    }

    applyCustomFilter() {
        const rules = this.state.customFilterDialog.rules.filter((r) => this._customFilterOperator(r).noValue || `${r.value ?? ""}`.trim() !== "");
        this.state.customFilters = [
            ...this.state.customFilters,
            ...rules.map((r) => ({ ...r, id: `cf_${Date.now()}_${(this._customFilterSeq = (this._customFilterSeq || 0) + 1)}` })),
        ];
        this.state.activeFavoriteId = null;
        this.state.customFilterDialog = null;
    }

    // ---- Group By ----
    get groupByItems() {
        return SEARCH_GROUPBYS.map((key) => ({
            key,
            label: PIVOT_GROUPBYS[key].label,
            isActive: this.state.groupBy.includes(key),
        }));
    }

    get customGroupOptions() {
        return Object.entries(PIVOT_GROUPBYS)
            .filter(([key]) => !SEARCH_GROUPBYS.includes(key))
            .map(([key, gb]) => ({ key, label: gb.label }));
    }

    toggleGroupBy(key) {
        const list = this.state.groupBy;
        this._setGroupBy(list.includes(key) ? list.filter((k) => k !== key) : [...list, key]);
    }

    onCustomGroupSelect(ev) {
        const key = ev.target.value;
        ev.target.value = "";
        if (key && !this.state.groupBy.includes(key)) {
            this._setGroupBy([...this.state.groupBy, key]);
        }
    }

    _setGroupBy(list) {
        this.state.groupBy = list;
        this.state.listOpenGroups = [];
        this.state.activeFavoriteId = null;
        // Like Odoo, the search Group By drives the pivot rows.
        this.state.pivot.rowGroupBys = list.length ? [...list] : ["month", "resource"];
        this.state.pivot.rowCollapsed = [];
    }

    /** Facets of the search bar, one per filter group / custom filter / group by (Odoo layout). */
    get searchFacets() {
        if (this.activeFavorite) {
            return [{ key: "fav", type: "favorite", icon: "star", values: [this.activeFavorite.name], sep: "or" }];
        }
        const facets = [];
        const active = BOOKING_FILTERS.filter((f) => this.state.activeFilters.includes(f.key));
        const groups = [...new Set(active.map((f) => f.group))];
        for (const g of groups) {
            facets.push({
                key: `filter_${g}`,
                type: "filter",
                icon: "filter_alt",
                group: g,
                values: active.filter((f) => f.group === g).map((f) => f.label),
                sep: "or",
            });
        }
        for (const cf of this.state.customFilters) {
            facets.push({ key: cf.id, type: "custom", icon: "filter_alt", id: cf.id, values: [this.customFilterLabel(cf)], sep: "or" });
        }
        if (this.state.groupBy.length) {
            facets.push({
                key: "groupby",
                type: "groupby",
                icon: "stacks",
                values: this.state.groupBy.map((k) => PIVOT_GROUPBYS[k].label),
                sep: ">",
            });
        }
        return facets;
    }

    removeFacet(facet) {
        if (facet.type === "favorite") {
            this.clearFilters();
            this.state.searchQuery = "";
        } else if (facet.type === "filter") {
            const keys = BOOKING_FILTERS.filter((f) => f.group === facet.group).map((f) => f.key);
            this.state.activeFilters = this.state.activeFilters.filter((k) => !keys.includes(k));
        } else if (facet.type === "custom") {
            this.state.customFilters = this.state.customFilters.filter((cf) => cf.id !== facet.id);
        } else if (facet.type === "groupby") {
            this._setGroupBy([]);
        }
        this.state.activeFavoriteId = null;
    }

    toggleFilter(key) {
        const list = this.state.activeFilters;
        this.state.activeFilters = list.includes(key) ? list.filter((k) => k !== key) : [...list, key];
        this.state.activeFavoriteId = null;
    }

    clearFilters() {
        this.state.activeFilters = [];
        this.state.customFilters = [];
        if (this.state.groupBy.length) this._setGroupBy([]);
        this.state.activeFavoriteId = null;
    }

    onSearchKeydown(ev) {
        // Like Odoo: Backspace in an empty search input removes the last facet.
        if (ev.key === "Backspace" && !ev.target.value) {
            const facets = this.searchFacets;
            if (facets.length) this.removeFacet(facets[facets.length - 1]);
        } else if (ev.key === "Escape" || ev.key === "Enter") {
            this.state.showFilterDropdown = false;
        }
    }

    get _favoritesStorageKey() {
        return `hudson_pos_booking.search_favorites.${this.pos?.config?.id || 0}`;
    }

    _loadFavorites() {
        try {
            const raw = window.localStorage.getItem(this._favoritesStorageKey);
            const parsed = raw ? JSON.parse(raw) : [];
            return Array.isArray(parsed) ? parsed : [];
        } catch {
            return [];
        }
    }

    _storeFavorites() {
        try {
            window.localStorage.setItem(this._favoritesStorageKey, JSON.stringify(this.state.favorites));
        } catch {
            // Storage full or disabled: favorites stay for this session only.
        }
    }

    toggleSaveFavorite() {
        this.state.showSaveFavorite = !this.state.showSaveFavorite;
        if (this.state.showSaveFavorite && !this.state.favoriteName) {
            this.state.favoriteName = this.activeFilterLabels.join(", ") || _t("Bookings");
        }
    }

    saveFavorite() {
        const name = (this.state.favoriteName || "").trim();
        if (!name) return;
        const fav = {
            id: `fav_${Date.now()}`,
            name,
            filters: [...this.state.activeFilters],
            customFilters: this.state.customFilters.map((cf) => ({ ...cf })),
            groupBy: [...this.state.groupBy],
            searchQuery: this.state.searchQuery || "",
        };
        this.state.favorites = [...this.state.favorites, fav];
        this._storeFavorites();
        this.state.activeFavoriteId = fav.id;
        this.state.showSaveFavorite = false;
        this.state.favoriteName = "";
    }

    applyFavorite(fav) {
        if (this.state.activeFavoriteId === fav.id) {
            this.clearFilters();
            this.state.searchQuery = "";
            return;
        }
        const validKeys = BOOKING_FILTERS.map((f) => f.key);
        this.state.activeFilters = (fav.filters || []).filter((k) => validKeys.includes(k));
        this.state.customFilters = (fav.customFilters || []).map((cf) => ({ ...cf }));
        this._setGroupBy((fav.groupBy || []).filter((k) => PIVOT_GROUPBYS[k]));
        this.state.searchQuery = fav.searchQuery || "";
        this.state.activeFavoriteId = fav.id;
    }

    removeFavorite(fav) {
        this.state.favorites = this.state.favorites.filter((f) => f.id !== fav.id);
        this._storeFavorites();
        if (this.state.activeFavoriteId === fav.id) {
            this.state.activeFavoriteId = null;
        }
    }

    get periodTitle() {
        const cur = this.state.currentDate;
        const p = this.state.calendarPeriod;
        if (p === "day") {
            return cur.toFormat("EEEE, MMMM d, yyyy");
        } else if (p === "week") {
            const start = cur.startOf("week");
            const end = cur.endOf("week");
            return `${start.toFormat("MMM d")} - ${end.toFormat("MMM d, yyyy")}`;
        } else if (p === "month") {
            return cur.toFormat("MMMM yyyy");
        } else if (p === "quarter") {
            const q = Math.ceil(cur.month / 3);
            return `Q${q} ${cur.year}`;
        } else if (p === "year") {
            return cur.toFormat("yyyy");
        } else if (p === "custom") {
            return `${this.state.customStartDate} → ${this.state.customEndDate}`;
        }
        return cur.toFormat("EEEE, MMMM d, yyyy");
    }

    togglePeriodDropdown() {
        this.state.showPeriodDropdown = !this.state.showPeriodDropdown;
        if (this.state.showPeriodDropdown) {
            this.state.showFilterDropdown = false;
        }
    }

    selectPeriod(period) {
        this.state.calendarPeriod = period;
        this.state.showPeriodDropdown = false;
    }

    applyCustomDateRange() {
        if (!this.state.customStartDate || !this.state.customEndDate) return;
        this.state.calendarPeriod = "custom";
        this.state.showPeriodDropdown = false;
    }

    openFilterDropdown() {
        if (!this.state.showFilterDropdown) {
            this.state.showFilterDropdown = true;
            this.state.showPeriodDropdown = false;
        }
    }

    toggleFilterDropdown() {
        this.state.showFilterDropdown = !this.state.showFilterDropdown;
        if (this.state.showFilterDropdown) {
            this.state.showPeriodDropdown = false;
        }
    }


    get currentFormattedDate() {
        return this.state.currentDate.toFormat("EEEE, MMMM d, yyyy");
    }

    get activeTables() {
        const tableModel = this.pos.models["restaurant.table"];
        if (!tableModel) return [];
        const list = typeof tableModel.getAll === "function" ? tableModel.getAll() : (Array.isArray(tableModel) ? tableModel : []);
        const tables = list.filter(t => t && t.active);
        return tables.sort((a, b) => {
            const numA = parseInt(a.table_number) || 0;
            const numB = parseInt(b.table_number) || 0;
            return numA - numB;
        });
    }

    get totalRestaurantSeats() {
        return this.activeTables.reduce((sum, t) => sum + (t.seats || 0), 0) || 88;
    }

    get totalAvailableSeats() {
        const curDateStr = this.state.currentDate.toFormat("yyyy-MM-dd");
        const occupied = this.allBookings
            .filter(b => b && b.startDateStr === curDateStr && ["confirmed", "checked_in"].includes(b.state))
            .reduce((sum, b) => sum + (b.party_size || 0), 0);
        return Math.max(0, this.totalRestaurantSeats - occupied);
    }

    _toDateInputStr(val) {
        if (!val) return "";
        if (typeof val === "object" && typeof val.toFormat === "function") {
            return val.isValid ? val.toFormat("yyyy-MM-dd") : "";
        }
        if (val instanceof Date) {
            return luxon.DateTime.fromJSDate(val).toFormat("yyyy-MM-dd");
        }
        const s = String(val).trim();
        return /^\d{4}-\d{2}-\d{2}/.test(s) ? s.substring(0, 10) : "";
    }

    _extractRecId(val) {
        if (!val) return null;
        if (typeof val === "object") {
            return Array.isArray(val) ? (val[0] || null) : (val.id || null);
        }
        const n = parseInt(val);
        return Number.isNaN(n) ? null : n;
    }

    getTableOwnerAppointmentTypeId(tableOrId) {
        const tbl = typeof tableOrId === "object"
            ? tableOrId
            : this.activeTables.find(t => t.id === parseInt(tableOrId));
        if (!tbl) return null;
        const resId = this._extractRecId(tbl.appointment_resource_id);
        if (!resId) return null;
        for (const at of this.allAppointmentTypes) {
            const resList = Array.isArray(at.resource_ids) ? at.resource_ids : [];
            if (resList.some(r => this._extractRecId(r) === resId)) {
                return at.id;
            }
        }
        return null;
    }

    get availableModalTables() {
        const selectedTypeId = parseInt(this.state.newBooking.appointment_type_id) || parseInt(this.defaultAppointmentTypeId) || null;
        return this.activeTables.filter(tbl => {
            const ownerTypeId = this.getTableOwnerAppointmentTypeId(tbl);
            return !ownerTypeId || !selectedTypeId || ownerTypeId === selectedTypeId;
        });
    }

    onModalEventTypeChange(newTypeId) {
        this.state.newBooking.appointment_type_id = newTypeId;
        if (!this.state.editingBookingId && newTypeId) {
            this.state.newBooking.duration_hours = String(this.getTypeDurationHours(newTypeId));
        }
        const curTableId = parseInt(this.state.newBooking.table_id);
        if (curTableId) {
            const ownerTypeId = this.getTableOwnerAppointmentTypeId(curTableId);
            const selectedTypeId = parseInt(newTypeId) || null;
            if (ownerTypeId && selectedTypeId && ownerTypeId !== selectedTypeId) {
                const compatible = this.availableModalTables;
                this.state.newBooking.table_id = compatible.length ? compatible[0].id : "";
            }
        }
    }

    // ==========================================
    // Create / Edit Booking dialog helpers
    // ==========================================
    tableLabel(tbl) {
        if (!tbl) return "";
        return `Table ${tbl.table_number || tbl.name} (\u{1FA91}${tbl.seats || 0})`;
    }

    onModalTableChange(ev) {
        if (ev.target.value) {
            this.state.newBooking.table_id = ev.target.value;
        }
        // The select only adds a table, like Odoo's tag field input: keep it empty.
        ev.target.value = "";
    }

    get modalEndTime() {
        const { start_time, duration_hours } = this.state.newBooking;
        if (!start_time) return "";
        const [h, m] = start_time.split(":").map(Number);
        const total = (h * 60 + m + Math.round(parseFloat(duration_hours || 2.0) * 60)) % (24 * 60);
        return `${String(Math.floor(total / 60)).padStart(2, "0")}:${String(total % 60).padStart(2, "0")}`;
    }

    /** Start of the booking in the dialog, as a luxon DateTime (local time). */
    get modalStartDateTime() {
        const { date_str, start_time } = this.state.newBooking;
        if (!date_str) return false;
        const dt = luxon.DateTime.fromFormat(`${date_str} ${start_time || "00:00"}`, "yyyy-MM-dd HH:mm");
        return dt.isValid ? dt : false;
    }

    /** End of the booking in the dialog (start + duration), as a luxon DateTime. */
    get modalEndDateTime() {
        const start = this.modalStartDateTime;
        if (!start) return false;
        return start.plus({ minutes: Math.round(parseFloat(this.state.newBooking.duration_hours || 2.0) * 60) });
    }

    /** Start -> End chosen in the date range picker of the booking dialog. */
    onModalRangeApply(start, end) {
        if (!start) return;
        const startMin = start.startOf("minute");
        // The end can be any later date and time (several days included), like Odoo.
        const minutes = end ? Math.round(end.startOf("minute").diff(startMin, "minutes").minutes) : 0;
        this.state.newBooking.date_str = startMin.toFormat("yyyy-MM-dd");
        this.state.newBooking.start_time = startMin.toFormat("HH:mm");
        if (minutes > 0) {
            this.state.newBooking.duration_hours = String(minutes / 60);
        }
    }

    /** Start date-time field of the booking dialog ("yyyy-MM-ddTHH:mm"). */
    onModalStartChange(ev) {
        const [date, time] = (ev.target.value || "").split("T");
        if (!date) return;
        this.state.newBooking.date_str = date;
        this.state.newBooking.start_time = (time || "00:00").slice(0, 5);
    }

    onModalEndTimeChange(ev) {
        const value = ev.target.value;
        const start = this.state.newBooking.start_time;
        if (!value || !start) return;
        const [sh, sm] = start.split(":").map(Number);
        const [eh, em] = value.split(":").map(Number);
        let minutes = eh * 60 + em - (sh * 60 + sm);
        if (minutes <= 0) {
            minutes += 24 * 60; // ends after midnight
        }
        if (minutes > 12 * 60) {
            // e.g. end 18:59 for a 19:00 start: almost surely a typo, not a 24 h booking.
            this.pos.dialog.add(AlertDialog, {
                title: _t("Check the end time"),
                body: _t("The end time must be after the start time (bookings over midnight can last up to 12 hours)."),
            });
            ev.target.value = this.modalEndTime;
            return;
        }
        this.state.newBooking.duration_hours = String(minutes / 60);
    }

    get modalAvailableSeats() {
        const { date_str, start_time, duration_hours } = this.state.newBooking;
        if (!date_str || !start_time) return this.totalAvailableSeats;
        const [h, m] = start_time.split(":").map(Number);
        const reqStart = h * 60 + m;
        const reqEnd = reqStart + Math.round(parseFloat(duration_hours || 2.0) * 60);
        const busyTableIds = new Set();
        for (const b of this.allBookings) {
            if (!b || b.id === this.state.editingBookingId) continue;
            if (b.startDateStr !== date_str || !["confirmed", "checked_in"].includes(b.state)) continue;
            const bStart = Math.round(b.startHourFraction * 60);
            const bEnd = Math.round(b.endHourFraction * 60);
            if (reqStart < bEnd && reqEnd > bStart) {
                for (const t of Array.isArray(b.table_ids) ? b.table_ids : []) {
                    busyTableIds.add(typeof t === "object" && t ? t.id : t);
                }
            }
        }
        return this.activeTables
            .filter(t => !busyTableIds.has(t.id))
            .reduce((sum, t) => sum + (t.seats || 0), 0);
    }

    get modalPartnerOptions() {
        const partnerModel = this.pos.models["res.partner"];
        if (!partnerModel || typeof partnerModel.getAll !== "function") return [];
        return partnerModel.getAll().filter(p => p && p.name).slice(0, 500);
    }

    onModalCustomerChange(name) {
        this.state.newBooking.customer_partner = name;
        const partner = this.modalPartnerOptions.find(p => p.name === name);
        this.state.newBooking.partner_id = partner ? partner.id : false;
        if (!partner) return;
        const b = this.state.newBooking;
        b.customer_phone = partner.phone || partner.mobile || b.customer_phone;
        b.customer_email = partner.email || b.customer_email;
        if (!b.customer_name) {
            b.customer_name = partner.name;
        }
    }

    get allAppointmentTypes() {
        const typeModel = this.pos.models["appointment.type"];
        if (!typeModel) return [];
        const list = typeof typeModel.getAll === "function" ? typeModel.getAll() : (Array.isArray(typeModel) ? typeModel : []);
        return list.filter(t => Boolean(t));
    }

    get availableAppointmentTypes() {
        const rawEditing = this.state.newBooking?.appointment_type_id;
        const editingTypeId = rawEditing ? parseInt(rawEditing) : null;
        const rawCfg = this.pos.config.booking_appointment_type_id;
        const cfgId = typeof rawCfg === "object" && rawCfg
            ? (Array.isArray(rawCfg) ? rawCfg[0] : rawCfg.id)
            : rawCfg;
        const allTypes = this.allAppointmentTypes;
        const hasAnyPublished = allTypes.some(t => t.is_published);
        const categoryOrder = { other: 0, birthday: 1, anniversary: 2, win: 3 };
        return allTypes
            .filter(t =>
                t.is_published ||
                (editingTypeId && t.id === editingTypeId) ||
                (!hasAnyPublished && cfgId && t.id === cfgId)
            )
            .slice()
            .sort((a, b) => {
                const oa = categoryOrder[a.event_category] ?? 9;
                const ob = categoryOrder[b.event_category] ?? 9;
                if (oa !== ob) return oa - ob;
                return (a.id || 0) - (b.id || 0);
            });
    }

    get defaultAppointmentTypeId() {
        const types = this.availableAppointmentTypes;
        const otherType = types.find(t => t.event_category === "other");
        if (otherType) return otherType.id;
        const rawCfg = this.pos.config.booking_appointment_type_id;
        const cfgId = typeof rawCfg === "object" && rawCfg
            ? (Array.isArray(rawCfg) ? rawCfg[0] : rawCfg.id)
            : rawCfg;
        if (cfgId && types.some(t => t.id === cfgId)) return cfgId;
        return types[0]?.id || "";
    }

    get allBookings() {
        const bookingModel = this.pos.models["appointment.booking"];
        if (!bookingModel) return [];
        const list = typeof bookingModel.getAll === "function" ? bookingModel.getAll() : (Array.isArray(bookingModel) ? bookingModel : []);
        return list.filter(b => b && b.state !== "cancelled");
    }

    get displayedBookings() {
        const query = (this.state.searchQuery || "").trim().toLowerCase();
        let list = this.state.showAllDates ? this.allBookings : this.dateBookings;

        if (this.state.showAllDates) {
            list = list.filter((b) => this._matchesActiveFilters(b));

            if (query) {
                list = list.filter(b => {
                    const name = (b.customerDisplayName || "").toLowerCase();
                    const phone = (b.customerDisplayPhone || "").toLowerCase();
                    const tables = (b.tableDisplayNames || "").toLowerCase();
                    const notes = (b.guest_details || "").toLowerCase();
                    const ref = (b.name || "").toLowerCase();
                    const celebrant = (b.celebrant_name || "").toLowerCase();
                    const occasion = (b.occasion_title || "").toLowerCase();
                    const evt = (b.eventTypeName || "").toLowerCase();
                    return name.includes(query) || phone.includes(query) || tables.includes(query) || notes.includes(query) || ref.includes(query) || celebrant.includes(query) || occasion.includes(query) || evt.includes(query);
                });
            }
        }

        return list.slice().sort((a, b) => {
            const tsA = a.startTimestamp || (a.startDateStr ? `${a.startDateStr} ${a.startTimeStr}` : "");
            const tsB = b.startTimestamp || (b.startDateStr ? `${b.startDateStr} ${b.startTimeStr}` : "");
            if (typeof tsA === "number" && typeof tsB === "number" && (tsA || tsB)) {
                return tsA - tsB;
            }
            return String(tsA || "").localeCompare(String(tsB || ""));
        });
    }

    get dateBookings() {
        const cur = this.state.currentDate;
        const p = this.state.calendarPeriod;
        const curDateStr = cur.toFormat("yyyy-MM-dd");
        const query = (this.state.searchQuery || "").trim().toLowerCase();

        return this.allBookings.filter(b => {
            const bDate = b.startDateStr;
            if (!bDate) return false;

            // Period check
            if (p === "day") {
                if (bDate !== curDateStr) return false;
            } else if (p === "week") {
                const s = cur.startOf("week").toFormat("yyyy-MM-dd");
                const e = cur.endOf("week").toFormat("yyyy-MM-dd");
                if (bDate < s || bDate > e) return false;
            } else if (p === "month") {
                const s = cur.startOf("month").toFormat("yyyy-MM-dd");
                const e = cur.endOf("month").toFormat("yyyy-MM-dd");
                if (bDate < s || bDate > e) return false;
            } else if (p === "quarter") {
                const s = cur.startOf("quarter").toFormat("yyyy-MM-dd");
                const e = cur.endOf("quarter").toFormat("yyyy-MM-dd");
                if (bDate < s || bDate > e) return false;
            } else if (p === "year") {
                const s = cur.startOf("year").toFormat("yyyy-MM-dd");
                const e = cur.endOf("year").toFormat("yyyy-MM-dd");
                if (bDate < s || bDate > e) return false;
            } else if (p === "custom") {
                if (bDate < this.state.customStartDate || bDate > this.state.customEndDate) return false;
            }

            // Search panel filters (Booked / Checked In / ... / Prepaid Food)
            if (!this._matchesActiveFilters(b)) return false;

            // Search query check
            if (query) {
                const name = (b.customerDisplayName || "").toLowerCase();
                const phone = (b.customerDisplayPhone || "").toLowerCase();
                const tables = (b.tableDisplayNames || "").toLowerCase();
                const ref = (b.name || "").toLowerCase();
                const celebrant = (b.celebrant_name || "").toLowerCase();
                const occasion = (b.occasion_title || "").toLowerCase();
                const evt = (b.eventTypeName || "").toLowerCase();
                if (!name.includes(query) && !phone.includes(query) && !tables.includes(query) && !ref.includes(query) && !celebrant.includes(query) && !occasion.includes(query) && !evt.includes(query)) {
                    return false;
                }
            }
            return true;
        });
    }

    get upcomingBookingsSummary() {
        const curDateStr = this.state.currentDate.toFormat("yyyy-MM-dd");
        const future = this.allBookings.filter(b => b.startDateStr && b.startDateStr > curDateStr);
        if (!future.length) return null;
        future.sort((a, b) => {
            const dA = a.startDateStr || "";
            const dB = b.startDateStr || "";
            return String(dA).localeCompare(String(dB));
        });
        const earliestDate = future[0].startDateStr;
        const count = future.filter(b => b.startDateStr === earliestDate).length;
        const dt = luxon.DateTime.fromISO(earliestDate);
        return {
            dateStr: earliestDate,
            formattedDate: dt.isValid ? dt.toFormat("ccc, LLL d") : earliestDate,
            count: count,
        };
    }

    jumpToDate(dateStr) {
        if (!dateStr) return;
        const dt = luxon.DateTime.fromISO(dateStr);
        if (dt.isValid) {
            this.state.currentDate = dt.startOf("day");
        }
    }

    getBookingsForTable(tableId, bookings = null) {
        const tid = parseInt(tableId);
        // `bookings`: the gantt's bookings computed once per draw (else recomputed per row)
        return (bookings || this.ganttBookings).filter(b => {
            if (b.tableRecords && b.tableRecords.length) {
                if (b.tableRecords.some(t => t && (t.id === tid || t.id === tableId))) {
                    return true;
                }
            }
            const raw = b.table_ids;
            if (Array.isArray(raw)) {
                return raw.some(t => {
                    const id = typeof t === "object" && t ? t.id : t;
                    return id === tid || id === tableId;
                });
            } else if (raw instanceof Set) {
                return Array.from(raw).some(t => {
                    const id = typeof t === "object" && t ? t.id : t;
                    return id === tid || id === tableId;
                });
            } else if (raw && typeof raw === "object") {
                return raw.id === tid || raw.id === tableId;
            } else if (raw) {
                return raw === tid || raw === tableId;
            }
            return false;
        });
    }

    get unassignedBookings() {
        return this.getUnassignedBookings();
    }

    getUnassignedBookings(bookings = null) {
        return (bookings || this.ganttBookings).filter(b => {
            const hasRecs = b.tableRecords && b.tableRecords.length > 0;
            const hasRaw = b.table_ids && (Array.isArray(b.table_ids) ? b.table_ids.length > 0 : (b.table_ids instanceof Set ? b.table_ids.size > 0 : Boolean(b.table_ids)));
            return !hasRecs && !hasRaw;
        });
    }

    get bookedList() {
        const list = this.state.showAllDates ? this.displayedBookings : this.dateBookings;
        return list.filter(b => b.state === "confirmed");
    }

    get checkedInList() {
        const list = this.state.showAllDates ? this.displayedBookings : this.dateBookings;
        return list.filter(b => b.state === "checked_in");
    }

    get noShowList() {
        const list = this.state.showAllDates ? this.displayedBookings : this.dateBookings;
        return list.filter(b => b.state === "no_show");
    }

    get checkedOutList() {
        const list = this.state.showAllDates ? this.displayedBookings : this.dateBookings;
        return list.filter(b => b.state === "checked_out");
    }

    /** Other tables of a multi-table booking, shown while its table is unchanged. */
    get modalExtraTables() {
        const b = this.state.newBooking;
        if (!this.state.editingBookingId || String(b.table_id || "") !== (b.orig_table_id || "")) return [];
        const first = parseInt(b.table_id);
        return this.activeTables.filter((t) => t.id !== first && (b.orig_table_ids || []).includes(t.id));
    }

    get modalSelectedTable() {
        const tid = parseInt(this.state.newBooking.table_id);
        if (!tid) return null;
        return this.activeTables.find(t => t.id === tid);
    }

    get modalFormattedTimeRange() {
        const { date_str, start_time, duration_hours } = this.state.newBooking;
        if (!date_str || !start_time) return "";
        try {
            const dt = luxon.DateTime.fromFormat(`${date_str} ${start_time}`, "yyyy-MM-dd HH:mm");
            if (!dt.isValid) return `${date_str} ${start_time}`;
            const dtEnd = dt.plus({ hours: parseFloat(duration_hours || 2.0) });
            return `${dt.toFormat("d MMM, h:mm a")} → ${dtEnd.toFormat("h:mm a")}`;
        } catch {
            return `${date_str} ${start_time}`;
        }
    }

    // ==========================================
    // Calendar Month Grid Computation
    // ==========================================
    get calendarWeeks() {
        try {
            if (!this.state.currentDate || typeof this.state.currentDate.startOf !== "function") {
                this.state.currentDate = luxon.DateTime.now().startOf("day");
            }
            const startOfMonth = this.state.currentDate.startOf("month");
            const endOfMonth = this.state.currentDate.endOf("month");

            let curr = startOfMonth;
            let safetyCount = 0;
            while (curr.weekday !== 7 && safetyCount < 7) {
                curr = curr.minus({ days: 1 });
                safetyCount++;
            }

            const weeks = [];
            const allBookings = this.allBookings || [];
            const query = (this.state.searchQuery || "").trim().toLowerCase();

            for (let w = 0; w < 6; w++) {
                const days = [];
                const weekNumber = curr.weekNumber || (w + 1);
                for (let d = 0; d < 7; d++) {
                    const dateStr = curr.toFormat("yyyy-MM-dd");
                    const isCurrentMonth = curr.month === this.state.currentDate.month;
                    const isToday = curr.hasSame(luxon.DateTime.now(), "day");
                    const isSelected = curr.hasSame(this.state.currentDate, "day");

                    const dayBookings = allBookings.filter(b => {
                        if (!b || b.startDateStr !== dateStr) return false;
                        if (!this._matchesActiveFilters(b)) return false;
                        if (query) {
                            const name = (b.customerDisplayName || "").toLowerCase();
                            const phone = (b.customerDisplayPhone || "").toLowerCase();
                            const tables = (b.tableDisplayNames || "").toLowerCase();
                            const celebrant = (b.celebrant_name || "").toLowerCase();
                            const evt = (b.eventTypeName || "").toLowerCase();
                            if (!name.includes(query) && !phone.includes(query) && !tables.includes(query) && !celebrant.includes(query) && !evt.includes(query)) {
                                return false;
                            }
                        }
                        return true;
                    });

                    days.push({
                        date: curr,
                        dateStr: dateStr,
                        dayNumber: curr.day,
                        isCurrentMonth,
                        isToday,
                        isSelected,
                        bookings: dayBookings,
                    });
                    curr = curr.plus({ days: 1 });
                }
                weeks.push({
                    weekNumber,
                    days,
                });
                if (curr > endOfMonth && w >= 4) {
                    break;
                }
            }
            return weeks;
        } catch (err) {
            console.error("Error in calendarWeeks:", err);
            return [];
        }
    }

    // Mini Calendar Month Widget for Right Sidebar
    get miniCalendarWeeks() {
        const startOfMonth = this.state.currentDate.startOf("month");
        const endOfMonth = this.state.currentDate.endOf("month");
        let curr = startOfMonth;
        while (curr.weekday !== 7) {
            curr = curr.minus({ days: 1 });
        }
        const weeks = [];
        for (let w = 0; w < 6; w++) {
            const days = [];
            for (let d = 0; d < 7; d++) {
                days.push({
                    date: curr,
                    dateStr: curr.toFormat("yyyy-MM-dd"),
                    dayNumber: curr.day,
                    isCurrentMonth: curr.month === this.state.currentDate.month,
                    isToday: curr.hasSame(luxon.DateTime.now(), "day"),
                    isSelected: curr.hasSame(this.state.currentDate, "day"),
                });
                curr = curr.plus({ days: 1 });
            }
            weeks.push(days);
            if (curr > endOfMonth && w >= 4) break;
        }
        return weeks;
    }

    get miniCalendarMonthTitle() {
        return this.state.currentDate.toFormat("MMM yyyy");
    }

    // Navigation
    /** Move a custom range by its own length (Odoo's gantt arrows on a custom range). */
    _shiftCustomRange(direction) {
        const s = luxon.DateTime.fromISO(this.state.customStartDate || "");
        const e = luxon.DateTime.fromISO(this.state.customEndDate || "");
        if (!s.isValid || !e.isValid || e < s) return false;
        const days = Math.round(e.diff(s, "days").days) + 1;
        const shift = { days: days * direction };
        this.state.customStartDate = s.plus(shift).toFormat("yyyy-MM-dd");
        this.state.customEndDate = e.plus(shift).toFormat("yyyy-MM-dd");
        this.state.currentDate = s.plus(shift).startOf("day");
        return true;
    }

    prevPeriod() {
        const p = this.state.calendarPeriod;
        if (p === "custom" && this.state.viewMode === "gantt" && this._shiftCustomRange(-1)) {
            return;
        }
        if (p === "year") {
            this.state.currentDate = this.state.currentDate.minus({ years: 1 });
        } else if (p === "quarter") {
            this.state.currentDate = this.state.currentDate.minus({ months: 3 });
        } else if (p === "month" || this.state.viewMode === "calendar") {
            this.state.currentDate = this.state.currentDate.minus({ months: 1 });
        } else if (p === "week") {
            this.state.currentDate = this.state.currentDate.minus({ weeks: 1 });
        } else {
            this.state.currentDate = this.state.currentDate.minus({ days: 1 });
        }
    }

    nextPeriod() {
        const p = this.state.calendarPeriod;
        if (p === "custom" && this.state.viewMode === "gantt" && this._shiftCustomRange(1)) {
            return;
        }
        if (p === "year") {
            this.state.currentDate = this.state.currentDate.plus({ years: 1 });
        } else if (p === "quarter") {
            this.state.currentDate = this.state.currentDate.plus({ months: 3 });
        } else if (p === "month" || this.state.viewMode === "calendar") {
            this.state.currentDate = this.state.currentDate.plus({ months: 1 });
        } else if (p === "week") {
            this.state.currentDate = this.state.currentDate.plus({ weeks: 1 });
        } else {
            this.state.currentDate = this.state.currentDate.plus({ days: 1 });
        }
    }

    today() {
        this.state.currentDate = luxon.DateTime.now().startOf("day");
    }

    setCalendarPeriod(period) {
        this.state.calendarPeriod = period;
    }

    selectDate(dateObj) {
        this.state.currentDate = dateObj;
    }

    setViewMode(mode) {
        this.state.viewMode = mode;
        if (mode === "gantt") {
            this.state.hideResourcesFacet = false;
        }
    }

    removeResourcesFacet() {
        this.state.hideResourcesFacet = true;
    }

    get viewSwitcherEntries() {
        return VIEW_SWITCHER_ENTRIES;
    }

    get measureOptions() {
        return BOOKING_MEASURES;
    }

    formatArrival(b) {
        if (!b.startTimestamp) return b.startDateStr || "";
        return luxon.DateTime.fromMillis(b.startTimestamp)
            .toFormat("d LLL, h:mm a")
            .replace("AM", "am")
            .replace("PM", "pm");
    }

    statusLabel(b) {
        return statusGroupOf(b).label;
    }

    statusKey(b) {
        return statusGroupOf(b).key;
    }

    isLate(b) {
        return statusGroupOf(b).key === "booked" && b.startTimestamp && b.startTimestamp < luxon.DateTime.now().toMillis();
    }

    bookingTables(b) {
        return b.tableRecords || [];
    }

    _matchesQuery(b) {
        const query = (this.state.searchQuery || "").trim().toLowerCase();
        if (!query) return true;
        return [b.customerDisplayName, b.customerDisplayPhone, b.tableDisplayNames, b.name, b.celebrant_name, b.occasion_title, b.eventTypeName, b.guest_details]
            .some((v) => (v || "").toLowerCase().includes(query));
    }

    // ---- List view (Odoo list: latest arrival first, pager, guests sum) ----
    get listAllRecords() {
        const list = this.state.showAllDates ? this.displayedBookings : this.dateBookings;
        return list.slice().sort((a, b) => (b.startTimestamp || 0) - (a.startTimestamp || 0));
    }

    get listPager() {
        const total = this.listAllRecords.length;
        let offset = this.state.listOffset;
        if (offset >= total) offset = 0;
        const end = Math.min(offset + LIST_LIMIT, total);
        return { total, offset, end, label: total ? `${offset + 1}-${end}` : "0" };
    }

    get listRecords() {
        const { offset, end } = this.listPager;
        return this.listAllRecords.slice(offset, end);
    }

    /** Rows of the grouped list: group headers (nested by Group By) and the records of open groups. */
    get listGroupRows() {
        const groupBys = this.state.groupBy;
        const open = this.state.listOpenGroups;
        const rows = [];
        const walk = (records, depth, path) => {
            const gb = PIVOT_GROUPBYS[groupBys[depth]];
            const byKey = new Map();
            for (const b of records) {
                const k = gb.key(b);
                if (!byKey.has(k)) byKey.set(k, []);
                byKey.get(k).push(b);
            }
            for (const k of [...byKey.keys()].sort(gb.compare)) {
                const recs = byKey.get(k);
                const p = [...path, k];
                const key = JSON.stringify(p);
                const isOpen = open.includes(key);
                rows.push({
                    type: "group",
                    key,
                    depth,
                    title: gb.title(k),
                    count: recs.length,
                    guests: measureValue(recs, "guests"),
                    isOpen,
                });
                if (!isOpen) continue;
                if (depth + 1 < groupBys.length) {
                    walk(recs, depth + 1, p);
                } else {
                    for (const b of recs) rows.push({ type: "record", key: `r_${key}_${b.id}`, depth: depth + 1, record: b });
                }
            }
        };
        walk(this.listAllRecords, 0, []);
        return rows;
    }

    toggleListGroup(key) {
        const open = this.state.listOpenGroups;
        this.state.listOpenGroups = open.includes(key) ? open.filter((k) => k !== key) : [...open, key];
    }

    get listGuestsTotal() {
        return measureValue(this.listAllRecords, "guests");
    }

    listPagerMove(direction) {
        const { total, offset } = this.listPager;
        if (total <= LIST_LIMIT) return;
        let next = offset + direction * LIST_LIMIT;
        if (next >= total) next = 0;
        if (next < 0) next = Math.floor((total - 1) / LIST_LIMIT) * LIST_LIMIT;
        this.state.listOffset = next;
    }

    // ---- Kanban view: one column per status, like Odoo's grouped kanban ----
    get kanbanColumns() {
        const groupBy = this.state.groupBy[0];
        if (groupBy && groupBy !== "status") {
            const gb = PIVOT_GROUPBYS[groupBy];
            const byKey = new Map();
            for (const b of this.dateBookings) {
                const k = gb.key(b);
                if (!byKey.has(k)) byKey.set(k, []);
                byKey.get(k).push(b);
            }
            return [...byKey.keys()].sort(gb.compare).map((k) => {
                const records = byKey.get(k).sort((a, b) => (a.startTimestamp || 0) - (b.startTimestamp || 0));
                const key = `${groupBy}:${k}`;
                return {
                    key,
                    label: gb.title(k),
                    records,
                    guests: records.reduce((sum, b) => sum + (Number(b.party_size) || 0), 0),
                    folded: this.state.foldedKanbanColumns.includes(key),
                };
            });
        }
        const columns = BOOKING_STATUS_GROUPS.map((g) => ({
            ...g,
            records: [],
            guests: 0,
            folded: this.state.foldedKanbanColumns.includes(g.key),
        }));
        for (const b of this.dateBookings) {
            const col = columns.find((c) => c.key === statusGroupOf(b).key);
            col.records.push(b);
            col.guests += Number(b.party_size) || 0;
        }
        for (const col of columns) {
            col.records.sort((a, b) => (a.startTimestamp || 0) - (b.startTimestamp || 0));
        }
        return columns;
    }

    toggleKanbanColumn(key) {
        const folded = this.state.foldedKanbanColumns;
        this.state.foldedKanbanColumns = folded.includes(key) ? folded.filter((k) => k !== key) : [...folded, key];
    }

    onKanbanStatusClick(b) {
        if (statusGroupOf(b).key === "booked") {
            this.checkInBooking(b);
        } else {
            this.openEditModal(b);
        }
    }

    // ---- Measures dropdown (pivot: multi, graph: single) ----
    toggleMeasuresDropdown() {
        this.state.showMeasuresDropdown = !this.state.showMeasuresDropdown;
    }

    togglePivotMeasure(key) {
        const list = this.state.pivot.measures;
        if (list.includes(key)) {
            if (list.length > 1) {
                this.state.pivot.measures = list.filter((k) => k !== key);
            }
        } else {
            this.state.pivot.measures = BOOKING_MEASURES.map((m) => m.key).filter((k) => k === key || list.includes(k));
        }
    }

    // ---- Pivot view (rows: Month > Resource, columns: Status; expandable headers) ----
    _pivotTree(records, groupBys, collapsed, depth = 0, path = []) {
        const key = JSON.stringify(path);
        const node = { path, key, depth, records, children: [], title: _t("Total") };
        if (depth > 0) {
            const gb = PIVOT_GROUPBYS[groupBys[depth - 1]];
            node.title = gb.title(path[depth - 1]);
        }
        node.isLeaf = !(depth < groupBys.length && !collapsed.includes(key));
        if (!node.isLeaf) {
            const gb = PIVOT_GROUPBYS[groupBys[depth]];
            const groups = new Map();
            for (const b of records) {
                const k = gb.key(b);
                if (!groups.has(k)) groups.set(k, []);
                groups.get(k).push(b);
            }
            node.children = [...groups.keys()]
                .sort(gb.compare)
                .map((k) => this._pivotTree(groups.get(k), groupBys, collapsed, depth + 1, [...path, k]));
        }
        return node;
    }

    _pivotLeaves(node) {
        return node.isLeaf ? [node] : node.children.flatMap((c) => this._pivotLeaves(c));
    }

    _pivotFlatten(node) {
        return [node, ...node.children.flatMap((c) => this._pivotFlatten(c))];
    }

    get pivotMeasures() {
        return BOOKING_MEASURES.filter((m) => this.state.pivot.measures.includes(m.key));
    }

    get pivotTable() {
        const p = this.state.pivot;
        const records = this.dateBookings;
        const measures = this.pivotMeasures;
        const M = measures.length;
        const rowRoot = this._pivotTree(records, p.rowGroupBys, p.rowCollapsed);
        const colRoot = this._pivotTree(records, p.colGroupBys, p.colCollapsed);
        const colLeaves = this._pivotLeaves(colRoot);
        const colNodes = this._pivotFlatten(colRoot);
        const height = Math.max(...colLeaves.map((l) => l.depth)) + 1;

        // Column header rows: each node spans its leaves; an opened root gets a trailing total column.
        const headerRows = [];
        for (let depth = 0; depth < height; depth++) {
            const cells = colNodes
                .filter((n) => n.depth === depth)
                .map((n) => ({
                    node: n,
                    colspan: this._pivotLeaves(n).length * M,
                    rowspan: n.isLeaf ? height - depth : 1,
                }));
            headerRows.push(cells);
        }
        const columns = colRoot.isLeaf ? colLeaves : [...colLeaves, { ...colRoot, isTotal: true }];
        const colGroupBys = p.colGroupBys;
        const matchesColumn = (b, col) =>
            col.path.every((k, i) => PIVOT_GROUPBYS[colGroupBys[i]].key(b) === k);

        const rows = this._pivotFlatten(rowRoot).map((rowNode) => ({
            node: rowNode,
            values: columns.flatMap((col) => {
                const recs = col.isTotal ? rowNode.records : rowNode.records.filter((b) => matchesColumn(b, col));
                return measures.map((m) => ({
                    key: `${col.key}|${m.key}`,
                    value: recs.length ? measureValue(recs, m.key) : "",
                }));
            }),
        }));
        return { headerRows, height, columns, measures, rows, hasData: records.length > 0, hasTotalColumn: !colRoot.isLeaf };
    }

    onPivotHeaderClick(ev, axis, node) {
        const p = this.state.pivot;
        const collapsedKey = axis === "row" ? "rowCollapsed" : "colCollapsed";
        const groupBysKey = axis === "row" ? "rowGroupBys" : "colGroupBys";
        if (!node.isLeaf) {
            p[collapsedKey] = [...p[collapsedKey], node.key];
            this.state.pivotMenu = null;
            return;
        }
        if (node.depth < p[groupBysKey].length) {
            p[collapsedKey] = p[collapsedKey].filter((k) => k !== node.key);
            return;
        }
        // Deepest level: let the user pick a field to group by, like Odoo.
        const rect = ev.currentTarget.getBoundingClientRect();
        const host = ev.currentTarget.closest(".pos-booking-pivot").getBoundingClientRect();
        this.state.pivotMenu = {
            axis,
            key: node.key,
            depth: node.depth,
            top: rect.bottom - host.top + ev.currentTarget.closest(".pos-booking-pivot").scrollTop,
            left: rect.left - host.left,
        };
    }

    get pivotMenuOptions() {
        const menu = this.state.pivotMenu;
        if (!menu) return [];
        const used = menu.axis === "row" ? this.state.pivot.rowGroupBys : this.state.pivot.colGroupBys;
        return Object.entries(PIVOT_GROUPBYS)
            .filter(([key]) => !used.includes(key))
            .map(([key, gb]) => ({ key, label: gb.label }));
    }

    selectPivotGroupBy(field) {
        const menu = this.state.pivotMenu;
        if (!menu) return;
        const p = this.state.pivot;
        const collapsedKey = menu.axis === "row" ? "rowCollapsed" : "colCollapsed";
        const groupBysKey = menu.axis === "row" ? "rowGroupBys" : "colGroupBys";
        // Only the clicked header opens: keep its siblings at the same depth closed.
        const root = this._pivotTree(this.dateBookings, p[groupBysKey], p[collapsedKey]);
        const siblings = this._pivotFlatten(root)
            .filter((n) => n.depth === menu.depth && n.key !== menu.key)
            .map((n) => n.key);
        p[groupBysKey] = [...p[groupBysKey].slice(0, menu.depth), field];
        p[collapsedKey] = [...new Set([...p[collapsedKey].filter((k) => k !== menu.key), ...siblings])];
        this.state.pivotMenu = null;
    }

    pivotFlip() {
        const p = this.state.pivot;
        [p.rowGroupBys, p.colGroupBys] = [p.colGroupBys, p.rowGroupBys];
        [p.rowCollapsed, p.colCollapsed] = [p.colCollapsed, p.rowCollapsed];
        this.state.pivotMenu = null;
    }

    pivotExpandAll() {
        this.state.pivot.rowCollapsed = [];
        this.state.pivot.colCollapsed = [];
        this.state.pivotMenu = null;
    }

    pivotDownload() {
        const table = this.pivotTable;
        const esc = (v) => `"${String(v ?? "").replace(/"/g, '""')}"`;
        const colTitle = (col) => (col.isTotal ? _t("Total") : col.path.map((k, i) => PIVOT_GROUPBYS[this.state.pivot.colGroupBys[i]].title(k)).join(" / ") || _t("Total"));
        const header = [""];
        for (const col of table.columns) {
            for (const m of table.measures) header.push(`${colTitle(col)} - ${m.label}`);
        }
        const lines = [header.map(esc).join(",")];
        for (const row of table.rows) {
            lines.push([" ".repeat(row.node.depth * 4) + row.node.title, ...row.values.map((v) => v.value)].map(esc).join(","));
        }
        const blob = new Blob(["\ufeff" + lines.join("\n")], { type: "text/csv;charset=utf-8" });
        const url = URL.createObjectURL(blob);
        const a = document.createElement("a");
        a.href = url;
        a.download = `bookings_pivot_${luxon.DateTime.now().toFormat("yyyy-MM-dd")}.csv`;
        document.body.appendChild(a);
        a.click();
        a.remove();
        URL.revokeObjectURL(url);
    }

    // ---- Graph view (Chart.js, same controls as Odoo's graph view) ----
    get graphMeasureLabel() {
        return BOOKING_MEASURES.find((m) => m.key === this.state.graph.measure)?.label || "";
    }

    selectGraphMeasure(key) {
        this.state.graph.measure = key;
        this.state.showMeasuresDropdown = false;
    }

    get graphRecords() {
        if (this.state.graph.allDates) {
            return this.allBookings.filter((b) => this._matchesActiveFilters(b) && this._matchesQuery(b));
        }
        return this.dateBookings;
    }

    get graphConfig() {
        const g = this.state.graph;
        const records = this.graphRecords;
        if (!records.length) return null;
        if (this.state.groupBy.length) {
            return this._graphConfigGrouped(records);
        }
        const groups = BOOKING_STATUS_GROUPS.filter((sg) => records.some((b) => statusGroupOf(b).key === sg.key));
        const color = (i) => getColor(i, "light", groups.length);
        const common = {
            maintainAspectRatio: false,
            animation: false,
            plugins: { legend: { position: g.mode === "pie" ? "right" : "bottom" } },
        };
        if (g.mode === "pie") {
            return {
                type: "pie",
                data: {
                    labels: groups.map((sg) => sg.label),
                    datasets: [{
                        label: this.graphMeasureLabel,
                        data: groups.map((sg) => measureValue(records.filter((b) => statusGroupOf(b).key === sg.key), g.measure)),
                        backgroundColor: groups.map((_, i) => color(i)),
                        borderColor: "#ffffff",
                    }],
                },
                options: common,
            };
        }
        let days = [...new Set(records.map((b) => b.startDateStr || ""))].sort();
        if (g.order) {
            const total = (d) => measureValue(records.filter((b) => (b.startDateStr || "") === d), g.measure);
            days.sort((a, b) => (g.order === "ASC" ? total(a) - total(b) : total(b) - total(a)));
        }
        const datasets = groups.map((sg, i) => ({
            label: sg.label,
            data: days.map((d) => measureValue(records.filter((b) => (b.startDateStr || "") === d && statusGroupOf(b).key === sg.key), g.measure)),
            backgroundColor: g.mode === "line" ? `${color(i)}33` : color(i),
            borderColor: color(i),
            fill: g.mode === "line" && g.stacked,
            tension: 0,
            pointRadius: g.mode === "line" ? 3 : 0,
        }));
        return {
            type: g.mode,
            data: {
                labels: days.map((d) => (d ? luxon.DateTime.fromISO(d).toFormat("dd LLL yyyy") : _t("None"))),
                datasets,
            },
            options: {
                ...common,
                scales: {
                    x: { stacked: g.stacked, grid: { display: false } },
                    y: { stacked: g.stacked, beginAtZero: true, title: { display: true, text: this.graphMeasureLabel } },
                },
            },
        };
    }

    /** Graph with the search Group By: first group-by on the x axis, second as series (like Odoo). */
    _graphConfigGrouped(records) {
        const g = this.state.graph;
        const [xKey, seriesKey] = this.state.groupBy;
        const xGb = PIVOT_GROUPBYS[xKey];
        const keysOf = (gb, recs) => [...new Set(recs.map((b) => gb.key(b)))].sort(gb.compare);
        let xKeys = keysOf(xGb, records);
        const value = (recs) => measureValue(recs, g.measure);
        if (g.order) {
            const total = (k) => value(records.filter((b) => xGb.key(b) === k));
            xKeys.sort((a, b) => (g.order === "ASC" ? total(a) - total(b) : total(b) - total(a)));
        }
        const labels = xKeys.map((k) => xGb.title(k));
        const common = {
            maintainAspectRatio: false,
            animation: false,
            plugins: { legend: { position: g.mode === "pie" ? "right" : "bottom" } },
        };
        if (g.mode === "pie") {
            return {
                type: "pie",
                data: {
                    labels,
                    datasets: [{
                        label: this.graphMeasureLabel,
                        data: xKeys.map((k) => value(records.filter((b) => xGb.key(b) === k))),
                        backgroundColor: xKeys.map((_, i) => getColor(i, "light", xKeys.length)),
                        borderColor: "#ffffff",
                    }],
                },
                options: common,
            };
        }
        const sGb = seriesKey ? PIVOT_GROUPBYS[seriesKey] : null;
        const series = sGb ? keysOf(sGb, records).map((k) => ({ label: sGb.title(k), match: (b) => sGb.key(b) === k })) : [{ label: this.graphMeasureLabel, match: () => true }];
        const datasets = series.map((sr, i) => {
            const color = getColor(i, "light", series.length);
            return {
                label: sr.label,
                data: xKeys.map((k) => value(records.filter((b) => xGb.key(b) === k && sr.match(b)))),
                backgroundColor: g.mode === "line" ? `${color}33` : color,
                borderColor: color,
                fill: g.mode === "line" && g.stacked,
                tension: 0,
                pointRadius: g.mode === "line" ? 3 : 0,
            };
        });
        return {
            type: g.mode,
            data: { labels, datasets },
            options: {
                ...common,
                scales: {
                    x: { stacked: g.stacked, grid: { display: false } },
                    y: { stacked: g.stacked, beginAtZero: true, title: { display: true, text: this.graphMeasureLabel } },
                },
            },
        };
    }

    get graphKey() {
        // Remount the chart whenever its data or options change.
        return JSON.stringify(this.graphConfig);
    }

    // ==========================================
    // Double Booking & Merged/Linked Table Logic
    // ==========================================
    getRelatedTableIds(tableId) {
        const id = parseInt(tableId);
        if (!id) return [];
        const tableModel = this.pos.models["restaurant.table"];
        if (!tableModel) return [id];
        const tables = typeof tableModel.getAll === "function" ? tableModel.getAll() : (Array.isArray(tableModel) ? tableModel : []);
        const targetTable = (typeof tableModel.get === "function" ? tableModel.get(id) : null) || tables.find(t => t && t.id === id);
        if (!targetTable) return [id];

        const related = new Set([id]);

        // 1. Follow parent_id up to root
        let curr = targetTable;
        const visited = new Set([id]);
        while (curr && curr.parent_id) {
            const parentId = typeof curr.parent_id === "object" ? curr.parent_id.id : curr.parent_id;
            if (!parentId || visited.has(parentId)) break;
            visited.add(parentId);
            related.add(parentId);
            curr = (typeof tableModel.get === "function" ? tableModel.get(parentId) : null) || tables.find(t => t && t.id === parentId);
        }
        const rootId = curr ? curr.id : id;

        // 2. Add all children / merged tables
        for (const t of tables) {
            if (!t) continue;
            const pId = typeof t.parent_id === "object" ? t.parent_id.id : t.parent_id;
            if (pId === rootId || related.has(pId)) {
                related.add(t.id);
            }
        }

        return Array.from(related);
    }

    get tableConflictWarning() {
        const label = this.conflictTableLabel;
        return label ? _t("Not available at the selected time: %s", label) : null;
    }

    get conflictTableLabel() {
        const tableId = parseInt(this.state.newBooking.table_id);
        if (!tableId || !this._modalRequestedRange) return null;
        if (!this._modalTableConflicts(tableId).length) return null;
        const tableObj = this.activeTables.find((t) => t.id === tableId);
        return tableObj ? this.tableLabel(tableObj) : `Table #${tableId}`;
    }

    /** Non-blocking warning label when the selected slot is on a closing day or outside opening hours. */
    get closedTableLabel() {
        const { date_str, start_time, table_id } = this.state.newBooking;
        const range = this._modalRequestedRange;
        if (!date_str || !start_time || !range) return null;
        const availability = this._availabilityForDate(date_str);
        if (!availability) return null;
        const tableId = parseInt(table_id) || 0;
        const spans = availability[String(tableId)];
        if (!spans) return null;
        const merged = [];
        for (const [a, b] of [...spans].sort((x, y) => x[0] - y[0])) {
            const last = merged[merged.length - 1];
            if (last && a <= last[1] + 1e-6) {
                last[1] = Math.max(last[1], b);
            } else {
                merged.push([a, b]);
            }
        }
        const dayStart = luxon.DateTime.fromISO(`${date_str}T00:00:00`);
        if (!dayStart.isValid) return null;
        const dayStartMs = dayStart.toMillis();
        const dayMs = Math.max(1, dayStart.plus({ days: 1 }).toMillis() - dayStartMs);
        const from = ((range[0] - dayStartMs) / dayMs) * 24;
        const to = ((range[1] - dayStartMs) / dayMs) * 24;
        const checkFrom = Math.max(from, 0);
        const checkTo = Math.min(to, 24);
        const inside = merged.length > 0 && merged.some(([a, b]) => a <= checkFrom + 1e-6 && checkTo <= b + 1e-6);
        if (inside) return null;
        if (!tableId) return _t("Unassigned");
        const tableObj = this.activeTables.find((t) => t.id === tableId);
        return tableObj ? this.tableLabel(tableObj) : `Table #${tableId}`;
    }

    /** [start, end] (ms) of the time chosen in the booking dialog, or null. */
    get _modalRequestedRange() {
        const { date_str, start_time, duration_hours } = this.state.newBooking;
        if (!date_str || !start_time) return null;
        const start = luxon.DateTime.fromISO(`${date_str}T${start_time}`);
        if (!start.isValid) return null;
        const startMs = start.toMillis();
        return [startMs, startMs + (parseFloat(duration_hours) || 2) * 3600000];
    }

    /**
     * Bookings that block a table (or a table merged/linked to it) at the time chosen
     * in the dialog, ignoring the booking being edited. Same rule as the server check.
     */
    _modalTableConflicts(tableId) {
        const range = this._modalRequestedRange;
        if (!range || !tableId) return [];
        const related = this.getRelatedTableIds(tableId);
        const editingId = this.state.editingBookingId;
        const conflicts = this.allBookings.filter(
            (b) =>
                b.id !== editingId &&
                this._occupyingStates.includes(b.state) &&
                b.startTimestamp &&
                b.startTimestamp < range[1] &&
                this._bookingEndMillis(b) > range[0] &&
                this._bookingTableIds(b).some((id) => related.includes(id))
        );
        // Walk-in guests (open POS orders) block new Booked bookings, not Checked-In ones.
        if (WALKIN_CHECK_STATES.includes(this.state.newBooking.state || "confirmed")) {
            for (const occ of this._tableOccupancyIn(related, range[0], range[1])) {
                conflicts.push({ ...occ, id: `occ-${occ.key}`, isOccupancy: true });
            }
        }
        return conflicts;
    }

    // ---- Table field of the booking dialog (Odoo-style tag + autocomplete) ----
    get tablePickerOptions() {
        const query = (this.state.tablePicker.query || "").trim().toLowerCase();
        const selectedId = parseInt(this.state.newBooking.table_id);
        const fmt = (ms) => luxon.DateTime.fromMillis(ms).toFormat("HH:mm");
        const options = this.availableModalTables
            .filter((tbl) => tbl.id !== selectedId)
            .filter((tbl) => !query || this.tableLabel(tbl).toLowerCase().includes(query) || String(tbl.table_number || tbl.name || "").toLowerCase().includes(query))
            .map((tbl) => ({
                table: tbl,
                busy: this._modalTableConflicts(tbl.id)
                    .map((b) => b.isOccupancy
                        ? _t("Occupied (walk-in) until ~%s", fmt(b.endTimestamp))
                        : `${fmt(b.startTimestamp)} - ${fmt(this._bookingEndMillis(b))} \u00b7 ${parseInt(b.party_size) || 0}p`)
                    .join(", "),
            }));
        const limit = this.state.tablePicker.showAll ? options.length : 8;
        return { options: options.slice(0, limit), more: options.length > limit };
    }

    openTablePicker() {
        this.state.tablePicker.open = true;
    }

    onTablePickerInput(ev) {
        this.state.tablePicker.query = ev.target.value;
        this.state.tablePicker.open = true;
        this.state.tablePicker.showAll = false;
    }

    onTablePickerKeydown(ev) {
        if (ev.key === "Escape") {
            ev.stopPropagation();
            this.closeTablePicker();
        } else if (ev.key === "Enter") {
            const first = this.tablePickerOptions.options[0];
            if (first) this.selectModalTable(first.table);
        } else if (ev.key === "Backspace" && !ev.target.value && this.state.newBooking.table_id) {
            this.unassignModalTable();
        }
    }

    selectModalTable(tbl) {
        // A booking has one table on the server: picking another one replaces it.
        this.state.newBooking.table_id = String(tbl.id);
        this.closeTablePicker();
    }

    closeTablePicker() {
        Object.assign(this.state.tablePicker, { open: false, query: "", showAll: false });
    }

    // Gantt Duration Resizing

    onSlotClick(table, hour) {
        const hourStr = hour < 10 ? `0${hour}:00` : `${hour}:00`;
        this.openCreateModal(this.ganttDayDate.toFormat("yyyy-MM-dd"), table ? table.id : "", {
            autoAssignTable: false,
        });
        this.state.newBooking.start_time = hourStr;
    }

    getTypeDurationHours(typeId) {
        const type = this.allAppointmentTypes.find(t => t.id === parseInt(typeId));
        const duration = parseFloat(type?.appointment_duration);
        return duration > 0 ? duration : 2.0;
    }

    onCalendarDayClick(day) {
        this.openCreateModal(day.dateStr);
    }

    openCreateModal(prefillDateStr = null, prefillTableId = null, { autoAssignTable = true } = {}) {
        const dateStr = prefillDateStr || this.state.currentDate.toFormat("yyyy-MM-dd");
        const defaultHour = "16:00";
        this.state.editingBookingId = null;
        this._bookingClientReqId = `${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
        let initialTypeId = this.defaultAppointmentTypeId || "";
        if (prefillTableId) {
            const ownerTypeId = this.getTableOwnerAppointmentTypeId(prefillTableId);
            if (ownerTypeId) {
                initialTypeId = ownerTypeId;
            }
        }
        let initialTableId = prefillTableId || "";
        if (!initialTableId && autoAssignTable) {
            const parsedTypeId = parseInt(initialTypeId) || null;
            const compatible = this.activeTables.find(tbl => {
                const ownerTypeId = this.getTableOwnerAppointmentTypeId(tbl);
                return !ownerTypeId || !parsedTypeId || ownerTypeId === parsedTypeId;
            });
            initialTableId = compatible ? compatible.id : (this.activeTables[0]?.id || "");
        }
        this.state.newBooking = {
            appointment_type_id: initialTypeId,
            customer_name: "",
            customer_partner: "",
            customer_phone: "",
            customer_email: "",
            celebrant_name: "",
            occasion_title: "",
            occasion_date: "",
            party_size: 2,
            table_id: initialTableId,
            date_str: dateStr,
            start_time: defaultHour,
            duration_hours: String(this.getTypeDurationHours(initialTypeId)),
            notes: "",
            state: "confirmed",
        };
        this.state.showBookingModal = true;
    }

    openEditModal(booking) {
        this.state.editingBookingId = booking.id;
        const tableId = (booking.table_ids && booking.table_ids.length)
            ? (typeof booking.table_ids[0] === "object" ? booking.table_ids[0].id : booking.table_ids[0])
            : "";
        let guestName = booking.customer_name || "";
        if (!guestName && booking.customerDisplayName && !booking.customerDisplayName.startsWith("Table Booking") && booking.customerDisplayName !== "Walk-in Guest") {
            guestName = booking.customerDisplayName;
        } else if (!guestName && booking.partner_id && booking.partner_id.name && !booking.partner_id.name.startsWith("Table Booking") && booking.partner_id.name !== "Resto Cafe") {
            guestName = booking.partner_id.name;
        }

        this.state.newBooking = {
            appointment_type_id: booking.appointmentTypeId || this.defaultAppointmentTypeId || "",
            customer_name: guestName,
            customer_partner: (booking.partner_id && booking.partner_id.name) || "",
            partner_id: false,
            customer_phone: booking.customerDisplayPhone || "",
            customer_email: booking.customerDisplayEmail || "",
            celebrant_name: booking.celebrant_name || "",
            occasion_title: booking.occasion_title || "",
            occasion_date: this._toDateInputStr(booking.occasion_date),
            party_size: booking.party_size || 2,
            table_id: tableId,
            // Tables when the dialog opened: unchanged -> not sent, so the other tables
            // of a multi-table (merged) booking are kept.
            orig_table_id: String(tableId || ""),
            orig_table_ids: this._bookingTableIds(booking),
            date_str: booking.startDateStr || this.state.currentDate.toFormat("yyyy-MM-dd"),
            start_time: booking.startTimeStr || "16:00",
            duration_hours: (booking.duration || 2.0).toString(),
            notes: booking.guest_details || "",
            state: booking.state || "confirmed",
        };
        this.state.showBookingModal = true;
    }

    closeBookingModal() {
        this.closeTablePicker();
        this.state.showBookingModal = false;
        this.state.editingBookingId = null;
    }

    openClosingDayModal() {
        const day = this.state.currentDate.toFormat("yyyy-MM-dd");
        this.state.closing = {
            closingType: "appointments",
            typeMenuOpen: false,
            typeId: String(this.defaultAppointmentTypeId || this.availableAppointmentTypes[0]?.id || ""),
            name: "",
            tableIds: [],
            userId: "",
            start: `${day}T00:00`,
            end: `${day}T23:59`,
            warnings: [],
            saving: false,
        };
        this.state.showClosingDayModal = true;
    }
    closeClosingDayModal() {
        this.state.showClosingDayModal = false;
        this.state.closing = null;
    }
    get closingRangeError() {
        const c = this.state.closing;
        if (!c || !c.start || !c.end) return _t("Please enter the start and end date/time.");
        return c.end > c.start ? "" : _t("The end must be after the start.");
    }

    get closingTableOptions() {
        const picked = this.state.closing?.tableIds || [];
        return this.activeTables.filter((t) => !picked.includes(t.id));
    }

    get closingTables() {
        const picked = this.state.closing?.tableIds || [];
        return this.activeTables.filter((t) => picked.includes(t.id));
    }

    get closingUsers() {
        const users = this.pos.models?.["res.users"]?.getAll?.() || [];
        if (users.length) return users;
        return this.pos.user ? [this.pos.user] : [];
    }

    onClosingTableAdd(ev) {
        const id = parseInt(ev.target.value);
        ev.target.value = "";
        if (id && !this.state.closing.tableIds.includes(id)) {
            this.state.closing.tableIds = [...this.state.closing.tableIds, id];
            this.state.closing.warnings = [];
        }
    }

    removeClosingTable(id) {
        this.state.closing.tableIds = this.state.closing.tableIds.filter((t) => t !== id);
        this.state.closing.warnings = [];
    }

    /** Closing period start / end ("yyyy-MM-ddTHH:mm") as luxon DateTimes for the range picker. */
    _closingDateTime(key) {
        const value = this.state.closing?.[key];
        if (!value) return false;
        const dt = luxon.DateTime.fromFormat(value, "yyyy-MM-dd'T'HH:mm");
        return dt.isValid ? dt : false;
    }

    get closingStartDateTime() {
        return this._closingDateTime("start");
    }

    get closingEndDateTime() {
        return this._closingDateTime("end");
    }

    /** Period chosen in the date range picker of the Add Closing Day dialog. */
    onClosingRangeApply(start, end) {
        if (start) {
            this.setClosingValue("start", start.toFormat("yyyy-MM-dd'T'HH:mm"));
        }
        if (end) {
            this.setClosingValue("end", end.toFormat("yyyy-MM-dd'T'HH:mm"));
        }
    }

    setClosingValue(key, value) {
        this.state.closing[key] = value;
        this.state.closing.warnings = []; // the warnings were for the previous values
    }

    get closingTypeOptions() {
        return [
            { value: "appointments", label: _t("Appointments") },
            { value: "resources", label: _t("Resources") },
            { value: "users", label: _t("Users") },
        ];
    }

    get closingTypeLabel() {
        const cur = this.state.closing?.closingType || "appointments";
        const found = this.closingTypeOptions.find((o) => o.value === cur);
        return found ? found.label : _t("Appointments");
    }

    toggleClosingTypeMenu() {
        if (!this.state.closing) return;
        this.state.closing.typeMenuOpen = !this.state.closing.typeMenuOpen;
    }

    closeClosingTypeMenu() {
        if (this.state.closing?.typeMenuOpen) {
            this.state.closing.typeMenuOpen = false;
        }
    }

    selectClosingType(value) {
        if (!this.state.closing) return;
        this.setClosingValue("closingType", value);
        this.state.closing.typeMenuOpen = false;
    }

    async _callBookingServer(method, args) {
        const orm = this.pos.data?.orm || this.env?.services?.orm;
        return orm ? await orm.call("pos.config", method, args) : await this.pos.data.call("pos.config", method, args);
    }

    /** Save the closing period. With warnings (overlaps, bookings inside), the first click only shows them. */
    async confirmClosingDay() {
        const c = this.state.closing;
        if (!c || c.saving) return;
        if (!(c.name || "").trim()) {
            this.pos.dialog.add(AlertDialog, { title: _t("Closing Day"), body: _t("Please enter the reason.") });
            return;
        }
        if (c.closingType === "resources" && !c.tableIds.length) {
            this.pos.dialog.add(AlertDialog, { title: _t("Closing Day"), body: _t("Please select at least one resource.") });
            return;
        }
        if (c.closingType === "users" && !parseInt(c.userId)) {
            this.pos.dialog.add(AlertDialog, { title: _t("Closing Day"), body: _t("Please select a user to close.") });
            return;
        }
        if (this.closingRangeError) {
            this.pos.dialog.add(AlertDialog, { title: _t("Closing Day"), body: this.closingRangeError });
            return;
        }
        const confirm = c.warnings.length > 0;
        c.saving = true;
        try {
            const res = await this._callBookingServer("pos_create_closing_day", [this.pos.config.id, {
                closing_type: c.closingType || "appointments",
                appointment_type_id: parseInt(c.typeId) || false,
                name: c.name.trim(),
                table_ids: c.closingType === "resources" ? c.tableIds : [],
                user_id: c.closingType === "users" ? (parseInt(c.userId) || false) : false,
                start: `${c.start.replace("T", " ")}:00`,
                end: `${c.end.replace("T", " ")}:00`,
                client_tz: luxon.DateTime.local().zoneName,
                confirm,
            }]);
            if (!res?.saved) {
                c.warnings = res?.warnings || [];
                return;
            }
            // Show the new closed period on the gantt.
            this._availabilityRequests.clear();
            this.state.availabilityByDate = {};
            this.closeClosingDayModal();
        } catch (error) {
            this.pos.dialog.add(AlertDialog, {
                title: _t("Closing Day not saved"),
                body: error?.data?.message || error?.message || String(error),
            });
        } finally {
            if (this.state.closing) this.state.closing.saving = false;
        }
    }
    unassignModalTable() {
        this.state.newBooking.table_id = "";
    }

    async setModalBookingState(targetState) {
        const previousState = this.state.newBooking.state;
        this.state.newBooking.state = targetState;
        if (this.state.editingBookingId) {
            const res = await this.pos.updateBookingFromPos(this.state.editingBookingId, { state: targetState });
            if (!res) {
                // The server refused the change: don't show a status that wasn't saved.
                this.state.newBooking.state = previousState;
            }
        }
    }

    async saveBooking() {
        // A second click while saving would create a duplicate booking.
        if (this.state.savingBooking) return;
        this.state.savingBooking = true;
        try {
            await this._saveBooking();
        } finally {
            this.state.savingBooking = false;
        }
    }

    async _saveBooking() {
        if (this.tableConflictWarning) {
            this.pos.dialog.add(AlertDialog, {
                title: _t("Double Booking Error"),
                body: this.tableConflictWarning,
            });
            return;
        }

        const b = this.state.newBooking;
        const rawParty = parseInt(b.party_size);
        if (!rawParty || rawParty <= 0) {
            this.pos.dialog.add(AlertDialog, {
                title: _t("Invalid Party Size"),
                body: _t("Party size must be greater than zero."),
            });
            return;
        }
        const duration = parseFloat(b.duration_hours);
        if (!duration || isNaN(duration) || duration <= 0) {
            this.pos.dialog.add(AlertDialog, {
                title: _t("Invalid Duration"),
                body: _t("End time must be later than start time (duration must be greater than zero)."),
            });
            return;
        }
        const startCheck = luxon.DateTime.fromFormat(`${b.date_str || ""} ${b.start_time || ""}`, "yyyy-MM-dd HH:mm");
        if (!startCheck.isValid) {
            this.pos.dialog.add(AlertDialog, {
                title: _t("Invalid Date / Time"),
                body: _t("Please enter a valid booking date and start time."),
            });
            return;
        }
        const vals = {
            appointment_type_id: parseInt(b.appointment_type_id) || parseInt(this.defaultAppointmentTypeId) || false,
            customer_name: b.customer_name || (this.state.editingBookingId ? "" : _t("Walk-in Guest")),
            customer_phone: b.customer_phone || "",
            customer_email: b.customer_email || "",
            celebrant_name: (b.celebrant_name || "").trim(),
            occasion_title: (b.occasion_title || "").trim(),
            occasion_date: b.occasion_date || false,
            party_size: rawParty,
            table_id: parseInt(b.table_id) || false,
            notes: b.notes || "",
            start_datetime: `${b.date_str} ${b.start_time}:00`,
            duration: duration,
            state: b.state || "confirmed",
        };
        if (b.partner_id) {
            vals.partner_id = b.partner_id;
        }

        if (this.state.editingBookingId) {
            // Booked / Check In / No Show already saved the state when clicked (as Odoo's
            // statusbar does); re-sending it would re-run check-out etc. on Save.
            delete vals.state;
            if (String(b.table_id || "") === (b.orig_table_id || "")) {
                // Table not changed: keep all the booking's tables on the server.
                delete vals.table_id;
            }
            const res = await this.pos.updateBookingFromPos(this.state.editingBookingId, vals);
            if (res) {
                this.closeBookingModal();
            }
        } else {
            if (this._bookingClientReqId) {
                vals.client_request_id = this._bookingClientReqId;
            }
            const res = await this.pos.createBookingFromPos(vals);
            if (res) {
                this._bookingClientReqId = null;
                this.closeBookingModal();
            }
        }
    }

    get currentModalBooking() {
        if (!this.state.editingBookingId) return null;
        return (this.pos.models["appointment.booking"]?.get
            ? this.pos.models["appointment.booking"].get(this.state.editingBookingId)
            : this.allBookings.find(b => b.id === this.state.editingBookingId)) || null;
    }

    async checkInBooking(booking) {
        if (!booking) return;
        await this.pos.updateBookingFromPos(booking.id, { state: "checked_in" });
    }

    async openBookingOrder(booking) {
        if (!booking) return;

        // 1. Identify table
        const tableRecord = (booking.tableRecords && booking.tableRecords.length > 0)
            ? booking.tableRecords[0]
            : this.activeTables.find(t => {
                const tableIds = Array.isArray(booking.table_ids)
                    ? booking.table_ids.map(x => (typeof x === "object" && x ? x.id : x))
                    : [booking.table_ids];
                return tableIds.includes(t.id);
            });

        if (!tableRecord) {
            this.pos.dialog.add(AlertDialog, {
                title: _t("No Table Assigned"),
                body: _t("Please assign a restaurant table to this booking first."),
            });
            this.openEditModal(booking);
            return;
        }

        // 2. Close modal if open
        if (this.state.showBookingModal) {
            this.closeBookingModal();
        }

        // 3. Load booking directly onto the table with dishes and prepayment
        await this.pos.loadBookingIntoTable(booking, tableRecord);
    }

    async openTableOrderFromModal() {
        if (this.currentModalBooking) {
            await this.openBookingOrder(this.currentModalBooking);
            return;
        }
        const tableId = parseInt(this.state.newBooking.table_id);
        if (!tableId) return;
        const table = this.activeTables.find(t => t.id === tableId);
        if (!table) return;

        this.closeBookingModal();
        await this.pos.setTableFromUi(table);
    }

    // Drag and Drop (Kanban)
    onDragStart(ev, booking) {
        this.state.draggedBookingId = booking.id;
        ev.dataTransfer.setData("text/plain", booking.id.toString());
        ev.dataTransfer.effectAllowed = "move";
    }

    onDragOver(ev) {
        ev.preventDefault();
        ev.dataTransfer.dropEffect = "move";
    }

    async onDrop(ev, targetState) {
        ev.preventDefault();
        const bookingId = this.state.draggedBookingId || parseInt(ev.dataTransfer.getData("text/plain"));
        this.state.draggedBookingId = null;

        if (!bookingId) return;
        const booking = this.pos.models["appointment.booking"]?.get
            ? this.pos.models["appointment.booking"].get(bookingId)
            : this.allBookings.find(b => b && b.id === bookingId);
        if (!booking || booking.state === targetState) return;

        await this.pos.updateBookingFromPos(booking.id, { state: targetState });
    }
}

registry.category("pos_pages").add("BookingScreen", {
    name: "BookingScreen",
    component: BookingScreen,
    route: `/pos/ui/${odoo.pos_config_id}/booking`,
    params: {},
});
