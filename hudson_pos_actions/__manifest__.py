# -*- coding: utf-8 -*-
# Part of Hudson. See LICENSE file for full copyright and licensing details.

{
    'name': 'POS Actions Menu Enhancements',
    'version': '20.0.1.0.14',
    'category': 'Sales/Point of Sale',
    'author': 'Hudson',
    'summary': 'Enhanced POS Actions (3-dot) menu and Self-Order configuration matching Odoo Online SaaS',
    'description': """
        Extends the Odoo POS Actions (3-dot) menu with:
        - 5-column grid layout matching Odoo Online
        - Customer Note with backend persistence
        - Bill generation and printing
        - Enter Code with coupon/promo/discount validation
        - Seamless integration with Guest, Split, Transfer, Set Order Name, Reward, Pricelist, and Info
        - No Odoo branding: receipts, POS / customer display logo, tab titles and icons, dialogs
        - Works for retail POS too (Point of Sale alone): installed automatically with Point of Sale
        (The Self-Order parts - Pay after Each Order, 'Order Now' / Cancel Order on the QR ordering
        pages - are in the Kitchen Display module, installed with POS Restaurant.)
    """,
    # No pos_restaurant: the module also serves retail POS (Quotation / Order button). Its only
    # restaurant-only template tweak lives in hudson_pos_theme (installed with POS Restaurant).
    # Self Order parts (QR ordering landing / cart, pay-after setting, payment pages) live in
    # hudson_kitchen_display: core pos_self_order requires POS Restaurant.
    'depends': ['point_of_sale', 'pos_sale'],
    'data': [
        'views/pos_debrand_templates.xml',
    ],
    'assets': {
        'point_of_sale._assets_pos': [
            'hudson_pos_actions/static/src/scss/pos_actions_modal.scss',
            'hudson_pos_actions/static/src/js/control_buttons_patch.js',
            'hudson_pos_actions/static/src/js/product_info_guard.js',
            'hudson_pos_actions/static/src/xml/control_buttons.xml',
            # No "Odoo" branding in any POS (retail or restaurant): logo, dialogs.
            'hudson_pos_actions/static/src/debrand/pos_debrand.scss',
            'hudson_pos_actions/static/src/debrand/pos_debrand.xml',
            'hudson_pos_actions/static/src/debrand/dialog_debrand.js',
        ],
        # Customer display (own bundle): no "Powered by Odoo" footer, POS logo on the idle screen.
        'point_of_sale.customer_display_assets': [
            'hudson_pos_actions/static/src/debrand/customer_display_debrand.xml',
        ],
    },
    'installable': True,
    # Installed automatically with Point of Sale, with or without POS Restaurant.
    'auto_install': ['point_of_sale'],
    'license': 'LGPL-3',
}
