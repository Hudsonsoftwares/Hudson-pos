# -*- coding: utf-8 -*-
# Part of Hudson POS. See LICENSE file for full copyright and licensing details.
"""Resto Cafe Solutions - role-based staff logins for training videos.

Creates, idempotently, one internal user per restaurant role, each with only the access rights
that role needs, so a trainer can log in as that person and record what they really see:

  login     employee         role
  -------   --------------   ---------------------------------------------------------------
  waiter    Mohammed Bilal   POS (floor plan, orders), own shifts
  chef      Rahul Nair       POS user (Kitchen / Preparation Display), Inventory, Manufacturing
                             (Shop Floor, central kitchen), Quality
  host      Priya Menon      POS (bookings, waitlist), Contacts, Appointments, Events
  cashier   Sneha Pillai     POS (payment, session closing), Contacts
  manager   Suresh Kumar     POS / Inventory / Manufacturing / Quality admin, Purchase, Approvals,
                             Planning admin, Attendance officer, Sales, Contacts

The custom restaurant modules have no groups of their own: Kitchen Display, Booking and Waitlist
follow the Point of Sale groups, Shop Floor / Kitchen Terms follow Manufacturing.

Each user is linked to the existing demo employee of that role (HR suite) when that employee has no
login yet (an existing hand-made login is never reused: its access and password are unknown), so the
employee's planning shifts, attendance and payslips show up for that login. The password is the
``hudson_pos_demo_data.staff_password`` system parameter (default ``RestoDemo@2026``).

Groups of apps that are not installed are skipped; when such an app is installed later, the suite
runs again and only *adds* the new groups (the demo guard never removes or overwrites anything).
"""
import logging

from odoo import Command

_logger = logging.getLogger(__name__)

MODULE = 'hudson_pos_demo_data'
PASSWORD_PARAM = 'hudson_pos_demo_data.staff_password'
DEFAULT_PASSWORD = 'RestoDemo@2026'
CTX = {'tracking_disable': True, 'mail_create_nolog': True, 'mail_create_nosubscribe': True,
       'mail_auto_subscribe_no_notify': True, 'no_reset_password': True, 'mail_notify_noemail': True}

# groups every staff login gets (missing apps are skipped)
COMMON_GROUPS = [
    'base.group_user',
    'point_of_sale.group_pos_user',
    'hudson_planning.group_planning_user',
    'dms.group_dms_user',
    'hudson_knowledge.group_knowledge_user',
]
APPOINTMENT_USER = ['appointment.group_appointment_user', 'appointment1.group_appointment_user']
APPOINTMENT_MANAGER = ['appointment.group_appointment_manager', 'appointment1.group_appointment_manager']

STAFF = [
    # xid, login, user name, employee name, job title, extra groups
    ('rc_staff_waiter', 'waiter', 'Mohammed Bilal (Waiter)', 'Mohammed Bilal',
     'Senior Service Captain & Waiter', []),
    ('rc_staff_chef', 'chef', 'Rahul Nair (Chef)', 'Rahul Nair', 'Head Chef', [
        'stock.group_stock_user',
        'mrp.group_mrp_user',
        'Quality.group_quality_user',
    ]),
    ('rc_staff_host', 'host', 'Priya Menon (Host)', 'Priya Menon', 'Host & Reception', [
        'base.group_partner_manager',
        'event.group_event_user',
    ] + APPOINTMENT_USER),
    ('rc_staff_cashier', 'cashier', 'Sneha Pillai (Cashier)', 'Sneha Pillai', 'POS Cashier & Receptionist', [
        'base.group_partner_manager',
    ]),
    ('rc_staff_manager', 'manager', 'Suresh Kumar (Manager)', 'Suresh Kumar', 'Restaurant General Manager', [
        'base.group_partner_manager',
        'point_of_sale.group_pos_manager',
        'stock.group_stock_manager',
        'mrp.group_mrp_manager',
        'Quality.group_quality_manager',
        'purchase.group_purchase_user',
        'approvals.group_approval_manager',
        'event.group_event_user',
        'hudson_planning.group_planning_manager',
        'hr_attendance.group_hr_attendance_officer',
        'sales_team.group_sale_salesman',
    ] + APPOINTMENT_MANAGER),
]


def _ref(env, xid):
    return env.ref(xid if '.' in xid else f'{MODULE}.{xid}', raise_if_not_found=False)


def _bind(env, xid, record):
    """Give ``record`` the xmlid ``hudson_pos_demo_data.<xid>`` (noupdate) if it has none yet."""
    if not _ref(env, xid):
        env['ir.model.data'].sudo().create({
            'module': MODULE, 'name': xid, 'model': record._name, 'res_id': record.id, 'noupdate': True,
        })
    return record


def _groups(env, xids):
    groups = env['res.groups']
    for xid in xids:
        group = env.ref(xid, raise_if_not_found=False)
        if group and group._name == 'res.groups':
            groups |= group
    return groups


def load_staff_logins_suite_demo_data(env):
    password = env['ir.config_parameter'].sudo().get_param(PASSWORD_PARAM) or DEFAULT_PASSWORD
    # Act as the administrator (still sudo), not OdooBot: linking a login to an employee moves the
    # employee's bank account to the login's contact and un-trusts it, which account refuses to
    # OdooBot outside install mode ("You do not have the rights to trust or un-trust accounts").
    admin = env.ref('base.user_admin', raise_if_not_found=False)
    Users = env['res.users'].with_user(admin) if admin else env['res.users']
    Users = Users.sudo().with_context(active_test=False, **CTX)
    has_hr = 'hr.employee' in env.registry
    company = env.ref('base.main_company', raise_if_not_found=False) or env.company
    created = []

    for xid, login, name, emp_name, job_title, extra in STAFF:
        groups = _groups(env, COMMON_GROUPS + extra)
        employee = env['hr.employee'].sudo().with_context(active_test=False).search(
            [('name', '=', emp_name)], limit=1) if has_hr else False

        user = _ref(env, xid) or Users.search([('login', '=', login)], limit=1)
        if user:
            _bind(env, xid, user)
            missing = groups - user.group_ids
            if missing:  # additive only: the guard never lets demo code remove access
                user.write({'group_ids': [Command.link(g.id) for g in missing]})
            continue

        vals = {
            'name': name,
            'login': login,
            'email': f'{login}@restocafe.example.com',
            'password': password,
            'tz': 'Asia/Kolkata',
            'company_id': company.id,
            'company_ids': [Command.link(company.id)],
            'group_ids': [Command.set(groups.ids)],
        }
        if employee and not employee.user_id:
            # hr's res.users.create links the existing employee to the new user
            vals['create_employee_id'] = employee.id
        elif employee:
            # the employee already has a (hand-made) login of unknown access: never reuse it, the role
            # login stays without employee (no duplicate employee in HR / payroll)
            _logger.info("Hudson POS demo: %s already has login %s; '%s' is created without employee",
                         emp_name, employee.user_id.login, login)
        elif has_hr:
            vals['create_employee'] = True
        user = _bind(env, xid, Users.create(vals))
        created.append(login)

        if has_hr and not employee:
            employee = env['hr.employee'].sudo().search([('user_id', '=', user.id)], limit=1)
            if employee and 'job_title' in employee._fields and not employee.job_title:
                employee.job_title = job_title

    if created:
        _logger.info("Hudson POS demo: staff logins created: %s", ", ".join(created))
