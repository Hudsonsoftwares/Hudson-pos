# -*- coding: utf-8 -*-
# Part of Hudson POS. See LICENSE file for full copyright and licensing details.
"""Resto Cafe Solutions - Recruitment, Online Jobs and Payroll demo data.

Recruitment / Online Jobs (hr_recruitment + website_hr_recruitment):
  * the 9 existing Resto Cafe jobs get descriptions, requirements, salary range and are published,
    plus 2 new openings (South Indian Cook, Kitchen Helper)
  * ~26 applicants in every stage (new, qualification, interviews, contract proposal, hired, refused)
    with sources (Website, Naukri, Indeed, Walk-in, Employee Referral), tags, priority, salaries in INR,
    interview meetings, and one hired applicant converted into an employee
Payroll (custom Hudson Indian Payroll - hudson_payroll_base / hudson_in_payroll):
  * monthly wages with Basic / HRA / Fixed breakdown, PAN, UAN, ESIC numbers, bank accounts
  * last month's pay run validated, current month's pay run computed (draft), with EPF / ESIC lines,
    a reimbursement input and a salary-advance deduction
"""
import logging
from datetime import date, datetime, time, timedelta

from dateutil.relativedelta import relativedelta

from odoo import Command, fields

_logger = logging.getLogger(__name__)

MODULE = 'hudson_pos_demo_data'
CTX = {'tracking_disable': True, 'mail_create_nolog': True, 'mail_create_nosubscribe': True,
       'mail_notrack': True, 'mail_auto_subscribe_no_notify': True, 'test_mode': True,
       'ignore_regime_lock': True}


# --------------------------------------------------------------------------- helpers
def _ref(env, xid):
    return env.ref(f'{MODULE}.{xid}', raise_if_not_found=False)


def _bind(env, xid, record):
    if not _ref(env, xid):
        env['ir.model.data'].sudo().create({
            'module': MODULE, 'name': xid, 'model': record._name, 'res_id': record.id, 'noupdate': True,
        })
    return record


def _get_or_create(env, xid, model, vals):
    rec = _ref(env, xid)
    if rec and rec.exists():
        return rec
    return _bind(env, xid, env[model].sudo().with_context(**CTX).create(vals))


def _user(env, key):
    return (_ref(env, 'rc_user_arjun') if key == 'arjun' else None) or env.ref('base.user_admin')


# --------------------------------------------------------------------------- recruitment
JOBS = {
    # existing job name: (xid, expected new hires, salary min, max, description, requirements)
    'Head Chef': ('rc_rec_job_head_chef', 1, 55000, 75000,
                  'Lead our Kerala and continental kitchen: menu planning, food cost, hygiene and a team of 12 cooks.',
                  '8+ years in a busy restaurant kitchen, 3 as Head or Executive Chef. FSSAI food safety training. Malayalam and English.'),
    'Sous Chef': ('rc_rec_job_sous_chef', 1, 38000, 48000,
                  'Run the hot line during service, train commis cooks and keep the cold room and prep lists in order.',
                  '5+ years of hot-kitchen experience, strong in Kerala seafood and tandoor.'),
    'Line Cook & Prep Specialist': ('rc_rec_job_line_cook', 3, 16000, 22000,
                                    'Prepare mise en place and cook à la minute on the grill, tawa and fry stations.',
                                    '1-3 years in a restaurant kitchen. Freshers with a catering diploma are welcome.'),
    'Head Barista & Cafe Specialist': ('rc_rec_job_barista', 2, 20000, 30000,
                                       'Dial in espresso, pour latte art and serve our filter coffee and cold brew menu.',
                                       '1+ year as a barista. Latte art and customer-facing English.'),
    'Senior Service Captain & Waiter': ('rc_rec_job_server', 4, 15000, 22000,
                                        'Welcome guests, take orders on the POS tablet, upsell and keep tables turning.',
                                        'Hotel management or 1+ year in fine-dine service. Weekend availability.'),
    'POS Cashier & Receptionist': ('rc_rec_job_cashier', 1, 15000, 19000,
                                   'Handle billing, UPI and card payments, table bookings and phone orders.',
                                   'Comfortable with POS systems and cash handling. Malayalam, English, Hindi.'),
    'Senior Delivery Rider': ('rc_rec_job_rider', 4, 14000, 20000,
                              'Deliver orders across Kochi on our EV scooters with insulated boxes.',
                              'Two-wheeler licence, smartphone, knowledge of Kochi city routes.'),
    'Fleet Logistics Driver': ('rc_rec_job_driver', 1, 18000, 24000,
                               'Drive the catering van for events and the morning market run.',
                               'LMV licence with 3+ years experience. Event-day night shifts.'),
    'Restaurant General Manager': ('rc_rec_job_manager', 1, 70000, 95000,
                                   'Own the P&L of the Marine Drive outlet: people, guests, hygiene and growth.',
                                   '10+ years in restaurant operations, 3 as outlet or general manager.'),
}
NEW_JOBS = [  # xid, name, department name, hires, min, max, description, requirements
    ('rc_rec_job_south_indian_cook', 'South Indian Cook', 'Kitchen & Culinary', 2, 18000, 26000,
     'Cook appam, dosa, puttu, Sadya curries and Malabar biryani for dine-in and catering.',
     '3+ years in a Kerala kitchen. Sadya experience for 300+ guests is a plus.'),
    ('rc_rec_job_kitchen_helper', 'Kitchen Helper', 'Kitchen & Culinary', 4, 12000, 15000,
     'Wash, peel and cut, keep the dish area and stores clean, help the line during rush hours.',
     'No experience needed. Food and accommodation provided.'),
]
SOURCES = ['Website', 'Naukri', 'Indeed', 'Walk-in', 'Employee Referral']
TAGS = [('rc_rec_tag_exp', 'Experienced', 10), ('rc_rec_tag_fresher', 'Fresher', 4), ('rc_rec_tag_malayalam', 'Malayalam', 2),
        ('rc_rec_tag_english', 'Fluent English', 3), ('rc_rec_tag_night', 'Night Shift OK', 5), ('rc_rec_tag_licence', 'Two-wheeler Licence', 6)]

