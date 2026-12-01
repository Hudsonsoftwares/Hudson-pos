# -*- coding: utf-8 -*-
# Part of Hudson. See LICENSE file for full copyright and licensing details.

from . import models
from .models.demo_data_loader import load_pos_demo_data, clear_pos_demo_data
from .models.demo_autoloader import reset_state


def _post_init_hook(env):
    """Schedule the demo data load.

    The module depends only on ``base``, so when it is installed together with other modules
    (new database, or as an auto_install module) the registry is still partial at this point.
    Resetting the auto-load state makes ``hudson.pos.demo.autoloader._register_hook`` load the
    demo data of every installed app once all modules are loaded; apps installed later are
    picked up automatically by the same hook.

    The demo companies (Company 2 / Company 3) and the users' access to them are created right
    here, before the apps installed in the same run hook into company creation: created later
    from the background job, company creation can fail on a database with POS / Accounting
    (it then touches the very scheduled action that is running). The background step stays as
    an idempotent fallback.
    """
    import logging
    from .models.demo_guard import protect_existing
    from .models.demo_company_setup_suite import _multi_company
    try:
        with env.cr.savepoint(), protect_existing(env):
            _multi_company(env)
    except Exception:  # noqa: BLE001 - demo data must never block the install
        logging.getLogger(__name__).exception("Hudson POS demo: multi-company setup at install failed")
    reset_state(env)


def _uninstall_hook(env):
    """Clean up demo data records when hudson_pos_demo_data is uninstalled."""
    clear_pos_demo_data(env)
    reset_state(env)
