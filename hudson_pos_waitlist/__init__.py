# -*- coding: utf-8 -*-
import importlib
from . import models
from . import controllers

importlib.reload(models)
importlib.reload(controllers)


def _post_init_hook(env):
    """On install, every existing POS gets QR Self Join enabled, a token and its QR code."""
    configs = env['pos.config'].with_context(active_test=False).search([])
    configs.filtered(lambda c: not c.enable_qr_self_join).enable_qr_self_join = True
    for config in configs:
        config._ensure_waitlist_token()
    configs._ensure_qr_code()
