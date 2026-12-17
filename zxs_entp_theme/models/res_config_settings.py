# -*- coding: utf-8 -*-
# Part of Odoo. See LICENSE file for full copyright and licensing details.

from odoo import api, fields, models

# Palette key -> ir.asset records (data/ir_asset_palettes.xml) that load it.
# 'indigo' is the theme's built-in default and needs no asset.
BRAND_PALETTES = {
    'lagoon_teal': (
        'zxs_entp_theme.asset_palette_lagoon_teal',
        'zxs_entp_theme.asset_palette_lagoon_teal_dark',
    ),
    'hudson_navy': (
        'zxs_entp_theme.asset_palette_hudson_navy',
        'zxs_entp_theme.asset_palette_hudson_navy_dark',
    ),
}


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    zxs_brand_palette = fields.Selection(
        [('indigo', "Indigo (default)"), ('lagoon_teal', "Lagoon Teal (Resort)"),
         ('hudson_navy', "Hudson Navy (Resort)")],
        string="Brand Palette",
        help="Colour of the top bar, buttons, links and active states in every app, "
             "for all users of this database, in light and dark mode.",
    )

    @api.model
    def _zxs_palette_assets(self, palette):
        assets = self.env['ir.asset'].sudo().with_context(active_test=False)
        for xml_id in BRAND_PALETTES.get(palette, ()):
            asset = self.env.ref(xml_id, raise_if_not_found=False)
            if asset:
                assets |= asset
        return assets

    @api.model
    def get_values(self):
        res = super().get_values()
        palette = 'indigo'
        for key in BRAND_PALETTES:
            assets = self._zxs_palette_assets(key)
            if assets and all(assets.mapped('active')):
                palette = key
        res['zxs_brand_palette'] = palette
        return res

    def set_values(self):
        super().set_values()
        chosen = self.zxs_brand_palette or 'indigo'
        for key in BRAND_PALETTES:
            assets = self._zxs_palette_assets(key)
            wanted = key == chosen
            # Writing ir.asset clears the assets cache: bundles rebuild on next load
            assets.filtered(lambda asset: asset.active != wanted).write({'active': wanted})