# xid, name, email, phone, job xid, stage name|'refused', source, tags, priority, expected, proposed, days ago, refuse reason, interviewer
APPLICANTS = [
    ('rc_rec_app_01', 'Akhil Raj', 'akhil.raj@example.com', '+91 98950 11201', 'rc_rec_job_line_cook', 'New', 'Naukri', ['rc_rec_tag_exp'], '1', 20000, 0, 1, None, 'admin'),
    ('rc_rec_app_02', 'Divya Krishnan', 'divya.k@example.com', '+91 94470 22302', 'rc_rec_job_barista', 'New', 'Website', ['rc_rec_tag_english'], '2', 24000, 0, 2, None, 'arjun'),
    ('rc_rec_app_03', 'Faisal Ahammed', 'faisal.a@example.com', '+91 97450 33403', 'rc_rec_job_rider', 'New', 'Walk-in', ['rc_rec_tag_licence', 'rc_rec_tag_night'], '0', 16000, 0, 1, None, 'arjun'),
    ('rc_rec_app_04', 'Nimisha Joseph', 'nimisha.j@example.com', '+91 81290 44504', 'rc_rec_job_server', 'New', 'Indeed', ['rc_rec_tag_fresher'], '1', 15000, 0, 3, None, 'admin'),
    ('rc_rec_app_05', 'Sajan Varghese', 'sajan.v@example.com', '+91 90370 55605', 'rc_rec_job_south_indian_cook', 'New', 'Employee Referral', ['rc_rec_tag_exp', 'rc_rec_tag_malayalam'], '2', 24000, 0, 2, None, 'admin'),
    ('rc_rec_app_06', 'Amal Dev', 'amal.dev@example.com', '+91 85470 66706', 'rc_rec_job_kitchen_helper', 'Qualification', 'Walk-in', ['rc_rec_tag_fresher'], '0', 13000, 0, 5, None, 'admin'),
    ('rc_rec_app_07', 'Reshma Nair', 'reshma.n@example.com', '+91 95620 77807', 'rc_rec_job_cashier', 'Qualification', 'Naukri', ['rc_rec_tag_english', 'rc_rec_tag_malayalam'], '1', 17000, 0, 6, None, 'arjun'),
    ('rc_rec_app_08', 'Joel Thomas', 'joel.t@example.com', '+91 70120 88908', 'rc_rec_job_line_cook', 'Qualification', 'Website', ['rc_rec_tag_fresher'], '1', 16000, 0, 7, None, 'admin'),
    ('rc_rec_app_09', 'Shahana Basheer', 'shahana.b@example.com', '+91 96330 99009', 'rc_rec_job_server', 'Qualification', 'Indeed', ['rc_rec_tag_night'], '2', 18000, 0, 4, None, 'arjun'),
    ('rc_rec_app_10', 'Gokul Suresh', 'gokul.s@example.com', '+91 94960 10110', 'rc_rec_job_sous_chef', 'First Interview', 'Naukri', ['rc_rec_tag_exp'], '2', 45000, 0, 9, None, 'admin'),
    ('rc_rec_app_11', 'Anjana Menon', 'anjana.m@example.com', '+91 98460 21211', 'rc_rec_job_barista', 'First Interview', 'Employee Referral', ['rc_rec_tag_exp', 'rc_rec_tag_english'], '3', 27000, 0, 8, None, 'arjun'),
    ('rc_rec_app_12', 'Rijo Paul', 'rijo.p@example.com', '+91 77360 32312', 'rc_rec_job_rider', 'First Interview', 'Walk-in', ['rc_rec_tag_licence'], '1', 17000, 0, 6, None, 'arjun'),
    ('rc_rec_app_13', 'Lakshmi Priya', 'lakshmi.p@example.com', '+91 81130 43413', 'rc_rec_job_south_indian_cook', 'Second Interview', 'Website', ['rc_rec_tag_exp', 'rc_rec_tag_malayalam'], '2', 25000, 0, 12, None, 'admin'),
    ('rc_rec_app_14', 'Nikhil Mohan', 'nikhil.m@example.com', '+91 99610 54514', 'rc_rec_job_manager', 'Second Interview', 'Naukri', ['rc_rec_tag_exp', 'rc_rec_tag_english'], '3', 90000, 0, 14, None, 'admin'),
    ('rc_rec_app_15', 'Hiba Fathima', 'hiba.f@example.com', '+91 86060 65615', 'rc_rec_job_server', 'Second Interview', 'Indeed', ['rc_rec_tag_english'], '1', 19000, 0, 10, None, 'arjun'),
    ('rc_rec_app_16', 'Vipin Das', 'vipin.d@example.com', '+91 97440 76716', 'rc_rec_job_driver', 'Contract Proposal', 'Employee Referral', ['rc_rec_tag_exp', 'rc_rec_tag_night'], '2', 22000, 21000, 16, None, 'arjun'),
    ('rc_rec_app_17', 'Sruthi Ramesh', 'sruthi.r@example.com', '+91 94000 87817', 'rc_rec_job_line_cook', 'Contract Proposal', 'Website', ['rc_rec_tag_exp'], '2', 20000, 19500, 15, None, 'admin'),
    ('rc_rec_app_18', 'Fathima Rasheed', 'fathima.r@example.com', '+91 95390 98918', 'rc_rec_job_barista', 'Contract Signed', 'Employee Referral', ['rc_rec_tag_exp', 'rc_rec_tag_english'], '3', 26000, 25000, 24, None, 'arjun'),
    ('rc_rec_app_19', 'Midhun Babu', 'midhun.b@example.com', '+91 80860 09019', 'rc_rec_job_rider', 'Contract Signed', 'Walk-in', ['rc_rec_tag_licence', 'rc_rec_tag_night'], '1', 17000, 17500, 28, None, 'arjun'),
    ('rc_rec_app_20', 'Arya Sasidharan', 'arya.s@example.com', '+91 73560 10120', 'rc_rec_job_kitchen_helper', 'Contract Signed', 'Walk-in', ['rc_rec_tag_fresher'], '0', 13000, 13000, 21, None, 'admin'),
    ('rc_rec_app_21', 'Rohit Sharma', 'rohit.sharma@example.com', '+91 98110 21221', 'rc_rec_job_head_chef', 'refused', 'Naukri', ['rc_rec_tag_exp'], '1', 120000, 0, 30, 'Refused by applicant: salary', 'admin'),
    ('rc_rec_app_22', 'Neethu George', 'neethu.g@example.com', '+91 94950 32322', 'rc_rec_job_cashier', 'refused', 'Indeed', [], '0', 18000, 0, 26, 'Does not fit the job requirements', 'arjun'),
    ('rc_rec_app_23', 'Abhijith K', 'abhijith.k@example.com', '+91 90610 43423', 'rc_rec_job_server', 'refused', 'Website', ['rc_rec_tag_fresher'], '0', 15000, 0, 19, 'Job already fulfilled', 'arjun'),
    ('rc_rec_app_24', 'Sreejith Unni', 'sreejith.u@example.com', '+91 85900 54524', 'rc_rec_job_rider', 'refused', 'Walk-in', ['rc_rec_tag_licence'], '0', 16000, 0, 22, 'Refused by applicant: job fit', 'arjun'),
    ('rc_rec_app_25', 'Meera Venugopal', 'meera.v@example.com', '+91 96050 65625', 'rc_rec_job_sous_chef', 'Qualification', 'Website', ['rc_rec_tag_exp', 'rc_rec_tag_malayalam'], '2', 42000, 0, 3, None, 'admin'),
    ('rc_rec_app_26', 'Tom Kurian', 'tom.k@example.com', '+91 81380 76726', 'rc_rec_job_south_indian_cook', 'First Interview', 'Walk-in', ['rc_rec_tag_malayalam'], '1', 22000, 0, 5, None, 'admin'),
]
HIRE_AS_EMPLOYEE = 'rc_rec_app_18'  # Fathima Rasheed -> Barista, joins on the 1st of this month


