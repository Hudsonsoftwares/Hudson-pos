# -*- coding: utf-8 -*-
"""-> 1.15: the 'Left' status is removed; it duplicated 'No Show'.

Existing Left visits become No Show before the selection value disappears, so no entry is
left with a state the field no longer knows.
"""


def migrate(cr, version):
    cr.execute("UPDATE pos_waitlist_entry SET state = 'no_show' WHERE state = 'left'")
