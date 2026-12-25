# Copyright 2014 ACSONE SA/NV (<http://acsone.eu>)
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl.html).

import logging
import re
from collections import defaultdict

from odoo import fields
from odoo.exceptions import UserError
from odoo.models import expression
from odoo.tools.float_utils import float_is_zero
from odoo.tools.safe_eval import datetime, dateutil, safe_eval, time

from .accounting_none import AccountingNone

_logger = logging.getLogger(__name__)

_DOMAIN_START_RE = re.compile(r"\(|(['\"])[!&|]\1")


def _is_domain(s):
    """Test if a string looks like an Odoo domain"""
    return _DOMAIN_START_RE.match(s)


class Accumulator:
    """A simple class to accumulate debit, credit and custom field values.

    >>> acc1 = Accumulator(["f1", "f2"])
    >>> acc1.debit
    AccountingNone
    >>> acc1.credit
    AccountingNone
    >>> acc1.custom_fields
    {'f1': AccountingNone, 'f2': AccountingNone}
    >>> acc1.add_debit_credit(10, 20)
    >>> acc1.debit, acc1.credit
    (10, 20)
    >>> acc1.add_custom_field("f1", 10)
    >>> acc1.custom_fields
    {'f1': 10, 'f2': AccountingNone}
    >>> acc2 = Accumulator(["f1", "f2"])
    >>> acc2.add_debit_credit(21, 31)
    >>> acc2.add_custom_field("f2", 41)
    >>> acc1 += acc2
    >>> acc1.debit, acc1.credit
    (31, 51)
    >>> acc1.custom_fields
    {'f1': 10, 'f2': 41}
    """

    def __init__(self, custom_field_names=()):
        self.debit = AccountingNone
        self.credit = AccountingNone
        self.custom_fields = {
            custom_field: AccountingNone for custom_field in custom_field_names
        }

    def has_data(self):
        return (
            self.debit is not AccountingNone
            or self.credit is not AccountingNone
            or any(v is not AccountingNone for v in self.custom_fields.values())
        )

    def add_debit_credit(self, debit, credit):
        self.debit += debit
        self.credit += credit

    def add_custom_field(self, field, value):
        self.custom_fields[field] += value

    def __iadd__(self, other):
        self.debit += other.debit
        self.credit += other.credit
        for field in self.custom_fields:
            self.custom_fields[field] += other.custom_fields[field]
        return self


