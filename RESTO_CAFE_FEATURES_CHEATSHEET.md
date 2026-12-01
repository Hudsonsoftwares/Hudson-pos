# Resto Cafe Solutions: Comprehensive Feature Cheatsheet

**Platform:** Odoo 20.0 Enterprise & Community Custom Suite  
**Business Profile:** Full-Service Restaurant, Aesthetic Cafe, Banquet & Highway Catering  
**Source Baseline:** `hudson_pos_demo_data`, `hudson_pos_booking`, `hudson_pos_waitlist`, `hudson_kitchen_display`, `hudson_pos_theme`, `hudson_pos_actions`

---

## 1. Executive Capability Matrix

```mermaid
mindmap
  root((Resto Cafe<br/>Solutions))
    Front of House
      Interactive Floor Plans
      Table Booking Bridge
      QR Waitlist & Virtual Queue
      Dine-In Pre-Order Food
      Loyalty & Gift Cards
    Kitchen & Production
      Kitchen Display System KDS
      Central Kitchen MRP
      Recipe Engineering ECOs
      Station Timers & Audio Chimes
    Cold-Chain & Inventory
      3-Step Warehouse Logistics
      FEFO Expiration Tracking
      Reefer Transit Replenishment
      Blanket Purchase Tenders
    Catering & Events
      Banquet Quotation Templates
      Equipment Rentals
      Coffee Subscriptions MRR
      Masterclasses & Festivals
    Marketing & eCommerce
      Packaged Food Webshop
      Yearly Celebration Wishes
      CRM Catering Pipeline
      SMS & Email Campaigns
    Workforce & Compliance
      Shift Rotas & 2-Week Rosters
      eLearning Staff Academy
      FSSAI Hygiene Standards
      Indian Payroll PF and ESI
```

---

## 2. Front of House & POS Operations

