# -*- coding: utf-8 -*-
# Part of Odoo. See LICENSE file for full copyright and licensing details.

from odoo import fields, models


class ResUsersSettings(models.Model):
    _inherit = 'res.users.settings'

    homemenu_config = fields.Json(string="Home Menu Configuration", readonly=True)
    color_scheme = fields.Selection(
        [("system", "System"), ("light", "Light"), ("dark", "Dark")],
        default="system",
        required=True,
        string="Color Scheme",
    )
    app_icon_style = fields.Selection(
        [
            ("odoo", "Odoo Default"),
            ("themed", "Gradient Tiles"),
            ("outline", "Outline"),
        ],
        default="themed",
        required=True,
        string="App Icons",
        help="Odoo Default: each module's own icon. Gradient Tiles: white glyph "
             "on a colored tile. Outline: colored line glyph in an outlined tile.",
    )

    def write(self, vals):
        if not vals.get("color_scheme", "system"):
            vals.pop("color_scheme")
        if not vals.get("app_icon_style", "themed"):
            vals.pop("app_icon_style")
        return super().write(vals)