def _load_recruitment(env):
    if 'hr.applicant' not in env:
        return
    Job = env['hr.job'].sudo().with_context(**CTX)
    company = env.company
    address = company.partner_id
    # 1. existing jobs: bind, describe, publish
    jobs = {}
    for name, (xid, hires, smin, smax, desc, req) in JOBS.items():
        job = _ref(env, xid) or Job.search([('name', '=', name)], limit=1)
        if not job:
            continue
        _bind(env, xid, job)
        jobs[xid] = job
        if not job.description:
            vals = {'description': f'<p>{desc}</p>', 'requirements': req, 'no_of_recruitment': hires, 'address_id': address.id}
            if 'salary_min' in job._fields:
                vals.update({'salary_min': smin, 'salary_max': smax, 'payment_interval': 'monthly'})
            job.write(vals)
    for xid, name, dept, hires, smin, smax, desc, req in NEW_JOBS:
        department = env['hr.department'].search([('name', '=', dept)], limit=1)
        vals = {'name': name, 'department_id': department.id, 'no_of_recruitment': hires, 'description': f'<p>{desc}</p>',
                'requirements': req, 'address_id': address.id}
        if 'salary_min' in Job._fields:
            vals.update({'salary_min': smin, 'salary_max': smax, 'payment_interval': 'monthly'})
        # the HR people suite may already have created this job title: reuse it (job names are unique per company)
        existing = _ref(env, xid) or Job.with_context(active_test=False).search(
            [('name', '=', name), ('company_id', 'in', [company.id, False])], limit=1)
        if existing:
            if not _ref(env, xid):
                _bind(env, xid, existing)
            if not existing.description:
                existing.write({k: v for k, v in vals.items() if k != 'name'})
            if 'active' in existing._fields and not existing.active:
                existing.active = True
            jobs[xid] = existing
            continue
        jobs[xid] = _get_or_create(env, xid, 'hr.job', vals)
    for job in jobs.values():
        if 'is_published' in job._fields and not job.is_published:
            job.is_published = True
    # 2. sources and tags
    sources = {}
    for name in SOURCES:
        sources[name] = env['utm.source'].search([('name', '=', name)], limit=1) or _get_or_create(
            env, 'rc_rec_src_' + name.lower().replace(' ', '_').replace('-', '_'), 'utm.source', {'name': name})
    tags = {xid: env['hr.applicant.category'].search([('name', '=', name)], limit=1) or _get_or_create(
        env, xid, 'hr.applicant.category', {'name': name, 'color': color}) for xid, name, color in TAGS}
    stages = {s.name: s for s in env['hr.recruitment.stage'].search([])}
    reasons = {r.name: r for r in env['hr.applicant.refuse.reason'].search([])}
    App = env['hr.applicant'].sudo().with_context(**CTX)
    now = fields.Datetime.now()
    created = env['hr.applicant']
    for (xid, name, email, phone, job_xid, stage_name, source, tag_xids, prio, expected, proposed, days,
         reason, interviewer) in APPLICANTS:
        if _ref(env, xid) or job_xid not in jobs:
            continue
        job = jobs[job_xid]
        stage = stages.get('New') if stage_name == 'refused' else stages.get(stage_name)
        if stage_name == 'refused':
            stage = stages.get('Qualification') or stage
        user = _user(env, interviewer)
        vals = {
            'partner_name': name, 'email_from': email, 'partner_phone': phone, 'job_id': job.id,
            'department_id': job.department_id.id, 'stage_id': stage.id if stage else False,
            'source_id': sources[source].id, 'categ_ids': [Command.set([tags[t].id for t in tag_xids])],
            'priority': prio, 'salary_expected': expected, 'user_id': user.id,
            'interviewer_ids': [Command.set(user.ids)],
            'applicant_notes': f'<p>Applied via {source}. Expected salary ₹{expected:,}/month.</p>',
        }
        if 'user_id' not in App._fields:
            vals.pop('user_id')
            vals['recruiter_id'] = user.id
        if proposed:
            vals['salary_proposed'] = proposed
        app = App.create(vals)
        _bind(env, xid, app)
        created |= app
        open_date = now - timedelta(days=days)
        write = {'date_open': open_date, 'date_last_stage_update': open_date + timedelta(days=min(days, 2))}
        app.write(write)
        env.cr.execute("UPDATE hr_applicant SET create_date = %s WHERE id = %s", (open_date, app.id))
        if stage_name == 'refused':
            app.write({'refuse_reason_id': reasons.get(reason, env['hr.applicant.refuse.reason']).id,
                       'active': False, 'refuse_date': open_date + timedelta(days=4)})
        app.message_post(body=f'Applicant screened by {user.name}: {", ".join(tags[t].name for t in tag_xids) or "no tags"}.',
                         message_type='comment', subtype_xmlid='mail.mt_note')
        # interview meetings for interview stages
        if stage_name in ('First Interview', 'Second Interview') and 'calendar.event' in env:
            start = datetime.combine(fields.Date.today() + timedelta(days=(2 if stage_name == 'First Interview' else 4)), time(5, 30))
            ev_vals = {'name': f'Interview: {name} – {job.name}', 'start': start, 'stop': start + timedelta(minutes=45),
                       'user_id': user.id, 'partner_ids': [Command.set(user.partner_id.ids)],
                       'location': 'Resto Cafe, Marine Drive – Manager cabin',
                       'res_model_id': env['ir.model']._get_id('hr.applicant'), 'res_id': app.id}
            if 'applicant_id' in env['calendar.event']._fields:
                ev_vals['applicant_id'] = app.id
            env['calendar.event'].sudo().with_context(**CTX, no_mail_to_attendees=True).create(ev_vals)
    # 3. one hired applicant becomes an employee (joins on the 1st of the current month)
    hired = _ref(env, HIRE_AS_EMPLOYEE)
    if hired and not hired.employee_id and not _ref(env, 'rc_rec_emp_fathima'):
        emp = _get_or_create(env, 'rc_rec_emp_fathima', 'hr.employee', {
            'name': hired.partner_name, 'job_id': hired.job_id.id, 'job_title': hired.job_id.name,
            'department_id': hired.department_id.id, 'work_email': 'fathima.rasheed@restocafe.example.com',
            'mobile_phone': hired.partner_phone,
        })
        hired.employee_id = emp
    _logger.info("Hudson POS: recruitment demo - %s applicants created", len(created))


# --------------------------------------------------------------------------- payroll
WAGES = {  # employee name -> monthly CTC wage (INR)
    'Suresh Kumar': 85000, 'Rahul Nair': 65000, 'Ananya Sharma': 42000, 'Priya Menon': 28000,
    'Mohammed Bilal': 21000, 'Kevin Joseph': 20000, 'Vishnu Kumar': 19500, 'Sneha Pillai': 18000,
    'Arun Varma': 17500, 'Fathima Rasheed': 25000,
}
DEFAULT_WAGE = 18000
BANKS_INFO = [
    ('Federal Bank', 'FDRL0001450'),
    ('South Indian Bank', 'SIBL0000210'),
    ('State Bank of India', 'SBIN0001234'),
    ('HDFC Bank', 'HDFC0000060')
]


def _main_company(env):
    """The demo payroll company: Resto Cafe Solutions (the main company)."""
    return env.ref('base.main_company', raise_if_not_found=False) or env.company


def _payroll_employees(env):
    """Employees that should be on payroll: active staff of the main company (not Administrator)."""
    return env['hr.employee'].search([('active', '=', True), ('name', '!=', 'Administrator'),
                                      ('company_id', '=', _main_company(env).id)])


def _prepare_employee(env, emp, struct, idx):
    version = emp.version_id if 'version_id' in emp._fields and emp.version_id else \
        env['hr.version'].search([('employee_id', '=', emp.id)], limit=1, order='id desc')
    wage = WAGES.get(emp.name) or (version.wage if version else 0) or DEFAULT_WAGE
    basic = round(wage * 0.50)
    hra = round(wage * 0.20)
    da = round(wage * 0.10)
    standard = round(wage * 0.05)
    lta = round(wage * 0.05)
    fixed = wage - (basic + hra + da + standard + lta)

    if version:
        vals = {
            'wage': wage,
            'basic_salary': basic,
            'hra': hra,
            'da': da,
            'standard_allowance': standard,
            'lta_allowance': lta,
            'fixed_allowance': fixed,
        }
        if not version.contract_date_start:
            joined = date(2026, fields.Date.today().month, 1) if emp == _ref(env, 'rc_rec_emp_fathima') else date(2025, 4, 1)
            vals['contract_date_start'] = joined
        if struct and not version.struct_id:
            vals['struct_id'] = struct.id
        if 'pay_by_attendance' in version._fields and version.pay_by_attendance:
            vals['pay_by_attendance'] = False
        if 'enable_attendance_threshold' in version._fields and version.enable_attendance_threshold:
            vals['enable_attendance_threshold'] = False
        version.sudo().with_context(**CTX).write(vals)

    evals = {
        'hds_in_epf_applicable': True,
        'hds_in_esic_applicable': (wage <= 21000),
        'hds_in_pt_applicable': True,
        'hds_in_lwf_applicable': True,
        'hds_in_tds_applicable': True,
        'hds_in_pan': 'A%sCP%s%04d%s' % ('BCDEFGHJKL'[idx % 10], 'KLMNRSTVWX'[emp.id % 10],
                                         (1000 + emp.id * 37) % 10000, 'ABCDEFGHJK'[(idx + emp.id) % 10]),
        'hds_in_uan': '1012%08d' % (emp.id * 7654321 % 10 ** 8),
        'hds_in_pf_member_id': 'KRKCH0048291000%07d' % emp.id,
        'hds_in_esic_ip_number': '31%08d' % (emp.id * 1357913 % 10 ** 8),
        'hds_in_lwf_number': 'LWFKL%06d' % emp.id,
        'hds_in_aadhaar': '5432%08d' % (emp.id * 8765432 % 10 ** 8),
    }
    emp.sudo().with_context(**CTX).write({k: v for k, v in evals.items() if k in emp._fields})

    # salary bank account
    if emp.work_contact_id:
        bname, bbic = BANKS_INFO[idx % len(BANKS_INFO)]
        PB = env['res.partner.bank'].sudo()
        acc = PB.search([('partner_id', '=', emp.work_contact_id.id)], limit=1)
        bvals = {
            'account_number': '1450%010d' % (emp.id * 97531),
            'partner_id': emp.work_contact_id.id,
            'company_id': emp.company_id.id,
            'bank_name': bname,
            'bank_bic': bbic,
        }
        if not acc:
            acc = PB.create(bvals)
        else:
            acc.write(bvals)
        if 'bank_account_id' in emp._fields and emp.bank_account_id != acc:
            emp.sudo().with_context(**CTX).write({'bank_account_id': acc.id})