| Feature | Technical Module | Description & Demo Implementation |
|---|---|---|
| **Decorated Floor Plans** | `pos_restaurant`, `hudson_pos_theme` | **Main Dining Room** (12 tables with walls, reception desk, waiting lounge, open kitchen pass, coffee/mocktail bar with stools, family booths, chef's table, restrooms) & **Garden Patio** (12 tables with perimeter hedges, fountain, parasols, fairy lights, live BBQ grill, and fire-pit lounge). |
| **Table Status Rings & Ergonomics** | `hudson_pos_theme` | Real-time SVG status borders around tables indicating order states (Free = green, Occupied = blue, Unsent items to kitchen = orange, Booked = purple); 48px touch-optimized targets. |
| **Table Booking Bridge** | `hudson_pos_booking` | Non-invasive bridge linking Odoo `appointment` to POS: floor plan booking badges, 24-hour Gantt reservation screen, drag-and-drop table allocation, and walk-in creation without email requirement. |
| **QR Waitlist & Virtual Queue** | `hudson_pos_waitlist` | Contactless guest self-registration (`/waitlist/join/<token>`), live position tracking (`/waitlist/s/<token>`), dynamic wait time prediction, POS host seating modal, and multi-table merging for large parties. |
| **Dine-In Food Pre-Ordering** | `hudson_pos_booking` | Allows guests to browse the menu and pre-order dishes during online table booking. Pre-ordered dishes automatically populate the open POS order ticket upon table check-in. |
| **Menu Courses** | `hudson_pos_demo_data` | 4-stage course pacing: **Starter**, **Main Course**, **Dessert**, **Drinks**. |
| **Preparation Note Models** | `hudson_pos_demo_data` | Quick kitchen modifiers: *"Extra Spicy"*, *"Less Sugar"*, *"No Ice"*, *"Jain Preparation"*, *"Gluten Free"*. |
| **Dynamic Pricelists & Happy Hour** | `point_of_sale`, `product` | **Happy Hour Pricelist** (automatic 20% discount on beverages/starters) and **VIP Member Pricelist** (15% sitewide). |
| **Loyalty, eWallets & Gift Cards** | `pos_loyalty`, `loyalty` | Customer loyalty points program, redeemable digital eWallets, gift cards, and promotional discount coupons. |
| **Modern 5-Column Actions & Debranding** | `hudson_pos_actions` | Clean 5-column action modal; backend-persisted customer notes; 100% debranded receipts, customer-facing screens, and dialogues (no third-party vendor watermarks). |
| **Multi-Payment & UPI QR** | `point_of_sale`, `payment` | Split billing, bill printing, integrated cash/card journals, and dynamic UPI QR code printed directly on guest receipts. |

---

## 3. Kitchen Operations, KDS & Production

| Feature | Technical Module | Description & Demo Implementation |
|---|---|---|
| **Kitchen Display System (KDS)** | `hudson_kitchen_display` | Replaces Enterprise Preparation Display on Community: dedicated Grill Screen, Bar Screen, Cold Prep Station, and Dishwashing queue. |
| **Station Progression & Timers** | `hudson_kitchen_display` | Order cards advance across stages (`To Cook` &rarr; `Ready` &rarr; `Completed`) with configurable "Late" warning thresholds (e.g. flashing red after 15 minutes). |
| **Audio Notification Chimes** | `hudson_kitchen_display` | Web Audio API chimes sound automatically when new tickets arrive from POS or QR ordering. |
| **Public Order Tracking Screen** | `hudson_kitchen_display` | Customer-facing pickup display (`/pos-order-status/<token>`) showing ticket numbers in "Preparing" and "Ready for Pickup". |
| **Kitchen Prep Time Auditing** | `hudson_kitchen_display` | Pivot and graphical analysis tracking average preparation duration per cook, station, and hour of the day. |
| **Central Kitchen Manufacturing (MRP)** | `mrp`, `hudson_pos_demo_data` | Multi-level Bills of Materials (BoMs) for batch production (e.g. 50 kg Dum Biryani base, 20 L Toum garlic sauce, Shawarma marinades) with kitchen work centers and live labor timers. |
| **Recipe Versioning & PLM** | `mrp_plm`, `hudson_pos_demo_data` | Recipe Engineering Change Orders (`mrp.eco`) for adjusting ingredient proportions, cost revisions, and version control. |

---

## 4. Cold-Chain Supply Chain, Procurement & FEFO

| Feature | Technical Module | Description & Demo Implementation |
|---|---|---|
| **Multi-Tier Warehouse Network** | `stock`, `hudson_pos_demo_data` | **Central Kitchen Warehouse** (3-step receiving/delivery) &rarr; **Distribution Center (DC)** &rarr; **Reefer Transit** &rarr; **Outlet 1 (Dine-in)** / **Outlet 2 (Express)**. |
| **Cold-Chain Pull & Push Routes** | `stock`, `hudson_pos_demo_data` | Refrigerator-vehicle transit locations with automated pull routes and push rules putting inbound stock directly into walk-in chillers. |
| **FEFO Expiration Tracking** | `product_expiry`, `stock` | Perishables category with automated First-Expiry, First-Out removal strategy. Tracks shelf life, removal dates, alert dates, and scrap management for dairy and meats. |
| **Blanket Purchase Agreements** | `purchase_requisition` | Long-term supplier contracts (e.g. 100 kg Basmati Rice @ ₹120/kg blanket order with staged call-off releases). |
| **Vendor Tenders & Comparisons** | `purchase`, `hudson_pos_demo_data` | Calls for tender comparing dairy suppliers, espresso bean roasters, and local produce vendors on lead times and unit costs. |
| **Preventive Equipment Maintenance** | `maintenance`, `quality` | Scheduled AMCs for high-value restaurant assets: espresso machine descaling, deep fryer calibration, walk-in chiller temperature checks, and breakdown tickets. |

---

## 5. Catering, Banquets, Rentals & Subscriptions

| Feature | Technical Module | Description & Demo Implementation |
|---|---|---|
| **Catering & Banquet Sales** | `sale_management` | Standardized quotation templates for Wedding Receptions, Corporate Luncheons, Birthday Bashes, and Live BBQ Stalls. |
| **Digital E-Signature & Prepayment** | `hudson_pos_demo_data`, `sale` | Online contract signing with deposit collection (down payments) before reserving staff and banquet halls. |
| **Equipment & Furniture Rentals** | `sale_renting`, `rental` | Hourly/daily rental tracking for chafing dishes, banquet chairs, mobile mocktail bars, and outdoor sound equipment. |
| **Recurring Subscriptions (MRR)** | `sale_subscription` | Corporate lunch memberships and weekly single-estate coffee bean subscriptions with recurring monthly billing. |
| **Event Planning & Shift Rotas** | `planning`, `project` | 2-week shift schedules linking catering chefs, banquet captains, and waitstaff shifts directly to booked sales orders. |
| **Field Service AMC & Installations** | `field_service` | Off-site catering setup tasks, coffee machine installations, and technician dispatch with parts tracking. |

---

## 6. Marketing, Loyalty & Packaged Food eCommerce

| Feature | Technical Module | Description & Demo Implementation |
|---|---|---|
| **Packaged Food Webshop** | `website_sale` | 25 published packaged retail items: Banana Chips, Black Pepper, Dosa Batter, Filter Coffee, Halwa, Plum Cake, Pickles, and Spice Powders with pack variants. |
| **Culinary Blog & Recipe Content** | `website_blog` | Content marketing articles on Malabar heritage recipes, barista brewing guides, and festival announcements. |
| **Event Ticketing & Masterclasses** | `event`, `website_event` | Ticketed cooking masterclasses, barista workshops, and Christmas Food Festivals with attendee badges. |
| **CRM Leads & Corporate Pipelines** | `crm` | Dedicated lead pipeline for Corporate Catering, Banquet Inquiries, and Wedding Hall Bookings with stage tracking. |
| **Celebration & Anniversary CRM** | `hudson_pos_booking` | Automated scheduled crons dispatching personalized Email and SMS wishes on guests' wedding anniversaries and birthdays. |
| **Customer Support Helpdesk** | `helpdesk` | Multi-team helpdesk with SLAs covering Guest Care, Catering Inquiries, Online Order Delivery, and POS Support. |

---

## 7. Workforce Management, eLearning & Compliance

| Feature | Technical Module | Description & Demo Implementation |
|---|---|---|
| **Employee Staff Roster** | `hr`, `hr_attendance` | 22 staff profiles covering Executive Chefs, Line Cooks, Baristas, Captains, Cashiers, and Delivery Drivers. |
| **Food Hygiene & Certifications** | `hr_skills`, `hudson_pos_demo_data` | FSSAI food hygiene certifications, barista accreditation levels, and expiry tracking on staff medical fitness cards. |
| **Resto Academy (eLearning)** | `website_slides` | Onboarding courses with video lessons and quizzes: *Kerala Cuisine Standards*, *Barista Mastery*, *Food Safety & Cross-Contamination*, and *Guest Etiquette*. |
| **Standard Operating Procedures (SOPs)**| `knowledge` | Centralized digital manuals: Opening Checklists, Closing Cash Reconciliations, Deep Cleaning Protocols, and Allergen Matrices. |
| **Indian Statutory Payroll** | `hudson_in_payroll` | Localized payroll runs calculating EPF, ESIC, Professional Tax (PT), Labour Welfare Fund (LWF), and Form 138 TDS. |
| **Fleet & Delivery Logistics** | `fleet`, `stock_picking_batch` | KL-registered delivery vans and electric scooters for local catering delivery with multi-order batch routing. |

---

## 8. Multi-Company Enterprise Architecture

| Company Name | Focus Area | Functional Role |
|---|---|---|
| **Resto Cafe Solutions (Main)** | Flagship Dine-In & Cafe | Premium fine dining, live coffee lounge, floor plan management, table reservations, and bar. |
| **Company 2 (Resto Express)** | Highway Express & Takeaway | High-speed counter service, mobile QR waitlist, grab-and-go packaged foods, and drive-through pickup. |
| **Company 3 (Catering & Logistics)** | Central Kitchen & Banquets | Bulk food manufacturing (MRP), cold-chain transit warehouse, event equipment rental, and corporate catering. |

---

## 9. Summary: How to Pitch This Suite to Restaurant Owners

When presenting the Resto Cafe platform to clients, emphasize:
1. **Zero Fragmentation:** Replaces 5+ separate SaaS tools (OpenTable + Toast POS + Kitchen Display + Shopify + 7shifts) with **one unified Odoo platform**.
2. **Contactless Guest Journey:** Guests reserve online &rarr; pre-order meals &rarr; receive automated SMS updates &rarr; join walk-in waitlists via QR &rarr; track their table in real-time.
3. **Food Waste & Cost Control:** Automated Central Kitchen batch production with FEFO prevents ingredient spoilage and locks in recipe profit margins.
4. **Year-Round Guest Retention:** Automated anniversary wishes, loyalty eWallets, and packaged retail foods keep guests engaged long after leaving the dining room.
