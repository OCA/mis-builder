# Copyright 2014 ACSONE SA/NV (<http://acsone.eu>)
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl.html).

import datetime
import time

import odoo.tests.common as common
from odoo import Command, fields
from odoo.exceptions import UserError
from odoo.tools.safe_eval import safe_eval

from ..models import aep
from ..models.accounting_none import AccountingNone
from ..models.aep import AccountingExpressionProcessor as AEP
from ..models.aep import _is_domain
from .common import load_doctests

load_tests = load_doctests(aep)


class TestAEP(common.TransactionCase):
    def setUp(self):
        super().setUp()
        self.res_company = self.env["res.company"]
        self.account_model = self.env["account.account"]
        self.move_model = self.env["account.move"]
        self.journal_model = self.env["account.journal"]
        self.curr_year = datetime.date.today().year
        self.prev_year = self.curr_year - 1
        # create company
        self.company = self.res_company.create(
            {
                "name": "AEP Company",
                "country_id": (
                    self.env["res.country"].search([("code", "=", "US")], limit=1).id
                ),
            }
        )
        self.company.currency_id = self.env["res.currency"].create(
            [
                {
                    "name": "Currency AEP Test",
                    "symbol": "CAT",
                    "rate_ids": [
                        Command.create({"name": "2010-10-10", "rate": 1}),
                    ],
                }
            ]
        )
        # create receivable bs account
        self.account_ar = self.account_model.create(
            {
                "company_ids": self.company.ids,
                "code": "400AR",
                "name": "Receivable",
                "account_type": "asset_receivable",
                "reconcile": True,
            }
        )
        # create income pl account
        self.account_in = self.account_model.create(
            {
                "company_ids": self.company.ids,
                "code": "700IN",
                "name": "Income",
                "account_type": "income",
            }
        )
        self.account_in_no_data = self.account_model.create(
            {
                "company_ids": self.company.ids,
                "code": "700INNODATA",
                "name": "Income (no data)",
                "account_type": "income",
            }
        )
        # create journal
        self.journal = self.journal_model.create(
            {
                "company_id": self.company.id,
                "name": "Sale journal",
                "code": "VEN",
                "type": "sale",
            }
        )
        # create move in December last year
        self._create_move(
            date=datetime.date(self.prev_year, 12, 1),
            amount=100,
            debit_acc=self.account_ar,
            credit_acc=self.account_in,
        )
        # create move in January this year
        self._create_move(
            date=datetime.date(self.curr_year, 1, 1),
            amount=300,
            debit_acc=self.account_ar,
            credit_acc=self.account_in,
            credit_quantity=3,
        )
        # create move in March this year
        self._create_move(
            date=datetime.date(self.curr_year, 3, 1),
            amount=500,
            debit_acc=self.account_ar,
            credit_acc=self.account_in,
        )
        # create the AEP, and prepare the expressions we'll need
        self.aep = AEP(self.company)
        self.aep.parse_expr("bali[]")
        self.aep.parse_expr("bale[]")
        self.aep.parse_expr("balp[]")
        self.aep.parse_expr("balu[]")
        self.aep.parse_expr("bali[700IN]")
        self.aep.parse_expr("bale[700IN]")
        self.aep.parse_expr("balp[700IN]")
        self.aep.parse_expr("balp[700NA]")  # account that does not exist
        self.aep.parse_expr("bali[400AR]")
        self.aep.parse_expr("bale[400AR]")
        self.aep.parse_expr("balp[400AR]")
        self.aep.parse_expr("debp[400A%]")
        self.aep.parse_expr("crdp[700I%]")
        self.aep.parse_expr("bali[400%]")
        self.aep.parse_expr("bale[700%]")
        self.aep.parse_expr("balp[700I%]")
        self.aep.parse_expr("fldp.quantity[700%]")
        self.aep.parse_expr("balp[][('account_id.code', '=', '400AR')]")
        self.aep.parse_expr(
            "balp[][('account_id.account_type', '=', 'asset_receivable')]"
        )
        self.aep.parse_expr("balp[('account_type', '=', 'asset_receivable')]")
        self.aep.parse_expr(
            "balp['&', "
            "     ('account_type', '=', "
            "      'asset_receivable'), "
            "     ('code', '=', '400AR')]"
        )
        self.aep.parse_expr("bal_700IN")  # deprecated
        self.aep.parse_expr("bals[700IN]")  # deprecated

    def _create_move(
        self,
        date,
        amount,
        debit_acc,
        credit_acc,
        post=True,
        credit_quantity=0,
        partner=None,
    ):
        move = self.move_model.create(
            {
                "journal_id": self.journal.id,
                "date": fields.Date.to_string(date),
                "line_ids": [
                    (
                        0,
                        0,
                        {
                            "name": "/",
                            "debit": amount,
                            "account_id": debit_acc.id,
                            "partner_id": partner.id if partner else False,
                        },
                    ),
                    (
                        0,
                        0,
                        {
                            "name": "/",
                            "credit": amount,
                            "account_id": credit_acc.id,
                            "quantity": credit_quantity,
                            "partner_id": partner.id if partner else False,
                        },
                    ),
                ],
            }
        )
        if post:
            move._post()
        return move

    def _do_queries(self, date_from, date_to):
        self.aep.do_queries(
            date_from=fields.Date.to_string(date_from),
            date_to=fields.Date.to_string(date_to),
        )

    def _eval(self, expr):
        eval_dict = {"AccountingNone": AccountingNone}
        return safe_eval(self.aep.replace_expr(expr), eval_dict)

    def _eval_by_account_id(self, expr):
        res = {}
        eval_dict = {"AccountingNone": AccountingNone}
        for account_id, replaced_exprs in self.aep.replace_exprs_by_account_id([expr]):
            res[account_id] = safe_eval(replaced_exprs[0], eval_dict)
        return res

    def test_sanity_check(self):
        self.assertEqual(self.company.fiscalyear_last_day, 31)
        self.assertEqual(self.company.fiscalyear_last_month, "12")

    def test_signed_balance_by_partner(self):
        account = self.account_ar.copy({"code": "400PART"})
        partner_a, partner_b = self.env["res.partner"].create(
            [{"name": "Partner A"}, {"name": "Partner B"}]
        )
        contact = self.env["res.partner"].create(
            {"name": "Contact", "parent_id": partner_a.id}
        )
        prior_year = datetime.date(self.prev_year, 12, 31)
        date_from = datetime.date(self.curr_year, 1, 1)
        date_to = datetime.date(self.curr_year, 3, 31)
        for date, amount, partner, post in (
            (prior_year, 120, partner_a, True),
            (date_from, -20, contact, True),
            (date_from, -40, partner_b, True),
            (date_from, 15, False, True),
            (date_from, 200, partner_a, False),
            (date_to + datetime.timedelta(days=1), -10, partner_b, True),
        ):
            debit, credit = (
                (account, self.account_in) if amount > 0 else (self.account_in, account)
            )
            self._create_move(
                date, abs(amount), debit, credit, post=post, partner=partner
            )

        expectations = {
            "pbale[400PART]": 75,
            "pbale.partner_id[400PART]": 115,
            "nbale.partner_id[400PART]": -40,
        }
        for expr in expectations:
            self.aep.parse_expr(expr)
        self.aep.done_parsing()
        self.aep.do_queries(date_from, date_to, [("parent_state", "=", "posted")])
        for expr, value in expectations.items():
            self.assertEqual(self._eval(expr), value, expr)
            self.assertEqual(self._eval_by_account_id(expr), {account.id: value}, expr)
        with self.assertRaisesRegex(UserError, "only supported for ending balances"):
            AEP(self.company).parse_expr("pbalp.partner_id[400PART]")

        # Exercise the report drilldown with the selected period and target moves.
        report = self.env["mis.report"].create({"name": "Partner balance test"})
        kpi = self.env["mis.report.kpi"].create(
            {
                "report_id": report.id,
                "name": "receivables",
                "description": "Receivables",
                "expression": "pbale.partner_id[400PART]",
                "auto_expand_accounts": True,
            }
        )
        instance = self.env["mis.report.instance"].create(
            {
                "name": report.name,
                "report_id": report.id,
                "company_id": self.company.id,
                "target_move": "posted",
                "period_ids": [
                    Command.create(
                        {
                            "name": "Q1",
                            "mode": "fix",
                            "manual_date_from": date_from,
                            "manual_date_to": date_to,
                        }
                    )
                ],
            }
        )
        rows = list(instance._compute_matrix().iter_rows())
        self.assertEqual([next(row.iter_cells()).val for row in rows], [115, 115])
        for expr, partner, value in (
            ("pbale.partner_id[400PART]", partner_a | contact, 115),
            ("nbale.partner_id[400PART]", partner_b, -40),
        ):
            action = instance.drilldown(
                {
                    "period_id": instance.period_ids.id,
                    "kpi_id": kpi.id,
                    "expr": expr,
                    "account_id": account.id,
                }
            )
            lines = self.env["account.move.line"].search(action["domain"])
            self.assertEqual(lines.partner_id, partner)
            self.assertEqual(sum(lines.mapped("balance")), value)
        # The income account has a credit balance.
        action = instance.drilldown(
            {"period_id": instance.period_ids.id, "kpi_id": kpi.id, "expr": "pbale[]"}
        )
        lines = self.env["account.move.line"].search(action["domain"])
        self.assertEqual(lines.account_id, self.account_ar | account)
        self.assertEqual(sum(lines.mapped("balance")), 900 + 75)

    def test_partner_balances_settled_by_contacts(self):
        account = self.account_ar.copy({"code": "400CONT"})
        partner = self.env["res.partner"].create({"name": "Partner"})
        contacts = self.env["res.partner"].create(
            [{"name": f"Contact {i}", "parent_id": partner.id} for i in range(2)]
        )
        date = datetime.date(self.curr_year, 3, 31)
        self._create_move(date, 0.3, account, self.account_in, partner=partner)
        self._create_move(date, 0.1, self.account_in, account, partner=contacts[0])
        self._create_move(date, 0.2, self.account_in, account, partner=contacts[1])
        # The balances do not depend on the access of the user to the partners.
        (partner | contacts).company_id = self.res_company.create({"name": "Other"})
        user = self.env["res.users"].create(
            {
                "name": "AEP User",
                "login": "aep_user",
                "groups_id": [Command.link(self.ref("account.group_account_user"))],
                "company_id": self.company.id,
                "company_ids": [Command.set(self.company.ids)],
            }
        )
        self.aep = AEP(self.company.with_user(user))
        exprs = ("pbale.partner_id[400CONT]", "nbale.partner_id[400CONT]")
        for expr in exprs:
            self.aep.parse_expr(expr)
        self.aep.done_parsing()
        self._do_queries(date, date)
        for expr in exprs:
            self.assertIs(self._eval(expr), AccountingNone, expr)

    def test_partner_balances_on_shared_account(self):
        branch, other = self.res_company.create(
            [
                {"name": "Branch", "parent_id": self.company.id},
                {"name": "Other", "currency_id": self.company.currency_id.id},
            ]
        )
        account = self.account_ar.copy({"code": "400SHARE"})
        for shared, code in ((account, "400SHARE"), (self.account_in, "700IN")):
            shared.with_company(other).code = code
            shared.company_ids |= other
        partner = self.env["res.partner"].create({"name": "Partner"})
        date = datetime.date(self.curr_year, 3, 31)
        moves = self._create_move(date, 100, account, self.account_in, partner=partner)
        moves |= self._create_move(date, 30, self.account_in, account, partner=partner)
        moves[1].company_id = branch
        self.journal = self.journal_model.create(
            {"name": "Other", "code": "O", "type": "general", "company_id": other.id}
        )
        moves |= self._create_move(date, 40, self.account_in, account, partner=partner)

        self.aep = AEP(self.company | branch | other)
        expected = {
            "pbale.partner_id[400SHARE]": (70, moves[:2]),
            "nbale.partner_id[400SHARE]": (-40, moves[2]),
        }
        for expr in expected:
            self.aep.parse_expr(expr)
        self.aep.done_parsing()
        self._do_queries(date, date)
        for expr, (value, expected_moves) in expected.items():
            self.assertEqual(self._eval(expr), value, expr)
            self.assertEqual(self._eval_by_account_id(expr), {account.id: value}, expr)
            domain = self.aep.get_aml_domain_for_expr(expr, date, date)
            lines = self.env["account.move.line"].search(domain)
            self.assertEqual(lines.move_id, expected_moves, expr)

    def test_partner_balances_keep_fractional_amounts_after_conversion(self):
        account = self.account_ar.copy({"code": "400SMALL"})
        currency = self.env.ref("base.EUR")
        date_to = datetime.date(self.curr_year, 3, 31)
        self.env["res.currency.rate"].create(
            [
                {
                    "currency_id": rate_currency.id,
                    "company_id": self.company.id,
                    "name": date_to,
                    "rate": rate,
                }
                for rate_currency, rate in (
                    (self.company.currency_id, 2.5),
                    (currency, 1),
                )
            ]
        )
        partners = self.env["res.partner"].create(
            [{"name": f"Partner {index}"} for index in range(4)]
        )
        for partner in partners[:2]:
            self._create_move(date_to, 0.01, account, self.account_in, partner=partner)
        for partner in partners[2:]:
            self._create_move(date_to, 0.01, self.account_in, account, partner=partner)

        self.aep = AEP(self.company.with_company(self.company), currency)
        expected = {
            "pbale.partner_id[400SMALL]": 0.008,
            "nbale.partner_id[400SMALL]": -0.008,
        }
        for expr in expected:
            self.aep.parse_expr(expr)
        self.aep.done_parsing()
        self._do_queries(date_to, date_to)
        for expr, value in expected.items():
            self.assertAlmostEqual(self._eval(expr), value, msg=expr)

    def test_parse_expr_error_handling(self):
        aep = AEP(self.company)
        with self.assertRaises(UserError) as cm:
            aep.parse_expr("fldi.quantity[700%]")
        self.assertIn(
            "`fld` can only be used with mode `p` (variation)", str(cm.exception)
        )
        with self.assertRaises(UserError) as cm:
            aep.parse_expr("fldp[700%]")
        self.assertIn("`fld` must have a field name", str(cm.exception))
        with self.assertRaises(UserError) as cm:
            aep.parse_expr("balp.quantity[700%]")
        self.assertIn("`bal` cannot have a field name", str(cm.exception))

    def test_aep_basic(self):
        self.aep.done_parsing()
        # let's query for december
        self._do_queries(
            datetime.date(self.prev_year, 12, 1), datetime.date(self.prev_year, 12, 31)
        )
        # initial balance must be None
        self.assertIs(self._eval("bali[400AR]"), AccountingNone)
        self.assertIs(self._eval("bali[700IN]"), AccountingNone)
        # check variation
        self.assertEqual(self._eval("balp[400AR]"), 100)
        self.assertEqual(self._eval("balp[][('account_id.code', '=', '400AR')]"), 100)
        self.assertEqual(
            self._eval("balp[][('account_id.account_type', '=', 'asset_receivable')]"),
            100,
        )
        self.assertEqual(
            self._eval("balp[('account_type', '=', 'asset_receivable')]"),
            100,
        )
        self.assertEqual(
            self._eval(
                "balp['&', "
                "     ('account_type', '=', "
                "      'asset_receivable'), "
                "     ('code', '=', '400AR')]"
            ),
            100,
        )
        self.assertEqual(self._eval("balp[700IN]"), -100)
        # check ending balance
        self.assertEqual(self._eval("bale[400AR]"), 100)
        self.assertEqual(self._eval("bale[700IN]"), -100)

        # let's query for January
        self._do_queries(
            datetime.date(self.curr_year, 1, 1), datetime.date(self.curr_year, 1, 31)
        )
        # initial balance is None for income account (it's not carried over)
        self.assertEqual(self._eval("bali[400AR]"), 100)
        self.assertIs(self._eval("bali[700IN]"), AccountingNone)
        # check variation
        self.assertEqual(self._eval("balp[400AR]"), 300)
        self.assertEqual(self._eval("balp[700IN]"), -300)
        # check ending balance
        self.assertEqual(self._eval("bale[400AR]"), 400)
        self.assertEqual(self._eval("bale[700IN]"), -300)
        # check result for non existing account
        self.assertIs(self._eval("bale[700NA]"), AccountingNone)
        # check fldp.quantity
        self.assertEqual(self._eval("fldp.quantity[700%]"), 3)

        # let's query for March
        self._do_queries(
            datetime.date(self.curr_year, 3, 1), datetime.date(self.curr_year, 3, 31)
        )
        # initial balance is the ending balance fo January
        self.assertEqual(self._eval("bali[400AR]"), 400)
        self.assertEqual(self._eval("bali[700IN]"), -300)
        self.assertEqual(self._eval("pbali[400AR]"), 400)
        self.assertEqual(self._eval("nbali[400AR]"), 0)
        self.assertEqual(self._eval("nbali[700IN]"), -300)
        self.assertEqual(self._eval("pbali[700IN]"), 0)
        # check variation
        self.assertEqual(self._eval("balp[400AR]"), 500)
        self.assertEqual(self._eval("balp[700IN]"), -500)
        self.assertEqual(self._eval("nbalp[400AR]"), 0)
        self.assertEqual(self._eval("pbalp[400AR]"), 500)
        self.assertEqual(self._eval("nbalp[700IN]"), -500)
        self.assertEqual(self._eval("pbalp[700IN]"), 0)
        # check ending balance
        self.assertEqual(self._eval("bale[400AR]"), 900)
        self.assertEqual(self._eval("nbale[400AR]"), 0)
        self.assertEqual(self._eval("pbale[400AR]"), 900)
        self.assertEqual(self._eval("bale[700IN]"), -800)
        self.assertEqual(self._eval("nbale[700IN]"), -800)
        self.assertEqual(self._eval("pbale[700IN]"), 0)
        # check some variant expressions, for coverage
        self.assertEqual(self._eval("crdp[700I%]"), 500)
        self.assertEqual(self._eval("debp[400A%]"), 500)
        self.assertEqual(self._eval("bal_700IN"), -500)
        self.assertEqual(self._eval("bals[700IN]"), -800)
        # check fldp.quantity
        self.assertEqual(self._eval("fldp.quantity[700%]"), 0)

        # unallocated p&l from previous year
        self.assertEqual(self._eval("balu[]"), -100)
        # TODO allocate profits, and then...

        # let's query for December where there is no data
        self._do_queries(
            datetime.date(self.curr_year, 12, 1), datetime.date(self.curr_year, 12, 31)
        )
        self.assertIs(self._eval("balp[700IN]"), AccountingNone)

    def test_aep_by_account(self):
        self.aep.done_parsing()
        self._do_queries(
            datetime.date(self.curr_year, 3, 1), datetime.date(self.curr_year, 3, 31)
        )
        variation = self._eval_by_account_id("balp[]")
        self.assertEqual(variation, {self.account_ar.id: 500, self.account_in.id: -500})
        variation = self._eval_by_account_id("pbalp[]")
        self.assertEqual(
            variation, {self.account_ar.id: 500, self.account_in.id: AccountingNone}
        )
        variation = self._eval_by_account_id("nbalp[]")
        self.assertEqual(
            variation, {self.account_ar.id: AccountingNone, self.account_in.id: -500}
        )
        variation = self._eval_by_account_id("balp[700IN]")
        self.assertEqual(variation, {self.account_in.id: -500})
        variation = self._eval_by_account_id("crdp[700IN] - debp[400AR]")
        self.assertEqual(variation, {self.account_ar.id: -500, self.account_in.id: 500})
        end = self._eval_by_account_id("bale[]")
        self.assertEqual(end, {self.account_ar.id: 900, self.account_in.id: -800})

    def test_aep_by_account_no_data(self):
        """Test that accounts with no data are not returned."""
        self.aep.done_parsing()
        self._do_queries(
            datetime.date(self.curr_year, 3, 1), datetime.date(self.curr_year, 3, 31)
        )
        variation = self._eval("balp[700I%]")
        self.assertEqual(variation, -500)
        variation_by_account = self._eval_by_account_id("balp[700I%]")
        self.assertEqual(variation_by_account, {self.account_in.id: -500})

    def test_aep_convenience_methods(self):
        initial = AEP.get_balances_initial(self.company, time.strftime("%Y") + "-03-01")
        self.assertEqual(
            initial, {self.account_ar.id: (400, 0), self.account_in.id: (0, 300)}
        )
        variation = AEP.get_balances_variation(
            self.company,
            time.strftime("%Y") + "-03-01",
            time.strftime("%Y") + "-03-31",
        )
        self.assertEqual(
            variation, {self.account_ar.id: (500, 0), self.account_in.id: (0, 500)}
        )
        end = AEP.get_balances_end(self.company, time.strftime("%Y") + "-03-31")
        self.assertEqual(
            end, {self.account_ar.id: (900, 0), self.account_in.id: (0, 800)}
        )
        unallocated = AEP.get_unallocated_pl(
            self.company, time.strftime("%Y") + "-03-15"
        )
        self.assertEqual(unallocated, (0, 100))

    def test_float_is_zero(self):
        dp = self.company.currency_id.decimal_places
        self.assertEqual(dp, 2)
        # make initial balance at Jan 1st equal to 0.01
        self._create_move(
            date=datetime.date(self.prev_year, 12, 1),
            amount=100.01,
            debit_acc=self.account_in,
            credit_acc=self.account_ar,
        )
        initial = AEP.get_balances_initial(self.company, time.strftime("%Y") + "-01-01")
        self.assertEqual(initial, {self.account_ar.id: (100.00, 100.01)})
        # make initial balance at Jan 1st equal to 0.001
        self._create_move(
            date=datetime.date(self.prev_year, 12, 1),
            amount=0.009,
            debit_acc=self.account_ar,
            credit_acc=self.account_in,
        )
        initial = AEP.get_balances_initial(self.company, time.strftime("%Y") + "-01-01")
        # epsilon initial balances is reported as empty
        self.assertEqual(initial, {})

    def test_get_account_ids_for_expr(self):
        self.aep.done_parsing()
        expr = "balp[700IN]"
        account_ids = self.aep.get_account_ids_for_expr(expr)
        self.assertEqual(account_ids, {self.account_in.id})
        expr = "balp[700%]"
        account_ids = self.aep.get_account_ids_for_expr(expr)
        self.assertEqual(account_ids, {self.account_in.id, self.account_in_no_data.id})
        expr = "bali[400%], bale[700%]"  # subkpis combined expression
        account_ids = self.aep.get_account_ids_for_expr(expr)
        self.assertEqual(
            account_ids,
            {self.account_in.id, self.account_ar.id, self.account_in_no_data.id},
        )

    def test_get_aml_domain_for_expr(self):
        self.aep.done_parsing()
        expr = "balp[700IN]"
        domain = self.aep.get_aml_domain_for_expr(expr, "2017-01-01", "2017-03-31")
        self.assertEqual(
            domain,
            [
                ("account_id", "in", (self.account_in.id,)),
                "&",
                ("date", ">=", "2017-01-01"),
                ("date", "<=", "2017-03-31"),
            ],
        )
        expr = "debi[700IN] - crdi[400AR]"
        domain = self.aep.get_aml_domain_for_expr(expr, "2017-02-01", "2017-03-31")
        self.assertEqual(
            domain,
            [
                "|",
                # debi[700IN]
                "&",
                ("account_id", "in", (self.account_in.id,)),
                ("debit", "<>", 0.0),
                # crdi[400AR]
                "&",
                ("account_id", "in", (self.account_ar.id,)),
                ("credit", "<>", 0.0),
                "&",
                # for P&L accounts, only after fy start
                "|",
                ("date", ">=", "2017-01-01"),
                ("account_id.include_initial_balance", "=", True),
                # everything must be before from_date for initial balance
                ("date", "<", "2017-02-01"),
            ],
        )

    def test_is_domain(self):
        self.assertTrue(_is_domain("('a', '=' 1)"))
        self.assertTrue(_is_domain("'&', ('a', '=' 1), ('b', '=', 1)"))
        self.assertTrue(_is_domain("'|', ('a', '=' 1), ('b', '=', 1)"))
        self.assertTrue(_is_domain("'!', ('a', '=' 1), ('b', '=', 1)"))
        self.assertTrue(_is_domain("\"&\", ('a', '=' 1), ('b', '=', 1)"))
        self.assertTrue(_is_domain("\"|\", ('a', '=' 1), ('b', '=', 1)"))
        self.assertTrue(_is_domain("\"!\", ('a', '=' 1), ('b', '=', 1)"))
        self.assertFalse(_is_domain("123%"))
        self.assertFalse(_is_domain("123%,456"))
        self.assertFalse(_is_domain(""))

    def test_inactive_tax(self):
        expr = 'balp[][("tax_ids.name", "=", "test tax")]'
        self.aep.parse_expr(expr)
        self.aep.done_parsing()

        tax_group = self.env["account.tax.group"].create(dict(name="test tax group"))

        tax = self.env["account.tax"].create(
            dict(
                name="test tax",
                active=True,
                amount=0,
                company_id=self.company.id,
                tax_group_id=tax_group.id,
            )
        )
        move = self._create_move(
            date=datetime.date(self.prev_year, 12, 1),
            amount=100,
            debit_acc=self.account_ar,
            credit_acc=self.account_in,
            post=False,
        )
        for ml in move.line_ids:
            if ml.credit:
                ml.write(dict(tax_ids=[(6, 0, [tax.id])]))
        tax.active = False
        move._post()
        # let's query for december 1st
        self._do_queries(
            datetime.date(self.prev_year, 12, 1), datetime.date(self.prev_year, 12, 1)
        )
        # let's see if there was a match
        self.assertEqual(self._eval(expr), -100)

    def test_invalid_field(self):
        expr = 'balp[][("invalid_field", "=", "...")]'
        self.aep.parse_expr(expr)
        self.aep.done_parsing()
        with self.assertRaises(UserError) as cm:
            self._do_queries(
                datetime.date(self.prev_year, 12, 1),
                datetime.date(self.prev_year, 12, 1),
            )
        assert "Error while querying move line source" in str(cm.exception)

    def test_aep_branch(self):
        # create branch
        self.branch = self.res_company.create(
            {
                "name": "AEP Branch",
                "parent_id": self.company.id,
            }
        )
        # create branch move in March this year
        branch_move = self._create_move(
            date=datetime.date(self.curr_year, 3, 1),
            amount=50,
            debit_acc=self.account_ar,
            credit_acc=self.account_in,
        )
        branch_move.company_id = self.branch
        self.aep = AEP(self.company | self.branch)
        self.aep.parse_expr("balp[]")
        self.aep.parse_expr("bale[]")
        self.aep.parse_expr("bali[]")
        self.aep.done_parsing()
        # test variation and ending balance
        self._do_queries(
            datetime.date(self.curr_year, 3, 1), datetime.date(self.curr_year, 3, 31)
        )
        variation = self._eval_by_account_id("balp[]")
        self.assertEqual(variation, {self.account_ar.id: 550, self.account_in.id: -550})
        ending = self._eval_by_account_id("bale[]")
        self.assertEqual(ending, {self.account_ar.id: 950, self.account_in.id: -850})
        # initial balance at beginning of the next period is the ending balance
        # of previous period
        self._do_queries(
            datetime.date(self.curr_year, 4, 1), datetime.date(self.curr_year, 4, 30)
        )
        initial = self._eval_by_account_id("bali[]")
        self.assertEqual(initial, {self.account_ar.id: 950, self.account_in.id: -850})

    def test_company_rates(self):
        currency_test = self.env["res.currency"].create(
            [
                {
                    "name": "BBB",
                    "symbol": "BBB",
                    "rate_ids": [
                        Command.create({"name": "2010-10-10", "rate": 1}),
                        Command.create({"name": "2011-11-11", "rate": 2}),
                    ],
                }
            ]
        )

        self.aep.currency = currency_test
        self.aep.companies = self.company

        rate = self.aep._get_company_rates(datetime.date(2010, 12, 12))
        rate2 = self.aep._get_company_rates(datetime.date(2011, 12, 12))

        self.assertEqual(rate[self.company.id][0], 1.0)
        self.assertEqual(rate2[self.company.id][0], 2.0)
