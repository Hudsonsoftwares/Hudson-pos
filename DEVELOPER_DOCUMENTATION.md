# Hudson POS Suite: Developer Architecture & Technical Reference

**Version:** Odoo 20.0 Community / Custom Suite  
**Author:** Hudson Software Solutions  
**Document Scope:** Full Technical Developer Documentation for Custom Modules (`hudson_pos_booking`, `hudson_pos_waitlist`, `hudson_pos_demo_data`, `hudson_kitchen_display`, `hudson_pos_actions`, `hudson_pos_theme`), with an in-depth focus on the Non-Destructive Demo Data Engine.

---

## Table of Contents
1. [System Overview & Suite Architecture](#1-system-overview--suite-architecture)
2. [Module Deep Dives](#2-module-deep-dives)
   - [2.1 hudson_pos_booking (POS Table Booking Bridge)](#21-hudson_pos_booking-pos-table-booking-bridge)
   - [2.2 hudson_pos_waitlist (QR Self-Join Virtual Queue)](#22-hudson_pos_waitlist-qr-self-join-virtual-queue)
   - [2.3 hudson_kitchen_display (Custom KDS)](#23-hudson_kitchen_display-custom-kds)
   - [2.4 hudson_pos_actions & hudson_pos_theme (UI Polish & Debranding)](#24-hudson_pos_actions--hudson_pos_theme-ui-polish--debranding)
3. [The Demo Data Creation Architecture (`hudson_pos_demo_data`)](#3-the-demo-data-creation-architecture-hudson_pos_demo_data)
   - [3.1 The Engineering Problem: Why Standard Demo Data Fails](#31-the-engineering-problem-why-standard-demo-data-fails)
   - [3.2 Non-Destructive Data Guard (`demo_guard.py`)](#32-non-destructive-data-guard-demo_guardpy)
   - [3.3 Probe-Based Progressive Autoloader (`demo_autoloader.py`)](#33-probe-based-progressive-autoloader-demo_autoloaderpy)
   - [3.4 Asynchronous Worker Queue & Timeout Prevention](#34-asynchronous-worker-queue--timeout-prevention)
   - [3.5 Clean Teardown & Mail Notification Purging](#35-clean-teardown--mail-notification-purging)
   - [3.6 Developer Tutorial: Authoring a New Demo Suite](#36-developer-tutorial-authoring-a-new-demo-suite)
4. [POS Frontend & OWL 2 Component Architecture](#4-pos-frontend--owl-2-component-architecture)
   - [4.1 Gantt & Timeline Booking Screen (`BookingScreen`)](#41-gantt--timeline-booking-screen-bookingscreen)
   - [4.2 Real-time Floor Plan Badges & Table Status Rings](#42-real-time-floor-plan-badges--table-status-rings)
   - [4.3 Interactive Waitlist Panel & Smart Table Picker](#43-interactive-waitlist-panel--smart-table-picker)
   - [4.4 WebSocket / Bus Notification Architecture](#44-websocket--bus-notification-architecture)
5. [Concurrency, Row Locking & High-Volume Data Integrity](#5-concurrency-row-locking--high-volume-data-integrity)
   - [5.1 Safe Queue Numbering (`SELECT ... FOR UPDATE`)](#51-safe-queue-numbering-select--for-update)
   - [5.2 Multi-Terminal Seating Collision Prevention](#52-multi-terminal-seating-collision-prevention)
   - [5.3 Customer Partner Deduplication Locks](#53-customer-partner-deduplication-locks)
6. [Dynamic Wait Time Calculation Engine](#6-dynamic-wait-time-calculation-engine)
7. [Database Migrations, Hooks & Windows Environment Caveats](#7-database-migrations-hooks--windows-environment-caveats)
8. [Automated Testing & Verification](#8-automated-testing--verification)

---

## 1. System Overview & Suite Architecture

The Hudson POS Suite is an enterprise-grade restaurant and hospitality solution extending Odoo 20. It bridges online bookings, walk-in virtual waitlists, kitchen preparation workflows, and live floor plan operations into a seamless ecosystem.

```mermaid
graph TD
    subgraph Frontend Guest Access
        WebBooking["Online Table Booking<br/>/appointment/*"]
        QRWaitlist["Mobile QR Self-Join<br/>/waitlist/join/:token"]
        GuestStatus["Live Queue Tracking<br/>/waitlist/s/:access_token"]
    end

    subgraph Core Bridge Modules
        BookingBridge["hudson_pos_booking<br/>Table Booking Bridge"]
        WaitlistModule["hudson_pos_waitlist<br/>Virtual Queue Engine"]
        KDS["hudson_kitchen_display<br/>Kitchen Display System"]
    end

    subgraph POS Terminal and OWL UI
        POSFloorPlan["POS Floor Plan<br/>Live Badges and Decor"]
        POSBookingScreen["POS Booking Screen<br/>Gantt and Timeline"]
        POSWaitlistModal["POS Waitlist Panel<br/>and Table Picker"]
    end

    subgraph Data and Polish Layer
        DemoData["hudson_pos_demo_data<br/>Progressive Demo Engine"]
        ActionsDebrand["hudson_pos_actions<br/>5-Col Actions and Debranding"]
        ThemeDecor["hudson_pos_theme<br/>Touch Polish and Floor Decor"]
    end

    WebBooking --> BookingBridge
    QRWaitlist --> WaitlistModule
    GuestStatus --> WaitlistModule

    BookingBridge <--> POSBookingScreen
    BookingBridge <--> POSFloorPlan
    WaitlistModule <--> POSWaitlistModal
    WaitlistModule <--> POSFloorPlan

    POSFloorPlan --> KDS
    ActionsDebrand --> POSFloorPlan
    ThemeDecor --> POSFloorPlan
    DemoData -.-> BookingBridge
    DemoData -.-> WaitlistModule
    DemoData -.-> KDS
```

### Module Matrix & Dependencies

| Module | Technical Name | Dependencies | Purpose |
|---|---|---|---|
| **POS Table Booking Bridge** | `hudson_pos_booking` | `pos_restaurant`, `appointment`, `pos_self_order`, `account`, `payment_demo`, `sms` | Connects stock Appointment module to POS Restaurant without modifying core Appointment code. |
| **POS Waitlist - QR Self Join** | `hudson_pos_waitlist` | `point_of_sale`, `pos_restaurant` | Enables mobile QR self-registration, queue tracking, POS host seating, and dynamic wait times. |
| **POS Demo Data Engine** | `hudson_pos_demo_data` | `base` (Only!) | Non-destructive, probe-based automated demo data creation for 35+ Odoo applications. |
| **Kitchen Display System** | `hudson_kitchen_display` | `point_of_sale`, `pos_restaurant`, `pos_self_order`, `pos_online_payment_self_order` | Community KDS replicating Enterprise Preparation Display with multi-screen routing & timers. |
| **POS Actions Menu** | `hudson_pos_actions` | `point_of_sale`, `pos_sale` | 5-column action menu, persistent customer notes, and complete Odoo debranding. |
| **POS Theme & Floor Decor** | `hudson_pos_theme` | `point_of_sale`, `pos_restaurant` | 48px touch targets, floor decor library (furniture, plants, outdoor grill), table status rings. |

---

## 2. Module Deep Dives

### 2.1 hudson_pos_booking (POS Table Booking Bridge)

#### Architecture Concept
The module acts as a non-invasive bridge. Stock Odoo `appointment` models (`appointment.type`, `appointment.resource`, `appointment.booking`) remain pristine upstream, while table mapping, celebration workflows, pre-orders, and POS synchronization are inherited via clean extension patterns.

#### Key Models & Extensions
- **`appointment.booking`** (`models/appointment_booking.py`):
  - Extends `appointment.booking` with `pos.load.mixin` to allow POS direct synchronization.
  - Adds state `'checked_out'` with clean datetime constraint adjustments:
    ```python
    def action_check_out(self):
        now = fields.Datetime.now()
        for booking in self:
            vals = {'state': 'checked_out'}
            if booking.start_datetime and booking.start_datetime >= now:
                vals['end_datetime'] = booking.start_datetime + timedelta(minutes=1)
            elif booking.end_datetime and booking.end_datetime > now:
                vals['end_datetime'] = now
            booking.write(vals)
    ```
  - Introduces direct relations: `pos_config_id`, `pos_order_ids` (`One2many` to `pos.order`), `table_ids` (`Many2many` to `restaurant.table`), and pre-order lines `preorder_line_ids`.
- **`appointment.booking.event`** (`models/appointment_booking_event.py`):
  - Manages celebration categories (Birthdays, Anniversaries, Achievements).
  - Stores celebrant details and anniversary date for automated yearly wishing crons.
- **`restaurant.table`** (`models/restaurant_table.py`):
  - Computes `has_active_booking`, `upcoming_booking_name`, and `upcoming_booking_time`.
  - Maps restaurant tables directly into `appointment.resource` records with capacity definitions.
- **`pos.order`** (`models/pos_order.py`):
  - Links orders to `booking_id`.
  - Automatically loads pre-ordered food items from `appointment.booking.preorder.line` directly into the open POS order ticket upon table check-in.

#### Key Web Controllers
- `/pos/ui/<config_id>`: Bootstraps booking presets and active reservations into the POS session context.
- `/appointment/<model("appointment.type"):appointment_type>/submit`: Custom website booking endpoint supporting phone-first guest registration, celebration questionnaire parsing, and immediate resource assignment.

---

### 2.2 hudson_pos_waitlist (QR Self-Join Virtual Queue)

#### Architecture Concept
A guest-facing virtual queue system combined with a host-facing POS control panel. The lifecycle ensures guest tracking ends gracefully once seated, while multi-terminal concurrency is enforced via database-level serialization.

```mermaid
stateDiagram-v2
    [*] --> Waiting: Guest scans QR / Host creates entry
    Waiting --> Seated: Host seats guest at table (Row-locked)
    Waiting --> Cancelled: Guest or host cancels
    Waiting --> Left: Guest leaves queue
    Waiting --> NoShow: Host marks No-Show
    Seated --> [*]: Order paid and Table released
    Cancelled --> [*]
    Left --> [*]
    NoShow --> [*]
```

#### Key Models
- **`pos.waitlist.entry`** (`models/pos_waitlist_entry.py`):
  - Core states: `waiting`, `seated`, `cancelled`, `left`, `no_show`.
  - Generates secure URLs via `access_token = fields.Char(default=lambda: secrets.token_urlsafe(16), readonly=True)`.
  - Tracks party size, seating preference (indoor, patio, booth), dietary tags, and dynamic estimated wait time.
- **`pos.waitlist.counter`**:
  - Implements daily sequential numbering (`W-001`, `W-002`) isolated per POS configuration and date.
- **`pos.waitlist.partner_lock`**:
  - Dedicated row-lock table used to serialize concurrent customer creation by phone number.

#### Key Endpoints (`controllers/main.py`)
- `GET /waitlist/join/<restaurant_token>`: Renders the mobile guest registration form.
- `POST /waitlist/join/<restaurant_token>`: Validates guest input, creates/updates `res.partner`, issues daily queue number, and sets a secure tracking cookie.
- `GET /waitlist/s/<access_token>`: Mobile live tracking screen displaying formatted wait times, sound/vibration alert toggles, and status updates.
- `GET /waitlist/s/<access_token>/json`: Polling endpoint returning live JSON status (returns HTTP 410 Gone once the visit is closed).
- `POST /waitlist/join/<restaurant_token>/find`: "Find My Place" endpoint to recover existing waitlist sessions on new browsers with IP-based rate limiting.

---

### 2.3 hudson_kitchen_display (Custom KDS)

#### Purpose & Capabilities
Replaces Odoo Enterprise Preparation Display for Community installations:
- Configurable screens mapped to specific POS shops and product categories (e.g., Hot Kitchen, Cold Prep, Bar Station).
- Custom stage progression (`To Cook` &rarr; `Ready` &rarr; `Completed`) with configurable "Late" warning thresholds (e.g., alert after 15 minutes).
- Sound alerts via HTML5 Web Audio API on new incoming orders.
- Push updates over Odoo `bus.bus` with automatic client polling fallback.
- Real-time preparation duration auditing (`pos.preparation.time.report`).

---

### 2.4 hudson_pos_actions & hudson_pos_theme (UI Polish & Debranding)

#### Features
- **5-Column Action Modal (`hudson_pos_actions`)**: Re-engineers POS action buttons into a clean, modern grid.
- **Customer Note Backend Persistence**: Ensures order and line notes persist seamlessly across POS reloads and invoice printouts.
- **Complete Debranding**:
  - Strips all "Odoo" references, logos, and links from customer displays, receipts, loading screens, and modal dialogues.
- **Touch Targets & Decor (`hudson_pos_theme`)**:
  - Standardizes 48px touch targets for rapid touch-screen use.
  - Adds interactive floor plan furniture library ("Add Decor"): reception desks, waiting lounge sofas, bar counters, water fountains, and outdoor live BBQ grills.
  - Visual table rings depicting real-time status: Free (green), Occupied (blue), Unsent items to kitchen (orange), Reserved (purple).

---

## 3. The Demo Data Creation Architecture (`hudson_pos_demo_data`)

The demo data engine (`hudson_pos_demo_data`) is one of the most sophisticated subsystems in the repository. It creates rich, realistic demo data across 35+ functional business domains without using fragile standard XML demo loaders.

```mermaid
flowchart TD
    Install["Module Installed / Registry Updated"] --> PostInitHook["_post_init_hook / _register_hook"]
    PostInitHook --> CheckProbes["Probe Evaluation Engine<br/>demo_autoloader.py"]
    CheckProbes --> CalcDelta{"New Probes Available?"}
    CalcDelta -- No --> Idle["No Action Required"]
    CalcDelta -- Yes --> QueueSuites["Enqueue Eligible Suites in ir.config_parameter"]
    QueueSuites --> TriggerCron["Trigger Asynchronous Cron<br/>ir_cron_load_demo_queue"]
    TriggerCron --> WorkerLoop["Cron Worker Execution Loop"]
    WorkerLoop --> GuardWrap["Wrap in protect_existing"]
    GuardWrap --> ExecSuite["Execute Suite Function"]
    ExecSuite --> CommitTx["Commit Per Suite Transaction"]
    CommitTx --> PurgeMails["_purge_queued_mails"]
    PurgeMails --> NextSuite{"More Suites in Queue?"}
    NextSuite -- Yes --> WorkerLoop
    NextSuite -- No --> SaveState["Update autoload_state Probes"]
```

---

### 3.1 The Engineering Problem: Why Standard Demo Data Fails

In standard Odoo development, demo data suffers from severe systemic limitations:
1. **Destructive Overwrites:** Standard `<record>` XML with `noupdate="0"` or `mode="init"` re-applies hardcoded values during module upgrades, destroying user modifications.
2. **Hard Dependency Coupling:** If demo data for POS references CRM or Events, the module manifest must explicitly depend on `crm` and `event`. This bloats module dependencies and prevents modular deployments.
3. **HTTP Worker Timeouts (502 Bad Gateway):** Loading dozens of products, floor plans, manufacturing orders, and accounting entries in a single synchronous install request takes 80–180 seconds. Reverse proxies (Nginx) and Odoo worker timers (`limit_time_real`) terminate the worker, rolling back the database.
4. **Email Queue Poisoning:** Generating demo leads, tickets, and sales orders automatically fires automated mail templates (`mail.mail`), sending unintended test emails to real administrators.

`hudson_pos_demo_data` completely solves all four problems.

---

### 3.2 Non-Destructive Data Guard (`demo_guard.py`)

The Guard system guarantees that demo data generation **never deletes, resets, or overwrites pre-existing data**.

#### How It Works
Before any suite runs, it activates the context manager `protect_existing(env)`:

```python
@contextlib.contextmanager
def protect_existing(env):
    run_start = datetime.now()
    state = _GuardState(env, run_start)
    token = _GUARD.set(state)
    try:
        with _patch_orm(state):
            yield state
    finally:
        _GUARD.reset(token)
```

#### The `_GuardState` Logic
1. **Pre-Existing Record Identification:**  
   A record is identified as pre-existing if its `create_date` is older than `run_start`:
   ```python
   def preexisting(self, records):
       records.env.cr.execute(
           f'SELECT id FROM "{records._table}" WHERE id = ANY(%s) AND create_date < %s',
           (ids, self.run_start))
       return records.browse([row[0] for row in records.env.cr.fetchall()])
   ```
2. **Selective Write Filtering (`allowed_vals`):**  
   If demo code attempts to write to a pre-existing record, the write is intercepted:
   - **Fields added in the current upgrade:** Allowed (because they did not exist previously, so no user data is overwritten).
   - **Additive Many2many links (`Command.link` on user groups or companies):** Allowed (expands permissions without stripping existing rights).
   - **Pre-existing scalar fields (e.g. changing an existing name, email, or price):** **Silently dropped and logged.**
3. **Unlink Prevention:**  
   `unlink()` called by demo code on pre-existing records is completely blocked.

---

### 3.3 Probe-Based Progressive Autoloader (`demo_autoloader.py`)

The autoloader decouples demo suites from module manifests using a dynamic **Probe System**.

#### Probe Grammar
A suite declares `requires` (mandatory probes) and `probes` (optional feature probes):
- `'model.name'` &rarr; Model exists in the active registry.
- `'model.name/field_name'` &rarr; Model exists and possesses that specific field.
- `'module:technical_name'` &rarr; Module is installed and initialized in `env.registry._init_modules`.
- `'@pos_core'` &rarr; Base Point of Sale engine is ready.

```python
def _probe_available(env, probe):
    if probe == POS_CORE:
        return all(m in env.registry._init_modules for m in POS_CORE_MODULES)
    if probe.startswith('module:'):
        return probe[7:] in env.registry._init_modules
    model, _sep, field = probe.partition('/')
    if model not in env.registry:
        return False
    return not field or field in env[model]._fields
```

#### Progressive Re-Hydration via `_register_hook`
Whenever Odoo rebuilds its registry (e.g., an administrator installs `elearning` days after `hudson_pos_demo_data` was installed), `_register_hook` detects the delta:
$$\Delta_{\text{probes}} = \text{Available Probes} \setminus \text{Recorded Saved Probes}$$
Any suite that requires or utilizes the newly available probes is automatically enqueued and executed.

---

### 3.4 Asynchronous Worker Queue & Timeout Prevention

To prevent HTTP request timeouts and 502 Bad Gateway errors during database initialization:
1. `_post_init_hook` registers multi-company records and enqueues all eligible suites in `ir.config_parameter` under key `hudson_pos_demo_data.autoload_queue`.
2. The scheduled action `ir_cron_load_demo_queue` is triggered.
3. The cron executes each suite in its **own isolated database transaction** (`env.cr.commit()`).
4. If a suite crashes or a worker restarts, `attempts` counters track retries (`MAX_ATTEMPTS = 3`). Unstable suites are skipped without halting the remaining queue.

---

### 3.5 Clean Teardown & Mail Notification Purging

#### Mail Queue Purging (`_purge_queued_mails`)
Demo data creation frequently triggers business logic that queues notifications (welcome emails, lead assignments, approval requests). The autoloader captures the maximum ID from `mail_mail` before execution and immediately unlinks any queued mail records generated by the suite:
```python
def _purge_queued_mails(env, last_mail_id):
    if last_mail_id is None or 'mail.mail' not in env.registry:
        return
    with env.cr.savepoint():
        queued = env['mail.mail'].sudo().search([
            ('id', '>', last_mail_id), ('state', 'in', ('outgoing', 'exception')),
        ])
        if queued:
            queued.unlink()
```

#### Deterministic Record Binding (`_bind` & `_ref`)
All demo records are bound to explicit XML IDs via `ir.model.data` (`noupdate=True`). On module uninstall, `_uninstall_hook` calls `clear_pos_demo_data(env)` to delete all demo records cleanly by their XML ID references.

---

### 3.6 Developer Tutorial: Authoring a New Demo Suite

Follow these steps to add a new demo suite (e.g., `demo_bar_cocktails_suite.py`):

#### Step 1: Create the Suite File
Create `hudson_pos_demo_data/models/demo_bar_cocktails_suite.py`:

```python
# -*- coding: utf-8 -*-
import logging
from odoo import Command
from .demo_guard import protect_existing
from .demo_company_setup_suite import _ref, _bind, _get_or_create

_logger = logging.getLogger(__name__)
MODULE = 'hudson_pos_demo_data'

def load_bar_cocktails_suite_demo_data(env, pos_config_ids=None):
    """Generates cocktail products, bar recipes, and station routing."""
    with protect_existing(env):
        _logger.info("Hudson Demo: Loading Bar Cocktails Suite...")
        
        # 1. Lookup Category
        drink_cat = _ref(env, 'pos_category_drinks')
        if not drink_cat:
            return

        # 2. Create Cocktail Product idempotently
        cocktail = _get_or_create(env, 'product_mojito', 'product.product', {
            'name': 'Classic Cuban Mojito',
            'available_in_pos': True,
            'pos_categ_ids': [Command.link(drink_cat.id)],
            'list_price': 12.50,
            'type': 'consu',
        })
        _logger.info("Hudson Demo: Bar Cocktails loaded successfully.")
```

#### Step 2: Register the Suite in `demo_autoloader.py`
Add the entry into `SUITES` in `hudson_pos_demo_data/models/demo_autoloader.py`:

```python
    ('bar_cocktails', 'demo_bar_cocktails_suite', 'load_bar_cocktails_suite_demo_data',
     ('product.product', 'pos.category'), ('module:pos_restaurant', 'mrp.bom')),
```

*Note: The suite will now automatically run as soon as `product.product` and `pos.category` are available, and will re-run to link BoMs if `mrp` is installed later.*

---

## 4. POS Frontend & OWL 2 Component Architecture

### 4.1 Gantt & Timeline Booking Screen (`BookingScreen`)
Located in `hudson_pos_booking/static/src/js/booking_screen.js`:
- Built with OWL 2 Component standards using `proxy` reactive state.
- Renders an interactive 24-hour Gantt grid (`0am` to `11pm`) with drag-and-drop schedule adjusting.
- Filterable by date, calendar period (day, week, month, quarter), and reservation state (`confirmed`, `checked_in`, `checked_out`).
- Supports offline walk-in bookings without requiring customer email addresses.

### 4.2 Real-time Floor Plan Badges & Table Status Rings
- **Floor Plan Badge Patch (`restaurant_table_patch.js`)**:
  - Dynamically calculates upcoming reservations within a configurable time window (e.g., next 90 minutes).
  - Displays a visual badge on the table widget with guest name, party size, and celebration emojis (`🎉`, `🎂`).
- **Table Status Rings (`hudson_pos_theme/static/src/xml/floor_table_status.xml`)**:
  - Injects SVG status borders around tables indicating order states (draft order, kitchen preparation in-progress, bill printed).

### 4.3 Interactive Waitlist Panel & Smart Table Picker
Located in `hudson_pos_waitlist/static/src/pos/waitlist_panel.js` & `waitlist_table_picker.js`:
- Modal dialogue triggered from the POS top navigation bar (`navbar_patch.js`).
- Displays live waiting guests with active wait duration chips.
- "Seat Guest" invokes the Smart Table Picker:
  - Filters tables by floor preference, matching capacity, and cleanliness/availability.
  - Suggests adjacent multi-table combinations for large parties and automatically executes Odoo table merges.

### 4.4 WebSocket / Bus Notification Architecture
The suite uses Odoo's long-polling/WebSocket bus service (`bus.bus`):
- `BOOKING_UPDATE`: Broadcast whenever a table reservation is created, rescheduled, or cancelled. Handled by `pos_store_patch.js` via `upsertBooking(this, payload.booking_data)`.
- `WAITLIST_UPDATE`: Broadcast when guests join, leave, or are seated. Refreshes the POS badge count and live waitlist panel in real time.
- `KDS_ORDER_UPDATE`: Real-time order dispatch to kitchen preparation stations.

---

## 5. Concurrency, Row Locking & High-Volume Data Integrity

High-volume restaurants frequently experience race conditions when multiple hosts operate POS terminals simultaneously while hundreds of guests scan QR codes. The suite implements robust database-level serialization.

### 5.1 Safe Queue Numbering (`SELECT ... FOR UPDATE`)
To prevent duplicate ticket numbers (e.g., two guests receiving `W-005` at the same second):

```python
# models/pos_waitlist_entry.py
env.cr.execute("""
    SELECT last_number 
    FROM pos_waitlist_counter 
    WHERE pos_config_id = %s AND date = %s 
    FOR UPDATE
""", (pos_config.id, today))
row = env.cr.fetchone()
next_num = (row[0] + 1) if row else 1
# Record update occurs under row-level lock
```

### 5.2 Multi-Terminal Seating Collision Prevention
If Host A on Terminal 1 and Host B on Terminal 2 both click "Seat Guest" on Table 4 at the same instant:
1. Terminal 1 issues a seating request.
2. The server locks Table 4's record: `table = self.env['restaurant.table'].browse(table_id).with_context(active_test=False)` followed by `env.cr.execute("SELECT id FROM restaurant_table WHERE id = %s FOR UPDATE", [table.id])`.
3. Terminal 1 validates that the table is unoccupied and assigns the guest.
4. Terminal 2's request unblocks from the row lock, detects the table is now occupied, rejects the transaction, and prompts Host B with a clear error: *"Table was just assigned to another guest. Please select an alternate table."*

### 5.3 Customer Partner Deduplication Locks
When multiple guests register via QR using identical phone numbers simultaneously:
- A row lock on `pos_waitlist_partner_lock` serialized by phone number prevents duplicate `res.partner` records from being created in multi-threaded environments.

---

## 6. Dynamic Wait Time Calculation Engine

Rather than displaying static queue multipliers (e.g. $\text{Position} \times 15\text{ min}$), `hudson_pos_waitlist` utilizes a dynamic simulation model:

$$T_{\text{wait}} = f(\text{Free Tables}, \text{Occupied Turnover Rate}, \text{Party Size Match}, \text{Historical Gap})$$

1. **Table Matching:** Partitions the queue into party sizes matching specific table capacities (2-tops, 4-tops, 8-tops).
2. **Occupancy Simulation:** Evaluates occupied tables ordered by longest elapsed seating duration.
3. **Rolling Median Turnover:** Calculates the rolling median time between table releases over the last 60 minutes.
4. **Stretch Factor:** If recent guests experienced delays beyond quoted estimates, a dynamic stretch multiplier ($1.1 \times$ to $1.3 \times$) is applied automatically to prevent under-quoting wait times.
5. **Output Format:** Rendered as conservative time bands (e.g., `~10-15 min`, `~20-30 min`, `30+ min`) to maintain guest trust.

---

## 7. Database Migrations, Hooks & Windows Environment Caveats

### Windows Filestore & Service Permissions
When developing on Windows with Odoo installed as a service (`odoo-server-20.0` running under `LocalSystem`):
- **Filestore Isolation Caveat:** CLI commands executed under the developer user account write to a different filestore than the Windows service.
- **Remediation:** After running CLI upgrades or database initialization, flush cached asset bundles:
  ```bash
  python.exe server/odoo-bin shell -c server/odoo.conf -d HUDSON --no-http
  >>> env.cr.execute("DELETE FROM ir_attachment WHERE url LIKE '/web/assets/%'")
  >>> env.cr.commit()
  ```
- Restart the service via PowerShell: `Restart-Service odoo-server-20.0`.

### Migration Structure
Each module maintains versioned migration directories (`migrations/20.0.x.x.x/`):
- `pre-migrate.py`: Adjusts column constraints, renames obsolete columns, and prepares schemas.
- `post-migrate.py`: Re-evaluates computed fields, maps legacy XML IDs, and seeds default parameters.
- `end-migrate.py`: Cleans obsolete views and updates foreign key references.

---

## 8. Automated Testing & Verification

The suite includes comprehensive automated test coverage built upon Odoo's `TransactionCase`.

### Running the Test Suites

To execute tests for the custom suite via Git Bash / Terminal:

```bash
# Test Table Booking Availability and Reservations
python.exe server/odoo-bin -c server/odoo.conf -d HUDSON \
  -u hudson_pos_booking --test-tags /hudson_pos_booking:TestBookingAvailability \
  --stop-after-init --http-port=8099

# Test QR Waitlist Join Flow & Concurrency
python.exe server/odoo-bin -c server/odoo.conf -d HUDSON \
  -u hudson_pos_waitlist --test-tags /hudson_pos_waitlist:TestWaitlistJoin \
  --stop-after-init --http-port=8099

# Test Multi-Company Demo Data Setup
python.exe server/odoo-bin -c server/odoo.conf -d HUDSON \
  -u hudson_pos_demo_data --test-tags /hudson_pos_demo_data:TestDemoCompanies \
  --stop-after-init --http-port=8099
```

### Core Test Classes Reference

| Test File | Module | Key Verifications |
|---|---|---|
| `test_booking_availability.py` | `hudson_pos_booking` | Slot calculation, multi-table resource allocation, timezone handling, checkout time truncation. |
| `test_event_booking_and_wishes.py` | `hudson_pos_booking` | Celebration questionnaire parsing, anniversary email/SMS scheduling, yearly wishing cron dispatch. |
| `test_waitlist_join.py` | `hudson_pos_waitlist` | Phone validation via `phonenumbers`, cookie session establishment, deduplication locks. |
| `test_waitlist_floor.py` | `hudson_pos_waitlist` | Floor plan table suggestion matching, capacity filters, multi-table combination logic. |
| `test_demo_companies.py` | `hudson_pos_demo_data` | Multi-company creation (Company 1, 2, 3), GSTIN checksum validation, user company permission grants. |

---

## 9. Summary for Developers

When extending or maintaining this suite:
1. **Never edit stock Odoo modules directly:** Always extend via inheritance (`_inherit = [...]`) inside `hudson_pos_booking` or `hudson_pos_waitlist`.
2. **Always respect the Demo Data Guard:** When writing demo loaders, wrap your logic in `with protect_existing(env):` and bind records using `_bind()` or `_get_or_create()` with deterministic XML IDs.
3. **Use Row Locks on Shared Resources:** When modifying table seating or daily numbering counters, always lock the target row (`FOR UPDATE`) to maintain strict concurrency safety across multiple POS terminals.
4. **Follow OWL 2 Conventions:** Extend POS components using `@web/core/utils/patch` rather than replacing components outright.