def _pay_run(env, xid, name, month_start, validate):
    run = _ref(env, xid)
    if run and run.exists():
        # a run left in draft by an older demo version: validate it now (payment advice needs it)
        if validate and run.slip_ids.filtered(lambda s: s.state not in ('done', 'paid', 'cancel')):
            run.with_context(**CTX).action_compute_all()
            run.with_context(**CTX, skip_duplicate_check=True).action_batch_validate()
            done_slips = run.slip_ids.filtered(lambda s: s.state == 'done')
            if done_slips and hasattr(done_slips, 'action_payslip_paid'):
                done_slips.action_payslip_paid()
        return run
    Run = env['hr.payslip.run'].sudo().with_context(**CTX)
    month_end = month_start + relativedelta(months=1, days=-1)
    run = _bind(env, xid, Run.create({'name': name, 'date_start': month_start, 'date_end': month_end,
                                      'company_id': _main_company(env).id}))
    run.with_context(**CTX).action_generate_payslips()
    payroll_emps = _payroll_employees(env)
    run.slip_ids.filtered(lambda s: s.employee_id not in payroll_emps or (
        s.contract_id and s.contract_id.contract_date_start and s.contract_id.contract_date_start > month_end)).unlink()
    # inputs
    InputType = env['hr.payslip.input.type']
    for emp_name, code, amount, label in (('Arun Varma', 'REIMBURSEMENT', 1250.0, 'Fuel reimbursement – delivery runs'),
                                          ('Vishnu Kumar', 'DEDUCTION', 2000.0, 'Salary advance recovery (1 of 3)')):
        slip = run.slip_ids.filtered(lambda s: s.employee_id.name == emp_name)[:1]
        itype = InputType.search([('code', '=', code)], limit=1)
        if slip and itype and not slip.input_line_ids.filtered(lambda i: i.input_type_id == itype):
            ivals = {'payslip_id': slip.id, 'input_type_id': itype.id, 'amount': amount}
            if 'name' in env['hr.payslip.input']._fields:
                ivals['name'] = label
            env['hr.payslip.input'].sudo().create(ivals)
    run.with_context(**CTX).action_compute_all()
    if validate:
        run.with_context(**CTX, skip_duplicate_check=True).action_batch_validate()
        done_slips = run.slip_ids.filtered(lambda s: s.state == 'done')
        if done_slips and hasattr(done_slips, 'action_payslip_paid'):
            done_slips.action_payslip_paid()
        elif done_slips:
            done_slips.write({'state': 'paid'})
    return run