class AccountingExpressionProcessor:
    """Processor for accounting expressions.

    Expressions of the form
    <field><mode>(.fieldname)?[accounts][optional move line domain]
    are supported, where:
        * field is bal, crd, deb, pbal (positive balances only),
          nbal (negative balance only), fld (custom field)
        * mode is i (initial balance), e (ending balance),
          p (moves over period)
        * .fieldname specifies the field to sum with fldp; .partner_id with
          pbale or nbale splits ending balances by account and commercial
          partner
        * there is also a special u mode (unallocated P&L) which computes
          the sum from the beginning until the beginning of the fiscal year
          of the period; it is only meaningful for P&L accounts
        * accounts is a list of accounts, possibly containing % wildcards,
          or a domain expression on account.account
        * an optional domain on move lines allowing filters on eg analytic
          accounts or journal

    Examples:
        * bal[70]: variation of the balance of moves on account 70
          over the period (it is the same as balp[70]);
        * bali[70,60]: balance of accounts 70 and 60 at the start of period;
        * bale[1%]: balance of accounts starting with 1 at end of period.
        * fldp.quantity[60%]: sum of the quantity field of moves on accounts 60

    How to use:
        * repeatedly invoke parse_expr() for each expression containing
          accounting variables as described above; this lets the processor
          group domains and modes and accounts;
        * when all expressions have been parsed, invoke done_parsing()
          to notify the processor that it can prepare to query (mainly
          search all accounts - children, consolidation - that will need to
          be queried;
        * for each period, call do_queries(), then call replace_expr() for each
          expression to replace accounting variables with their resulting value
          for the given period.

    How it works:
        * by accumulating the expressions before hand, it ensures to do the
          strict minimum number of queries to the database (for each period,
          one query per domain and mode);
        * it queries using the orm read_group which reduces to a query with
          sum on debit and credit and group by on account_id and company_id,
          (note: it seems the orm then does one query per account to fetch
          the account name...);
        * additionally, one query per view/consolidation account is done to
          discover the children accounts.
    """

    MODE_VARIATION = "p"
    MODE_INITIAL = "i"
    MODE_END = "e"
    MODE_UNALLOCATED = "u"

    _ACC_RE = re.compile(
        r"(?P<field>\bbal|\bpbal|\bnbal|\bcrd|\bdeb|\bfld)"
        r"(?P<mode>[piseu])?"
        r"(?P<fld_name>\.[a-zA-Z0-9_]+)?"
        r"\s*"
        r"(?P<account_sel>_[a-zA-Z0-9]+|\[.*?\])"
        r"\s*"
        r"(?P<ml_domain>\[.*?\])?"
    )

    def __init__(self, companies, currency=None, account_model="account.account"):
        self.env = companies.env
        self.companies = companies
        if not currency:
            self.currency = companies.mapped("currency_id")
            if len(self.currency) > 1:
                raise UserError(
                    self.env._(
                        "If currency_id is not provided, "
                        "all companies must have the same currency."
                    )
                )
        else:
            self.currency = currency
        self.dp = self.currency.decimal_places
        # before done_parsing: {(ml_domain, mode): set(acc_domain)}
        # after done_parsing: {(ml_domain, mode): list(account_ids)}
        self._map_account_ids = defaultdict(set)
        self._partner_account_ids = defaultdict(set)
        self._partner_balances = None
        # whether the parsed expressions select balances by their sign
        self.uses_signed_balances = False
        # {account_domain: set(account_ids)}
        self._account_ids_by_acc_domain = defaultdict(set)
        # smart ending balance (returns AccountingNone if there
        # are no moves in period and 0 initial balance), implies
        # a first query to get the initial balance and another
        # to get the variation, so it's a bit slower
        self.smart_end = True
        # custom field to query and sum
        self._custom_fields = set()
        # Account model
        self._account_model = self.env[account_model].with_context(active_test=False)

    def _account_codes_to_domain(self, account_codes):
        """Convert a comma separated list of account codes
        (possibly with wildcards) to a domain on account.account.
        """
        elems = []
        for account_code in account_codes.split(","):
            account_code = account_code.strip()
            if "%" in account_code:
                elems.append([("code", "=like", account_code)])
            else:
                elems.append([("code", "=", account_code)])
        return tuple(expression.OR(elems))

    def _parse_match_object(self, mo):
        """Split a match object corresponding to an accounting variable

        Returns field, mode, fld_name, account domain, move line domain.
        """
        domain_eval_context = {
            "ref": self.env.ref,
            "user": self.env.user,
            "time": time,
            "datetime": datetime,
            "dateutil": dateutil,
        }
        field, mode, fld_name, account_sel, ml_domain = mo.groups()
        # handle some legacy modes
        if not mode:
            mode = self.MODE_VARIATION
        elif mode == "s":
            mode = self.MODE_END
        # custom fields
        if fld_name:
            assert fld_name[0] == "."
            fld_name = fld_name[1:]  # strip leading dot
        # convert account selector to account domain
        if account_sel.startswith("_"):
            # legacy bal_NNN%
            acc_domain = self._account_codes_to_domain(account_sel[1:])
        else:
            assert account_sel[0] == "[" and account_sel[-1] == "]"
            inner_account_sel = account_sel[1:-1].strip()
            if not inner_account_sel:
                # empty selector: select all accounts
                acc_domain = tuple()
            elif _is_domain(inner_account_sel):
                # account selector is a domain
                acc_domain = tuple(safe_eval(account_sel, domain_eval_context))
            else:
                # account selector is a list of account codes
                acc_domain = self._account_codes_to_domain(inner_account_sel)
        # move line domain
        if ml_domain:
            assert ml_domain[0] == "[" and ml_domain[-1] == "]"
            ml_domain = tuple(safe_eval(ml_domain, domain_eval_context))
        else:
            ml_domain = tuple()
        return field, mode, fld_name, acc_domain, ml_domain

    def parse_expr(self, expr):
        """Parse an expression, extracting accounting variables.

        Move line domains and account selectors are extracted and
        stored in the map so when all expressions have been parsed,
        we know which account domains to query for each move line domain
        and mode.
        """
        for mo in self._ACC_RE.finditer(expr):
            field, mode, fld_name, acc_domain, ml_domain = self._parse_match_object(mo)
            if field in ("pbal", "nbal"):
                self.uses_signed_balances = True
            if self._is_partner_balance(field, fld_name):
                if mode != self.MODE_END:
                    raise UserError(
                        self.env._(
                            "Partner grouping is only supported for ending balances."
                        )
                    )
                self._partner_account_ids[ml_domain].add(acc_domain)
                continue
            if mode == self.MODE_END and self.smart_end:
                modes = (self.MODE_INITIAL, self.MODE_VARIATION, self.MODE_END)
            else:
                modes = (mode,)
            for mode in modes:
                key = (ml_domain, mode)
                self._map_account_ids[key].add(acc_domain)
            if field == "fld":
                if mode != self.MODE_VARIATION:
                    raise UserError(
                        self.env._(
                            "`fld` can only be used with mode `p` (variation) "
                            "in expression %s",
                            expr,
                        )
                    )
                if not fld_name:
                    raise UserError(
                        self.env._("`fld` must have a field name in exression %s", expr)
                    )
                self._custom_fields.add(fld_name)
            else:
                if fld_name:
                    raise UserError(
                        self.env._(
                            "`%(field)s` cannot have a field name "
                            "in expression %(expr)s",
                            field=field,
                            expr=expr,
                        )
                    )

    def done_parsing(self):
        """Replace account domains by account ids in map"""
        for selectors in (self._map_account_ids, self._partner_account_ids):
            for key, acc_domains in selectors.items():
                all_account_ids = set()
                for acc_domain in acc_domains:
                    if acc_domain not in self._account_ids_by_acc_domain:
                        # Account code searches are company-dependent.
                        for company in self.companies:
                            domain = expression.AND(
                                [acc_domain, [("company_ids", "=", company.id)]]
                            )
                            self._account_ids_by_acc_domain[acc_domain].update(
                                self._account_model.with_company(company)
                                .search(domain)
                                .ids
                            )
                    all_account_ids.update(self._account_ids_by_acc_domain[acc_domain])
                selectors[key] = list(all_account_ids)

    @staticmethod
    def _is_partner_balance(field, fld_name):
        return field in ("pbal", "nbal") and fld_name == "partner_id"

    @classmethod
    def has_account_var(cls, expr):
        """Test if an string contains an accounting variable."""
        return bool(cls._ACC_RE.search(expr))

    def get_account_ids_for_expr(self, expr):
        """Get a set of account ids that are involved in an expression.

        Prerequisite: done_parsing() must have been invoked.
        """
        account_ids = set()
        for mo in self._ACC_RE.finditer(expr):
            _, _, _, acc_domain, _ = self._parse_match_object(mo)
            account_ids.update(self._account_ids_by_acc_domain[acc_domain])
        return account_ids

    def get_aml_domain_for_expr(self, expr, date_from, date_to, account_id=None):
        """Get a domain on account.move.line for an expression.

        Prerequisite: done_parsing() must have been invoked. For pbal and
        nbal, run do_queries() with the report filters first.

        Returns a domain that can be used to search on account.move.line.
        """
        aml_domains = []
        date_domain_by_mode = {}
        for mo in self._ACC_RE.finditer(expr):
            field, mode, fld_name, acc_domain, ml_domain = self._parse_match_object(mo)
            account_ids = self._account_ids_by_acc_domain[acc_domain]
            aml_domain = list(ml_domain)
            if not account_id:
                aml_domain.append(("account_id", "in", tuple(account_ids)))
            elif account_id in account_ids:
                account_ids = {account_id}
                aml_domain.append(("account_id", "=", account_id))
            else:
                continue
            if field == "crd":
                aml_domain.append(("credit", "<>", 0.0))
            elif field == "deb":
                aml_domain.append(("debit", "<>", 0.0))
            elif self._is_partner_balance(field, fld_name):
                aml_domain = expression.AND(
                    [
                        aml_domain,
                        self._partner_drilldown_domain(ml_domain, account_ids, field),
                    ]
                )
            elif field in ("pbal", "nbal") and self._partner_balances is not None:
                data = self._data[ml_domain, mode]
                signed_account_ids = [
                    aid
                    for aid in account_ids
                    if self._get_account_value(data[aid], field, fld_name)
                    is not AccountingNone
                ]
                aml_domain.append(("account_id", "in", signed_account_ids))
            elif fld_name:
                aml_domain.append((fld_name, "!=", False))
            if mode not in date_domain_by_mode:
                date_domain_by_mode[mode] = self.get_aml_domain_for_dates(
                    date_from, date_to, mode
                )
            if self.uses_signed_balances:
                # Keep the sign and account selection tied to its date range.
                aml_domain = expression.AND([aml_domain, date_domain_by_mode[mode]])
            aml_domains.append(expression.normalize_domain(aml_domain))
        assert aml_domains
        if self.uses_signed_balances:
            return expression.OR(aml_domains)
        # TODO we could do this for more precision:
        #      AND(OR(aml_domains[mode]), date_domain[mode]) for each mode
        return expression.OR(aml_domains) + expression.OR(date_domain_by_mode.values())

    def _partner_drilldown_domain(self, domain, account_ids, field):
        if self._partner_balances is None:
            raise UserError(
                self.env._(
                    "Run the accounting queries before drilling down "
                    "on partner balances."
                )
            )
        balances = self._partner_balances[domain]
        groups = []
        for account_id in sorted(account_ids & balances.keys()):
            partners = self._partners_with_sign(balances[account_id], field)
            for company in self.companies:
                partner_ids = [
                    partner_id
                    for root_company_id, commercial_partner_id in partners
                    if root_company_id == company.root_id.id
                    for partner_id in self._partner_ids[commercial_partner_id]
                ]
                if partner_ids:
                    groups.append(
                        [
                            ("account_id", "=", account_id),
                            ("company_id", "=", company.id),
                            ("partner_id", "in", partner_ids),
                        ]
                    )
        return expression.OR(groups)

    def get_aml_domain_for_dates(self, date_from, date_to, mode):
        if mode == self.MODE_VARIATION:
            domain = [("date", ">=", date_from), ("date", "<=", date_to)]
        elif mode in (self.MODE_INITIAL, self.MODE_END):
            # for income and expense account, sum from the beginning
            # of the current fiscal year only, for balance sheet accounts
            # sum from the beginning of time
            date_from_date = fields.Date.from_string(date_from)
            # TODO this takes the fy from the first company
            # make that user controllable (nice to have)?
            fy_date_from = self.companies[0].compute_fiscalyear_dates(date_from_date)[
                "date_from"
            ]
            domain = [
                "|",
                ("date", ">=", fields.Date.to_string(fy_date_from)),
                ("account_id.include_initial_balance", "=", True),
            ]
            if mode == self.MODE_INITIAL:
                domain.append(("date", "<", date_from))
            elif mode == self.MODE_END:
                domain.append(("date", "<=", date_to))
        elif mode == self.MODE_UNALLOCATED:
            date_from_date = fields.Date.from_string(date_from)
            # TODO this takes the fy from the first company
            # make that user controllable (nice to have)?
            fy_date_from = self.companies[0].compute_fiscalyear_dates(date_from_date)[
                "date_from"
            ]
            domain = [
                ("date", "<", fields.Date.to_string(fy_date_from)),
                ("account_id.include_initial_balance", "=", False),
            ]
        return expression.normalize_domain(domain)

    def _get_company_rates(self, date):
        # get exchange rates for each company with its rouding
        company_rates = {}
        for company in self.companies:
            if company.currency_id != self.currency:
                rate = self.env["res.currency"]._get_conversion_rate(
                    from_currency=company.currency_id,
                    to_currency=self.currency,
                    company=self.env.company,
                    date=date,
                )
            else:
                rate = 1.0
            company_rates[company.id] = (rate, company.currency_id.decimal_places)
        return company_rates

    def do_queries(
        self,
        date_from,
        date_to,
        additional_move_line_filter=None,
        aml_model=None,
    ):
        """Query sums of debit and credit for all accounts and domains
        used in expressions.

        This method must be executed after done_parsing().
        """
        if not aml_model:
            aml_model = self.env["account.move.line"]
        else:
            aml_model = self.env[aml_model]
        aml_model = aml_model.with_context(active_test=False)
        company_rates = self._get_company_rates(date_to)
        # {(domain, mode): {account_id: Accumulator}}
        self._data = defaultdict(
            lambda: defaultdict(
                lambda: Accumulator(self._custom_fields),
            )
        )
        domain_by_mode = {}
        ends = []
        for key in self._map_account_ids:
            domain, mode = key
            if mode == self.MODE_END and self.smart_end:
                # postpone computation of ending balance
                ends.append((domain, mode))
                continue
            if mode not in domain_by_mode:
                domain_by_mode[mode] = self.get_aml_domain_for_dates(
                    date_from, date_to, mode
                )
            domain = list(domain) + domain_by_mode[mode]
            domain.append(("account_id", "in", self._map_account_ids[key]))
            if additional_move_line_filter:
                domain.extend(additional_move_line_filter)
            accs = self._read_accounting_groups(
                aml_model,
                domain,
                ("account_id", "company_id"),
                *(f"{field}:sum" for field in self._custom_fields),
            )
            for account_id, company_id, debit, credit, *custom_fields_sums in accs:
                rate, dp = company_rates[company_id.id]
                debit = debit or 0.0
                credit = credit or 0.0
                if mode in (self.MODE_INITIAL, self.MODE_UNALLOCATED) and float_is_zero(
                    debit - credit, precision_digits=self.dp
                ):
                    # in initial mode, ignore accounts with 0 balance
                    continue
                # due to branches, it's possible to have multiple groups
                # with the same account_id, because multiple companies can
                # use the same account
                account_data = self._data[key][account_id.id]
                account_data.add_debit_credit(debit * rate, credit * rate)
                for custom_field, custom_field_sum in zip(
                    self._custom_fields, custom_fields_sums, strict=True
                ):
                    account_data.add_custom_field(
                        custom_field, custom_field_sum or AccountingNone
                    )
        # compute ending balances by summing initial and variation
        for key in ends:
            domain, mode = key
            initial_data = self._data[(domain, self.MODE_INITIAL)]
            variation_data = self._data[(domain, self.MODE_VARIATION)]
            account_ids = set(initial_data.keys()) | set(variation_data.keys())
            for account_id in account_ids:
                self._data[key][account_id] += initial_data[account_id]
                self._data[key][account_id] += variation_data[account_id]

        self._query_partner_balances(
            aml_model, date_from, date_to, additional_move_line_filter, company_rates
        )

    def _read_accounting_groups(self, aml_model, domain, groupby, *extra_aggregates):
        _logger.debug("read_group domain: %s", domain)
        try:
            return aml_model.with_context(
                allowed_company_ids=self.companies.ids
            )._read_group(
                domain,
                groupby=groupby,
                aggregates=("debit:sum", "credit:sum", *extra_aggregates),
            )
        except ValueError as e:
            raise UserError(
                self.env._(
                    'Error while querying move line source "%(model_name)s". '
                    "This is likely due to a filter or expression referencing "
                    "a field that does not exist in the model.\n\n"
                    "The technical error message is: %(exception)s. ",
                    model_name=aml_model._description,
                    exception=e,
                )
            ) from e

    def _query_partner_balances(
        self, aml_model, date_from, date_to, additional_move_line_filter, company_rates
    ):
        # {domain: {account_id: {(root_company_id, commercial_partner_id): balance}}}
        self._partner_balances = {}
        # {commercial_partner_id: set(partner_ids)}
        self._partner_ids = defaultdict(set)
        for domain, account_ids in self._partner_account_ids.items():
            groups = self._partner_balances[domain] = defaultdict(dict)
            balances = defaultdict(float)
            root_company_rates = {}
            line_domain = expression.AND(
                [
                    domain,
                    self.get_aml_domain_for_dates(date_from, date_to, self.MODE_END),
                    additional_move_line_filter or [],
                    [
                        ("account_id", "in", account_ids),
                        ("company_id", "in", self.companies.ids),
                    ],
                ]
            )
            for (
                account,
                company,
                partner,
                debit,
                credit,
            ) in self._read_accounting_groups(
                aml_model, line_domain, ("account_id", "company_id", "partner_id")
            ):
                # Payments are often booked on a contact, invoices on its company.
                # Branches share the debtors, creditors and currency of their root.
                root_company = company.root_id
                commercial_partner = partner.sudo().commercial_partner_id
                self._partner_ids[commercial_partner.id].add(partner.id)
                root_company_rates[root_company.id] = company_rates[company.id]
                balances[account.id, root_company.id, commercial_partner.id] += (
                    debit or 0.0
                ) - (credit or 0.0)
            for (account_id, company_id, partner_id), balance in balances.items():
                rate, dp = root_company_rates[company_id]
                # Adding up contacts leaves float noise on settled partners.
                if not float_is_zero(balance, precision_digits=dp):
                    groups[account_id][company_id, partner_id] = balance * rate

    def _partners_with_sign(self, balances, field):
        return {
            partner_id: balance
            for partner_id, balance in balances.items()
            if (balance > 0 if field == "pbal" else balance < 0)
        }

    def _get_partner_balance(self, domain, field, account_ids):
        balances = self._partner_balances[domain]
        return sum(
            (
                amount
                for aid in account_ids
                for amount in self._partners_with_sign(
                    balances.get(aid, {}), field
                ).values()
            ),
            AccountingNone,
        )

    @staticmethod
    def _get_account_value(entry, field, fld_name):
        debit, credit = entry.debit, entry.credit
        if field == "bal":
            return debit - credit
        if field == "pbal":
            return debit - credit if debit >= credit else AccountingNone
        if field == "nbal":
            return debit - credit if debit < credit else AccountingNone
        if field == "deb":
            return debit
        if field == "crd":
            return credit
        assert field == "fld"
        return entry.custom_fields[fld_name]

    def replace_expr(self, expr):
        """Replace accounting variables in an expression by their amount.

        Returns a new expression string.

        This method must be executed after do_queries().
        """

        def f(mo):
            field, mode, fld_name, acc_domain, ml_domain = self._parse_match_object(mo)
            key = (ml_domain, mode)
            account_ids = self._account_ids_by_acc_domain[acc_domain]
            if self._is_partner_balance(field, fld_name):
                return (
                    "("
                    + repr(self._get_partner_balance(ml_domain, field, account_ids))
                    + ")"
                )
            account_ids_data = self._data[key]
            v = AccountingNone
            for account_id in account_ids:
                v += self._get_account_value(
                    account_ids_data[account_id], field, fld_name
                )
            # in initial balance mode, assume 0 is None
            # as it does not make sense to distinguish 0 from "no data"
            if (
                v is not AccountingNone
                and mode in (self.MODE_INITIAL, self.MODE_UNALLOCATED)
                and float_is_zero(v, precision_digits=self.dp)
            ):
                v = AccountingNone
            return "(" + repr(v) + ")"

        return self._ACC_RE.sub(f, expr)

    def replace_exprs_by_account_id(self, exprs):
        """Replace accounting variables in a list of expression
        by their amount, iterating by accounts involved in the expression.

        yields account_id, replaced_expr

        This method must be executed after do_queries().
        """

        def f(mo):
            field, mode, fld_name, acc_domain, ml_domain = self._parse_match_object(mo)
            key = (ml_domain, mode)
            # first check if account_id is involved in
            # the current expression part
            if account_id not in self._account_ids_by_acc_domain[acc_domain]:
                return "(AccountingNone)"
            if self._is_partner_balance(field, fld_name):
                return (
                    "("
                    + repr(self._get_partner_balance(ml_domain, field, [account_id]))
                    + ")"
                )
            # here we know account_id is involved in acc_domain
            v = self._get_account_value(self._data[key][account_id], field, fld_name)
            # in initial balance mode, assume 0 is None
            # as it does not make sense to distinguish 0 from "no data"
            if (
                v is not AccountingNone
                and mode in (self.MODE_INITIAL, self.MODE_UNALLOCATED)
                and float_is_zero(v, precision_digits=self.dp)
            ):
                v = AccountingNone
            return "(" + repr(v) + ")"

        account_ids = set()
        for expr in exprs:
            for mo in self._ACC_RE.finditer(expr):
                field, mode, fld_name, acc_domain, ml_domain = self._parse_match_object(
                    mo
                )
                key = (ml_domain, mode)
                if self._is_partner_balance(field, fld_name):
                    account_ids.update(
                        self._account_ids_by_acc_domain[acc_domain]
                        & self._partner_balances[ml_domain].keys()
                    )
                    continue
                account_ids_data = self._data[key]
                for account_id in self._account_ids_by_acc_domain[acc_domain]:
                    if account_ids_data[account_id].has_data():
                        account_ids.add(account_id)

        for account_id in account_ids:
            yield account_id, [self._ACC_RE.sub(f, expr) for expr in exprs]

    @classmethod
    def _get_balances(cls, mode, companies, date_from, date_to):
        expr = f"deb{mode}[], crd{mode}[]"
        aep = AccountingExpressionProcessor(companies)
        # disable smart_end to have the data at once, instead
        # of initial + variation
        aep.smart_end = False
        aep.parse_expr(expr)
        aep.done_parsing()
        aep.do_queries(date_from, date_to)
        return {k: (v.debit, v.credit) for k, v in aep._data[((), mode)].items()}

    @classmethod
    def get_balances_initial(cls, companies, date):
        """A convenience method to obtain the initial balances of all accounts
        at a given date.

        It is the same as get_balances_end(date-1).

        :param companies:
        :param date:

        Returns a dictionary: {account_id, (debit, credit)}
        """
        return cls._get_balances(cls.MODE_INITIAL, companies, date, date)

    @classmethod
    def get_balances_end(cls, companies, date):
        """A convenience method to obtain the ending balances of all accounts
        at a given date.

        It is the same as get_balances_initial(date+1).

        :param companies:
        :param date:

        Returns a dictionary: {account_id, (debit, credit)}
        """
        return cls._get_balances(cls.MODE_END, companies, date, date)

    @classmethod
    def get_balances_variation(cls, companies, date_from, date_to):
        """A convenience method to obtain the variation of the
        balances of all accounts over a period.

        :param companies:
        :param date:

        Returns a dictionary: {account_id, (debit, credit)}
        """
        return cls._get_balances(cls.MODE_VARIATION, companies, date_from, date_to)

    @classmethod
    def get_unallocated_pl(cls, companies, date):
        """A convenience method to obtain the unallocated profit/loss
        of the previous fiscal years at a given date.

        :param companies:
        :param date:

        Returns a tuple (debit, credit)
        """
        # TODO shoud we include here the accounts of type "unaffected"
        # or leave that to the caller?
        bals = cls._get_balances(cls.MODE_UNALLOCATED, companies, date, date)
        return tuple(map(sum, zip(*bals.values(), strict=True)))
