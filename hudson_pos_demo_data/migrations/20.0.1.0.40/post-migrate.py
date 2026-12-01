# -*- coding: utf-8 -*-
# Part of Hudson POS. See LICENSE file for full copyright and licensing details.
"""-> 20.0.1.0.40: repair databases created while the demo guard blocked the multi-company setup.

Company 2 / Company 3 were created, but the guard skipped the writes giving the existing users
access to them (and the admin the multi-company group), and kept Odoo's default "My Company"
name. The guard now allows those additive links and the rename of an untouched "My Company";
this re-runs only those two steps. Still guarded: nothing a user changed is overwritten.
"""
import logging

from odoo import api, SUPERUSER_ID

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    from odoo.addons.hudson_pos_demo_data.models.demo_guard import protect_existing
    from odoo.addons.hudson_pos_demo_data.models.demo_company_setup_suite import _branding, _multi_company
    env = api.Environment(cr, SUPERUSER_ID, {})
    with protect_existing(env):
        for name, step in (('multi-company', _multi_company), ('branding', _branding)):
            try:
                with env.cr.savepoint():
                    step(env)
            except Exception as e:  # noqa: BLE001 - a demo repair must never block the upgrade
                _logger.exception("Hudson POS demo: %s repair failed: %s", name, e)
