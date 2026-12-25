# Copyright 2016 ACSONE SA/NV (<http://acsone.eu>)
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl.html).

import time
from datetime import date

import odoo.tests.common as common

from ..models.mis_safe_eval import DataError, NameDataError, mis_safe_eval


class TestMisSafeEval(common.TransactionCase):
    def test_nominal(self):
        val = mis_safe_eval("a + 1", {"a": 1})
        self.assertEqual(val, 2)

    def test_exceptions(self):
        val = mis_safe_eval("1/0", {})  # division by zero
        self.assertTrue(isinstance(val, DataError))
        self.assertEqual(val.name, "#DIV/0")
        val = mis_safe_eval("1a", {})  # syntax error
        self.assertTrue(isinstance(val, DataError))
        self.assertEqual(val.name, "#ERR")

    def test_locals(self):
        locals_dict = self.env["mis.report"].prepare_locals_dict()
        locals_dict["date_from"] = date(2024, 1, 31)
        val = mis_safe_eval(
            "date_from + dateutil.relativedelta.relativedelta(months=1)", locals_dict
        )
        self.assertEqual(val, date(2024, 2, 29))
        # plain modules are refused, as in odoo.tools.safe_eval
        val = mis_safe_eval("a + 1", {"a": 1, "time": time})
        self.assertTrue(isinstance(val, DataError))
        self.assertEqual(val.name, "#ERR")

    def test_name_error(self):
        val = mis_safe_eval("a + 1", {})
        self.assertTrue(isinstance(val, NameDataError))
        self.assertEqual(val.name, "#NAME")