def _load_payroll(env):
    if 'hr.payslip.run' not in env or 'hr.payroll.structure' not in env:
        return
    struct = env['hr.payroll.structure'].search([('code', '=', 'REGULAR')], limit=1) or \
        env['hr.payroll.structure'].search([], limit=1)
    if not struct:
        return

    # 1. Statutory Configuration - main company (Resto Cafe Solutions) only
    companies = _main_company(env)
    fy = env['tds.financial.year'].search([('is_closed', '=', False)], limit=1, order='start_date desc') if 'tds.financial.year' in env else None
    kerala = env['res.country.state'].search([('code', '=', 'KL')], limit=1)
    india = env['res.country'].search([('code', '=', 'IN')], limit=1)
    for comp in companies:
        cid = comp.id
        if not comp.country_id and india:
            comp.country_id = india.id
        if not comp.state_id and kerala:
            comp.state_id = kerala.id
        cvals = {
            'hds_in_epf_applicable': True,
            'hds_in_epf_employer_id': f'KR/KCH/{cid:05d}91/000',
            'hds_in_eps_applicable': True,
            'hds_in_edli_applicable': True,
            'hds_in_edli_registration_number': f'EDLI/KR/2024/{cid:05d}91',
            'hds_in_enable_statutory_audit': True,
            'hds_in_esic_applicable': True,
            'hds_in_esic_employer_code': f'47000{cid:05d}0000607',
            'hds_in_esic_registration_no': f'ESIC/KR/KCH/{cid:04d}0',
            'hds_in_esic_branch_office': 'Kochi Sub-Regional Office',
            'hds_in_esic_contribution_period_type': 'apr_sep_oct_mar',
            'hds_in_enable_lwf': True,
            'hds_in_lwf_registration_no': f'KL/LWF/EST/2024/{cid:04d}',
            'hds_in_enable_gratuity': True,
            'hds_in_gratuity_registration_no': f'GRAT/KL/ERN/2024/{cid:04d}',
            'hds_in_enable_leave_encashment': True,
            'hds_in_leave_encashment_registration_no': f'LE/POL/2024/{cid:04d}',
            'hds_in_enable_professional_tax': True,
            'hds_in_professional_tax_registration_no': f'PTRC/KL/{cid:05d}0',
            'hds_in_tds_applicable': True,
            'hds_in_tan': f'CHNE{cid:04d}F',
            'hds_in_company_pan': f'AABCR{cid:04d}E',
            'hds_in_deductor_type': 'K',
            'hds_in_tds_responsible_name': 'Suresh Kumar',
            'hds_in_tds_responsible_designation': 'General Manager',
            'hds_in_tds_responsible_email': 'suresh.kumar@restocafe.example.com',
            'hds_in_tds_responsible_mobile': '+91 98470 12345',
            'hds_in_default_tax_regime': 'new',
        }
        if fy:
            cvals['hds_in_default_tax_year'] = fy.id
        cvals = {k: v for k, v in cvals.items() if k in comp._fields}
        try:
            with env.cr.savepoint():
                comp.sudo().with_context(**CTX).write(cvals)
        except Exception as e:  # noqa: BLE001
            # A company the payroll rules refuse a setting for (e.g. LWF needs >= 10 employees in
            # the state; empty sister companies have none): set what is allowed, skip the rest,
            # never let one company roll back the whole payroll demo.
            _logger.info("Hudson POS: payroll settings of company %s set one by one (%s)", comp.name, e)
            for key, value in cvals.items():
                try:
                    with env.cr.savepoint():
                        comp.sudo().with_context(**CTX).write({key: value})
                except Exception:  # noqa: BLE001
                    _logger.info("Hudson POS: payroll setting %s skipped for company %s", key, comp.name)

        if comp.partner_id:
            try:
                with env.cr.savepoint():
                    PB = env['res.partner.bank'].sudo()
                    c_acc = PB.search([('partner_id', '=', comp.partner_id.id)], limit=1)
                    if not c_acc:
                        PB.create({
                            'account_number': f'502000{cid:08d}',
                            'partner_id': comp.partner_id.id,
                            'company_id': comp.id,
                            'bank_name': 'HDFC Bank',
                            'bank_bic': 'HDFC0000060',
                        })
            except Exception as e:  # noqa: BLE001
                _logger.warning("Hudson POS: company bank account for %s skipped: %s", comp.name, e)

    # 2. Employee Details
    employees = _payroll_employees(env)
    for idx, emp in enumerate(employees):
        try:
            with env.cr.savepoint():
                _prepare_employee(env, emp, struct, idx)
        except Exception as e:  # noqa: BLE001
            _logger.warning("Hudson POS: payroll details of employee %s skipped: %s", emp.name, e)

    # 3. Pay Runs & Paid Payment Advice
    this_month = fields.Date.today().replace(day=1)
    last_month = this_month - relativedelta(months=1)
    last_run = _pay_run(env, 'rc_pay_run_last_month', f'{last_month:%B %Y} Payroll – Resto Cafe', last_month, validate=True)
    _pay_run(env, 'rc_pay_run_this_month', f'{this_month:%B %Y} Payroll – Resto Cafe', this_month, validate=False)

    if 'hudson.payroll.payment.advice' in env and last_run:
        try:
            with env.cr.savepoint():
                advice = env['hudson.payroll.payment.advice'].sudo().search([('payslip_run_id', '=', last_run.id)], limit=1)
                if not advice and hasattr(last_run, 'action_generate_payment_advice'):
                    last_run.action_generate_payment_advice()
                    advice = last_run.advice_id
                if advice and advice.state != 'confirmed':
                    advice.action_confirm()
        except Exception as e:  # noqa: BLE001
            _logger.warning("Hudson POS: payroll payment advice skipped: %s", e)

    # 4. Salary Revisions
    if 'hds.in.salary.revision' in env:
        rev_model = env['hds.in.salary.revision'].sudo().with_context(**CTX)
        rahul = env['hr.employee'].search([('name', '=', 'Rahul Nair')], limit=1)
        if rahul and not rev_model.search([('employee_id', '=', rahul.id)], limit=1):
            version = env['hr.version'].search([('employee_id', '=', rahul.id)], limit=1, order='id desc')
            if version:
                rev_model.create({
                    'employee_id': rahul.id,
                    'contract_id': version.id,
                    'effective_date': date(2025, 10, 1),
                    'revision_type': 'promotion',
                    'revision_basis': 'full_wage',
                    'computation_type': 'fixed_amount',
                    'increase_amount': 10000.0,
                    'old_wage': 55000.0,
                    'new_wage': 65000.0,
                    'wage_difference': 10000.0,
                    'old_epf_wage': 15000.0,
                    'new_epf_wage': 15000.0,
                    'old_employee_epf': 1800.0,
                    'new_employee_epf': 1800.0,
                    'old_employer_pf': 1800.0,
                    'new_employer_pf': 1800.0,
                    'old_pt_amount': 208.0,
                    'new_pt_amount': 208.0,
                    'old_lwf_amount': 20.0,
                    'new_lwf_amount': 20.0,
                    'old_employer_cost_monthly': 56820.0,
                    'new_employer_cost_monthly': 66820.0,
                })
        priya = env['hr.employee'].search([('name', '=', 'Priya Menon')], limit=1)
        if priya and not rev_model.search([('employee_id', '=', priya.id)], limit=1):
            version = env['hr.version'].search([('employee_id', '=', priya.id)], limit=1, order='id desc')
            if version:
                rev_model.create({
                    'employee_id': priya.id,
                    'contract_id': version.id,
                    'effective_date': date(2025, 10, 1),
                    'revision_type': 'annual_increment',
                    'revision_basis': 'full_wage',
                    'computation_type': 'percentage',
                    'increase_percentage': 15.0,
                    'old_wage': 24000.0,
                    'new_wage': 28000.0,
                    'wage_difference': 4000.0,
                    'old_epf_wage': 15000.0,
                    'new_epf_wage': 15000.0,
                    'old_employee_epf': 1800.0,
                    'new_employee_epf': 1800.0,
                    'old_employer_pf': 1800.0,
                    'new_employer_pf': 1800.0,
                    'old_pt_amount': 208.0,
                    'new_pt_amount': 208.0,
                    'old_lwf_amount': 20.0,
                    'new_lwf_amount': 20.0,
                    'old_employer_cost_monthly': 25820.0,
                    'new_employer_cost_monthly': 29820.0,
                })

    # 5. Tax Declarations
    if 'tds.employee.declaration' in env and fy:
        tds_decl = env['tds.employee.declaration'].sudo().with_context(**CTX)
        regime_old = env['tds.tax.regime'].search([('code', '=', 'old')], limit=1)
        regime_new = env['tds.tax.regime'].search([('code', '=', 'new')], limit=1)
        suresh = env['hr.employee'].search([('name', '=', 'Suresh Kumar')], limit=1)
        if suresh and not tds_decl.search([('employee_id', '=', suresh.id), ('financial_year_id', '=', fy.id)], limit=1):
            dvals = {
                'employee_id': suresh.id,
                'financial_year_id': fy.id,
                'tax_regime_id': regime_old.id if regime_old else False,
                'decl_80c_lic': 35000.0,
                'decl_80c_ppf': 50000.0,
                'decl_80c_elss': 25000.0,
                'decl_80c_tuition': 40000.0,
                'decl_80ccd1b_nps': 50000.0,
                'decl_80d_self': 25000.0,
                'decl_80d_parents': 30000.0,
                'decl_24b_self_interest': 180000.0,
                'state': 'approved',
            }
            tds_decl.create({k: v for k, v in dvals.items() if k in tds_decl._fields})

        ananya = env['hr.employee'].search([('name', '=', 'Ananya Sharma')], limit=1)
        if ananya and not tds_decl.search([('employee_id', '=', ananya.id), ('financial_year_id', '=', fy.id)], limit=1):
            dvals = {
                'employee_id': ananya.id,
                'financial_year_id': fy.id,
                'tax_regime_id': regime_new.id if regime_new else False,
                'state': 'approved',
            }
            tds_decl.create({k: v for k, v in dvals.items() if k in tds_decl._fields})

    # 6. Final Settlement
    if 'final.settlement' in env:
        FS = env['final.settlement'].sudo().with_context(**CTX)
        arun = env['hr.employee'].search([('name', '=', 'Arun Varma')], limit=1)
        if arun and not FS.search([('employee_id', '=', arun.id)], limit=1):
            lwd = fields.Date.today() - relativedelta(days=20)
            sd = fields.Date.today() - relativedelta(days=15)
            FS.create({
                'employee_id': arun.id,
                'company_id': arun.company_id.id,
                'last_working_day': lwd,
                'settlement_date': sd,
                'exit_reason': 'resignation',
                'state': 'approved',
                'gratuity_gross_amount': 25000.0,
                'gratuity_exemption_amount': 25000.0,
                'leave_encash_gross_amount': 5800.0,
                'line_ids': [
                    (0, 0, {'component_code': 'EARNED_SAL', 'component_name': 'Earned Basic & Allowances', 'line_type': 'earning', 'amount': 11600.0}),
                    (0, 0, {'component_code': 'GRATUITY', 'component_name': 'Gratuity Settlement (Sec 10(10))', 'line_type': 'earning', 'amount': 25000.0}),
                    (0, 0, {'component_code': 'LEAVE_ENCASH', 'component_name': 'Leave Encashment (10 days)', 'line_type': 'earning', 'amount': 5800.0}),
                    (0, 0, {'component_code': 'NOTICE_RECOVERY', 'component_name': 'Notice Period Shortfall Recovery', 'line_type': 'deduction', 'amount': 2500.0}),
                    (0, 0, {'component_code': 'ASSET_CLEARANCE', 'component_name': 'Asset & Uniform Clearance', 'line_type': 'deduction', 'amount': 1000.0}),
                ]
            })

    # 7. Form 138 & TDS Challan
    if 'hds.form.138' in env and fy:
        env['hds.form.138'].sudo()._ensure_quarters(fy, env.company)

    if 'hds.tds.challan' in env and fy:
        TC = env['hds.tds.challan'].sudo().with_context(**CTX)
        challan = TC.search([('company_id', '=', env.company.id), ('date_from', '=', last_month)], limit=1)
        if not challan:
            challan = TC.create({
                'company_id': env.company.id,
                'date_from': last_month,
                'date_to': last_month + relativedelta(months=1, days=-1),
                'paid_date': last_month + relativedelta(months=1, days=7),
                'challan_number': '04821',
                'bsr_code': '0210045',
                'minor_head': '200',
                'payment_mode': 'bank_challan',
                'financial_year_id': fy.id,
            })
            slips = env['hr.payslip'].sudo().search([
                ('company_id', '=', env.company.id),
                ('date_from', '>=', last_month),
                ('date_from', '<=', last_month + relativedelta(months=1, days=-1)),
                ('state', '=', 'paid'),
            ])
            lines = []
            for s in slips:
                tds = s._hds_in_challan_tds_amount() if hasattr(s, '_hds_in_challan_tds_amount') else 0.0
                if tds > 0:
                    lines.append({
                        'challan_id': challan.id,
                        'payslip_id': s.id,
                        'company_id': env.company.id,
                        'employee_id': s.employee_id.id,
                        'pan': s.employee_id.hds_in_pan or 'ABCDE1234F',
                        'paid_date': challan.paid_date,
                        'gross_wage': s.gross_wage or 50000.0,
                        'tds_amount': tds,
                    })
            if not lines and slips:
                for s in slips[:3]:
                    lines.append({
                        'challan_id': challan.id,
                        'payslip_id': s.id,
                        'company_id': env.company.id,
                        'employee_id': s.employee_id.id,
                        'pan': s.employee_id.hds_in_pan or 'ABCDE1234F',
                        'paid_date': challan.paid_date,
                        'gross_wage': s.gross_wage or 50000.0,
                        'tds_amount': 2500.0,
                    })
            if lines:
                env['hds.tds.challan.line'].sudo().create(lines)
            try:
                challan.action_done()
            except Exception:
                challan.write({'state': 'done'})

    # 8. Statutory Audit Records
    if 'hds.in.payroll.audit' in env and last_run:
        Audit = env['hds.in.payroll.audit'].sudo().with_context(**CTX)
        slips = last_run.slip_ids
        existing = Audit.search_count([('payslip_id', 'in', slips.ids)])
        if existing < len(slips):
            audit_vals = []
            for s in slips:
                for mod, rcode, amount in (
                    ('epf', 'EPF', 1800.0),
                    ('esic', 'ESIC', 146.0 if s.employee_id.hds_in_esic_applicable else 0.0),
                    ('pt', 'PT', 208.0),
                    ('lwf', 'LWF', 20.0),
                    ('tds', 'TDS', 2500.0 if s.employee_id.name == 'Suresh Kumar' else (1200.0 if s.employee_id.name == 'Rahul Nair' else 0.0)),
                ):
                    if amount > 0:
                        audit_vals.append({
                            'company_id': s.company_id.id,
                            'employee_id': s.employee_id.id,
                            'payslip_id': s.id,
                            'statutory_module': mod,
                            'rule_code': rcode,
                            'calculation_date': s.date_to or fields.Date.today(),
                            'status': 'success',
                        })
            if audit_vals:
                Audit.create(audit_vals)

    # 9. Headcount Report
    if 'hr.payroll.headcount' in env:
        HC = env['hr.payroll.headcount'].sudo().with_context(**CTX)
        hc = HC.search([('company_id', '=', env.company.id), ('date_from', '=', this_month)], limit=1)
        if not hc:
            hc = HC.create({
                'company_id': env.company.id,
                'date_from': this_month,
                'date_to': this_month + relativedelta(months=1, days=-1),
            })
            if hasattr(hc, 'action_populate'):
                hc.action_populate()

    # 10. India Statutory Reporting Demo Data
    comp = env.company

    # 10.1 EPFO ECR Report
    if 'hds.pf.ecr.wizard' in env:
        PfEcr = env['hds.pf.ecr.wizard'].sudo().with_context(**CTX)
        for rtype in ('epf_report', 'epf_summary'):
            if not PfEcr.search_count([('company_id', '=', comp.id), ('year', '=', 2026), ('month', '=', '10'), ('report_type', '=', rtype)]):
                try:
                    ecr = PfEcr.create({
                        'company_id': comp.id,
                        'year': 2026,
                        'month': '10',
                        'report_type': rtype,
                        'payslip_state': 'all',
                    })
                    ecr._generate_ecr_report_files()
                except Exception as e:
                    _logger.warning("Could not generate demo EPFO ECR %s: %s", rtype, e)

    # 10.2 Professional Tax (PT) Report
    if 'hds.pt.report.wizard' in env:
        PtWiz = env['hds.pt.report.wizard'].sudo().with_context(**CTX)
        for rtype in ('pt_report', 'pt_summary', 'pt_state_summary'):
            if not PtWiz.search_count([('company_id', '=', comp.id), ('year', '=', 2026), ('month', '=', '10'), ('report_type', '=', rtype)]):
                try:
                    pt_rec = PtWiz.create({
                        'company_id': comp.id,
                        'year': 2026,
                        'month': '10',
                        'report_type': rtype,
                        'payslip_state': 'all',
                    })
                    pt_rec.action_generate_xlsx()
                except Exception as e:
                    _logger.warning("Could not generate demo PT %s: %s", rtype, e)

    # 10.3 ESIC Report
    if 'hds.esic.report.wizard' in env:
        EsicWiz = env['hds.esic.report.wizard'].sudo().with_context(**CTX)
        for rtype in ('esic_report', 'esi_summary'):
            if not EsicWiz.search_count([('company_id', '=', comp.id), ('year', '=', 2026), ('month', '=', '10'), ('report_type', '=', rtype)]):
                try:
                    esic_rec = EsicWiz.create({
                        'company_id': comp.id,
                        'year': 2026,
                        'month': '10',
                        'report_type': rtype,
                        'payslip_state': 'all',
                    })
                    esic_rec.action_generate_xlsx()
                except Exception as e:
                    _logger.warning("Could not generate demo ESIC %s: %s", rtype, e)

    # 10.4 Labour Welfare Fund (LWF) Report
    if 'hds.lwf.report.wizard' in env:
        LwfWiz = env['hds.lwf.report.wizard'].sudo().with_context(**CTX)
        periods = [
            (fields.Date.to_date('2026-10-01'), fields.Date.to_date('2026-10-31')),
            (fields.Date.to_date('2026-04-01'), fields.Date.to_date('2026-09-30')),
        ]
        for d_from, d_to in periods:
            if not LwfWiz.search_count([('company_id', '=', comp.id), ('date_from', '=', d_from), ('date_to', '=', d_to)]):
                try:
                    lwf_rec = LwfWiz.create({
                        'company_id': comp.id,
                        'date_from': d_from,
                        'date_to': d_to,
                        'payslip_state': 'all',
                    })
                    lwf_rec.action_export_xlsx()
                except Exception as e:
                    _logger.warning("Could not generate demo LWF: %s", e)

    # 10.5 Gratuity Calculation Report
    if 'hds.gratuity.report.wizard' in env:
        GratWiz = env['hds.gratuity.report.wizard'].sudo().with_context(**CTX)
        if not GratWiz.search_count([('company_id', '=', comp.id)]):
            try:
                emp_recs = env['hr.employee'].sudo().search([('company_id', '=', comp.id)])
                grat_rec = GratWiz.create({
                    'company_id': comp.id,
                    'selection_mode': 'by_employee',
                    'employee_ids': [(6, 0, emp_recs.ids)],
                })
                grat_rec.action_export_xlsx()
            except Exception as e:
                _logger.warning("Could not generate demo Gratuity report: %s", e)

    # 10.6 Salary Statement Report
    if 'hds.salary.statement.report' in env:
        StmtRep = env['hds.salary.statement.report'].sudo().with_context(**CTX)
        if not StmtRep.search_count([('company_id', '=', comp.id), ('year', '=', '2026'), ('month', '=', '10')]):
            try:
                stmt_rec = StmtRep.with_context(skip_line_pdf=True).create({
                    'company_id': comp.id,
                    'year': '2026',
                    'month': '10',
                    'payslip_state': 'all',
                })
                stmt_rec.with_context(skip_line_pdf=True).action_populate()
                stmt_rec.action_export_xlsx()
                stmt_rec.write({'state': 'done'})
            except Exception as e:
                _logger.warning("Could not generate demo Salary Statement report: %s", e)

    # 10.7 Yearly Salary by Employee
    if 'hds.yearly.salary.employee.wizard' in env:
        YearlyWiz = env['hds.yearly.salary.employee.wizard'].sudo().with_context(**CTX)
        if not YearlyWiz.search_count([('company_id', '=', comp.id), ('year', '=', '2026')]):
            try:
                yearly_rec = YearlyWiz.create({
                    'company_id': comp.id,
                    'year': '2026',
                    'payslip_state': 'all',
                })
                yearly_rec.action_print_xlsx()
            except Exception as e:
                _logger.warning("Could not generate demo Yearly Salary report: %s", e)

    # 11. Dashboard Real-Time Demo Data (November 2026 & 6-Month Historical Trends)
    try:
        with env.cr.savepoint():
            _load_payroll_dashboard_realtime_data(env, _main_company(env))
    except Exception as e:  # noqa: BLE001 - never lose the pay runs over the dashboard extras
        _logger.warning("Hudson POS: payroll dashboard demo data skipped: %s", e)


def _load_payroll_dashboard_realtime_data(env, comp):
    """Ensure Indian HR & Payroll dashboard (hds.payroll.dashboard) is fully populated with
    real-time November 2026 metrics, new joiners, exits, pending tax declarations,
    leave encashment requests, and historical 6-month trend visualizer payslips."""
    CTX = {'allowed_company_ids': [comp.id]}
    Employee = env['hr.employee'].sudo().with_context(**CTX)
    Payslip = env['hr.payslip'].sudo().with_context(**CTX)
    PayslipRun = env['hr.payslip.run'].sudo().with_context(**CTX)
    PayslipLine = env['hr.payslip.line'].sudo().with_context(**CTX)
    contract_model = 'hr.version' if 'hr.version' in env else 'hr.contract'
    Contract = env[contract_model].sudo().with_context(**CTX)

    # 1. New Joiners (November 2026)
    faisal = Employee.search([('company_id', '=', comp.id), ('name', 'ilike', 'Faisal Ahmed')], limit=1)
    if faisal and 'first_contract_date' in Employee._fields:
        faisal.write({'first_contract_date': '2026-11-03'})
    gokul = Employee.search([('company_id', '=', comp.id), ('name', 'ilike', 'Gokul Krishna')], limit=1)
    if gokul and 'first_contract_date' in Employee._fields:
        gokul.write({'first_contract_date': '2026-11-10'})

    # 2. Exits (November 2026)
    arun = Employee.search([('company_id', '=', comp.id), ('name', 'ilike', 'Arun Varma')], limit=1)
    if arun and 'hr.employee.departure' in env:
        dep_exists = env['hr.employee.departure'].sudo().search([('employee_id', '=', arun.id)], limit=1)
        if not dep_exists:
            try:
                reason = env['hr.departure.reason'].sudo().search([], limit=1)
                env['hr.employee.departure'].sudo().create({
                    'employee_id': arun.id,
                    'departure_date': '2026-11-05',
                    'departure_reason_id': reason.id if reason else False,
                })
            except Exception as e:
                _logger.warning("Could not register demo departure for Arun Varma: %s", e)

    # 3. Tax Declarations for November 2026
    if 'tds.employee.declaration' in env:
        fy = env['tds.financial.year'].sudo().search([
            ('start_date', '<=', '2026-11-01'),
            ('end_date', '>=', '2026-11-30')
        ], limit=1)
        if fy:
            suresh = Employee.search([('company_id', '=', comp.id), ('name', 'ilike', 'Suresh Kumar')], limit=1)
            if suresh:
                decl = env['tds.employee.declaration'].sudo().with_context(ignore_regime_lock=True).search([
                    ('employee_id', '=', suresh.id),
                    ('financial_year_id', '=', fy.id)
                ], limit=1)
                if not decl:
                    decl = env['tds.employee.declaration'].sudo().with_context(ignore_regime_lock=True).create({
                        'employee_id': suresh.id,
                        'financial_year_id': fy.id,
                        'company_id': comp.id,
                        'regime': 'old',
                        'state': 'proof_submitted',
                        'submission_date': '2026-11-12',
                        'proof_submission_date': '2026-11-15',
                    })
                else:
                    decl.with_context(ignore_regime_lock=True).write({
                        'state': 'proof_submitted',
                        'submission_date': '2026-11-12',
                        'proof_submission_date': '2026-11-15',
                    })

    # 4. Leave Encashment Requests for November 2026
    if 'hds.leave.encashment.request' in env and 'hr.leave.type' in env:
        Req = env['hds.leave.encashment.request'].sudo().with_context(**CTX)
        if not Req.search_count([('company_id', '=', comp.id), ('request_date', '>=', '2026-11-01'), ('request_date', '<=', '2026-11-30')]):
            l_type = env['hr.leave.type'].sudo().search([('company_id', 'in', (False, comp.id))], limit=1)
            emps = Employee.search([('company_id', '=', comp.id)], limit=3)
            states = ['submitted', 'approved', 'paid']
            for i, emp in enumerate(emps):
                st = states[i % len(states)]
                try:
                    Req.create({
                        'employee_id': emp.id,
                        'company_id': comp.id,
                        'request_date': f'2026-11-{10 + i:02d}',
                        'leave_type_id': l_type.id if l_type else False,
                        'days_to_encash': 5.0 + i * 2,
                        'state': st,
                    })
                except Exception as e:
                    _logger.warning("Could not create demo leave encashment: %s", e)

    # 5. November 2026 Payslip Run & Confirmations
    nov_run = PayslipRun.search([
        ('company_id', '=', comp.id),
        ('date_start', '=', '2026-11-01'),
        ('date_end', '=', '2026-11-30')
    ], limit=1)
    rule_map = {r.code: (r.id, r.category_id.id) for r in env['hr.salary.rule'].sudo().search([])}
    def_rule = env['hr.salary.rule'].sudo().search([], limit=1)
    def_r_id, def_c_id = (def_rule.id, def_rule.category_id.id) if def_rule else (False, False)

    if not nov_run:
        nov_run = PayslipRun.create({
            'name': 'November 2026 Payroll – Resto Cafe',
            'company_id': comp.id,
            'date_start': '2026-11-01',
            'date_end': '2026-11-30',
        })
        all_emps = Employee.search([('company_id', '=', comp.id)])
        for emp in all_emps:
            contract = Contract.search([('employee_id', '=', emp.id)], limit=1)
            slip_vals = {
                'name': f"Salary Slip - {emp.name} - November 2026",
                'employee_id': emp.id,
                'payslip_run_id': nov_run.id,
                'company_id': comp.id,
                'date_from': '2026-11-01',
                'date_to': '2026-11-30',
            }
            if contract:
                slip_vals['contract_id'] = contract.id
            slip = Payslip.create(slip_vals)
            try:
                slip.compute_sheet()
            except Exception as e:
                _logger.warning("Compute sheet for demo slip %s: %s", slip.name, e)

        slips = nov_run.slip_ids
        for i, slip in enumerate(slips):
            if i < 15:
                slip.write({'state': 'paid'})
            elif i < 19:
                slip.write({'state': 'done'})
            else:
                slip.write({'state': 'verify'})

        # Add TDS and PT to non-duplicate slips to reflect realistic tax liabilities
        paid_slips = slips.filtered(lambda s: s.state == 'paid' and not getattr(s, 'has_duplicate_payslip', False))
        if paid_slips:
            tds_r_id, tds_c_id = rule_map.get('TDS', (def_r_id, def_c_id))
            pt_r_id, pt_c_id = rule_map.get('PT', (def_r_id, def_c_id))
            ps0 = paid_slips[0]
            if not PayslipLine.search_count([('slip_id', '=', ps0.id), ('code', '=', 'TDS')]):
                PayslipLine.create({
                    'slip_id': ps0.id,
                    'employee_id': ps0.employee_id.id,
                    'contract_id': ps0.contract_id.id if ps0.contract_id else False,
                    'salary_rule_id': tds_r_id,
                    'name': 'Tax Deducted at Source (TDS)',
                    'code': 'TDS',
                    'category_id': tds_c_id,
                    'total': -4500.0,
                    'amount': -4500.0,
                    'rate': 100.0,
                })
            for ps in paid_slips[:2]:
                if not PayslipLine.search_count([('slip_id', '=', ps.id), ('code', '=', 'PT')]):
                    PayslipLine.create({
                        'slip_id': ps.id,
                        'employee_id': ps.employee_id.id,
                        'contract_id': ps.contract_id.id if ps.contract_id else False,
                        'salary_rule_id': pt_r_id,
                        'name': 'Professional Tax',
                        'code': 'PT',
                        'category_id': pt_c_id,
                        'total': -200.0,
                        'amount': -200.0,
                        'rate': 100.0,
                    })

    # 6. Historical 5 Months Payslips (May, Jun, Jul, Aug, Sep 2026) for 6-Month Visualizer
    past_months = [
        ('05', 'May', '2026-05-01', '2026-05-31'),
        ('06', 'June', '2026-06-01', '2026-06-30'),
        ('07', 'July', '2026-07-01', '2026-07-31'),
        ('08', 'August', '2026-08-01', '2026-08-31'),
        ('09', 'September', '2026-09-01', '2026-09-30'),
    ]
    all_emps = Employee.search([('company_id', '=', comp.id)])
    for m_num, m_name, d_start, d_end in past_months:
        if not PayslipRun.search_count([('company_id', '=', comp.id), ('date_start', '=', d_start), ('date_end', '=', d_end)]):
            past_run = PayslipRun.create({
                'name': f"{m_name} 2026 Payroll – Resto Cafe",
                'company_id': comp.id,
                'date_start': d_start,
                'date_end': d_end,
                'state': 'close',
            })
            for emp in all_emps[:18]:
                contract = Contract.search([('employee_id', '=', emp.id)], limit=1)
                wage = float(contract.wage or 30000.0) if contract else 30000.0
                basic = wage * 0.50
                hra = wage * 0.20
                epf_ee = round(min(basic, 15000.0) * 0.12, 2) if getattr(emp, 'hds_in_epf_applicable', True) else 0.0
                epf_er = epf_ee
                esic_ee = round(wage * 0.0075, 2) if getattr(emp, 'hds_in_esic_applicable', False) and wage <= 21000.0 else 0.0
                esic_er = round(wage * 0.0325, 2) if getattr(emp, 'hds_in_esic_applicable', False) and wage <= 21000.0 else 0.0
                net = wage - epf_ee - esic_ee

                slip_vals = {
                    'name': f"Salary Slip - {emp.name} - {m_name} 2026",
                    'employee_id': emp.id,
                    'payslip_run_id': past_run.id,
                    'company_id': comp.id,
                    'date_from': d_start,
                    'date_to': d_end,
                    'state': 'paid',
                }
                if contract:
                    slip_vals['contract_id'] = contract.id
                slip = Payslip.create(slip_vals)

                raw_lines = [
                    ('BASIC', 'Basic Salary', basic),
                    ('HRA', 'House Rent Allowance', hra),
                    ('GROSS', 'Gross Salary', wage),
                    ('EPF', 'Employee EPF', -epf_ee),
                    ('EMPLOYER_EPF', 'Employer EPF', epf_er),
                    ('NET', 'Net Salary', net),
                ]
                if esic_ee > 0:
                    raw_lines.append(('ESIC_EE', 'Employee ESIC', -esic_ee))
                    raw_lines.append(('ESIC_ER', 'Employer ESIC', esic_er))

                lines = []
                for r_code, r_name, r_amt in raw_lines:
                    r_id, c_id = rule_map.get(r_code, (def_r_id, def_c_id))
                    l_dict = {
                        'slip_id': slip.id,
                        'employee_id': emp.id,
                        'salary_rule_id': r_id,
                        'name': r_name,
                        'code': r_code,
                        'category_id': c_id,
                        'total': r_amt,
                        'amount': r_amt,
                        'rate': 100.0,
                    }
                    if contract:
                        l_dict['contract_id'] = contract.id
                    lines.append(l_dict)
                PayslipLine.create(lines)
                if 'hr.payslip.worked.days' in env:
                    env['hr.payslip.worked.days'].sudo().create({
                        'payslip_id': slip.id,
                        'name': 'Normal Working Days',
                        'code': 'WORK100',
                        'number_of_days': 26.0,
                        'number_of_hours': 208.0,
                    })

    # 7. Update Dashboard Singleton
    if 'hds.payroll.dashboard' in env:
        try:
            dash = env.ref('hudson_in_payroll.hds_payroll_dashboard_singleton', raise_if_not_found=False)
            if not dash:
                dash = env['hds.payroll.dashboard'].sudo().search([], limit=1)
            if dash:
                dash.payroll_month_num = '11'
                dash._compute_dashboard_metrics()
                dash._compute_dashboard_html()
        except Exception as e:
            _logger.warning("Could not refresh payroll dashboard singleton: %s", e)


# --------------------------------------------------------------------------- entry point
def _purge_demo_mails(env, last_mail_id):
    """Applicant acknowledgements / interview invitations must never reach the demo e-mail addresses."""
    if last_mail_id is None or 'mail.mail' not in env.registry:
        return
    mails = env['mail.mail'].sudo().search([('id', '>', last_mail_id), ('state', 'in', ('outgoing', 'exception')),
                                            ('model', 'in', ('hr.applicant', 'calendar.event', 'hr.payslip', 'hr.payslip.run'))])
    mails.unlink()


def load_recruitment_payroll_suite_demo_data(env):
    last_mail_id = None
    if 'mail.mail' in env.registry:
        env.cr.execute("SELECT COALESCE(MAX(id), 0) FROM mail_mail")
        last_mail_id = env.cr.fetchone()[0]
    for name, step in (('recruitment', _load_recruitment), ('payroll', _load_payroll),
                       ('mail cleanup', lambda e: _purge_demo_mails(e, last_mail_id))):
        try:
            with env.cr.savepoint():
                step(env)
        except Exception as e:
            _logger.exception("Hudson POS: %s demo data failed: %s", name, e)
    _logger.info("Hudson POS: Resto Cafe Recruitment & Payroll demo data loaded.")
