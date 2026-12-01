# Copyright 2026 KMEE
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl.html).

import zipfile
from io import BytesIO

from odoo import Command
from odoo.tests.common import TransactionCase


class TestMisReportChart(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.report = cls.env["mis.report"].create(
            {
                "name": "Chart",
                "kpi_ids": [
                    Command.create(
                        {"name": "k1", "description": "KPI 1", "expression": "1.0"}
                    ),
                    Command.create(
                        {"name": "k2", "description": "KPI 2", "expression": "k1 * 2"}
                    ),
                    Command.create(
                        {
                            "name": "k3",
                            "description": "KPI 3",
                            "expression": '"text"',
                            "type": "str",
                        }
                    ),
                ],
            }
        )
        cls.instance = cls.env["mis.report.instance"].create(
            {
                "name": "Chart",
                "report_id": cls.report.id,
                "comparison_mode": True,
                "chart_type": "bar",
                "period_ids": [
                    Command.create(
                        {
                            "name": "p1",
                            "mode": "fix",
                            "manual_date_from": "2026-01-01",
                            "manual_date_to": "2026-01-31",
                        }
                    ),
                    Command.create(
                        {
                            "name": "p2",
                            "mode": "fix",
                            "manual_date_from": "2026-02-01",
                            "manual_date_to": "2026-02-28",
                        }
                    ),
                ],
            }
        )

    def test_chart_bar(self):
        self.instance.chart_line_kpi_ids = self.report.kpi_ids[1]
        chart = self.instance.compute()["chart"]
        self.assertEqual(chart["labels"], ["p1", "p2"])
        self.assertEqual(
            chart["datasets"],
            [
                {"label": "KPI 1", "data": [1.0, 1.0]},
                {"label": "KPI 2", "data": [2.0, 2.0], "type": "line"},
                {"label": "KPI 3", "data": [None, None]},
            ],
        )

    def test_chart_pie_selected_kpis(self):
        self.instance.write(
            {
                "chart_type": "pie",
                "chart_kpi_ids": [Command.set(self.report.kpi_ids[:2].ids)],
            }
        )
        chart = self.instance.compute()["chart"]
        self.assertEqual(chart["labels"], ["KPI 1", "KPI 2"])
        self.assertEqual(chart["datasets"], [{"label": "p2", "data": [1.0, 2.0]}])

    def test_no_chart(self):
        self.instance.chart_type = False
        self.assertNotIn("chart", self.instance.compute())

    def test_exports(self):
        html = self.env["ir.actions.report"]._render_qweb_html(
            "mis_builder.qweb_pdf_export", self.instance.ids
        )[0]
        self.assertIn(b"<svg", html)
        xlsx = self.env["report.mis_builder.mis_report_instance_xlsx"].with_context(
            active_model="mis.report.instance"
        )
        content = xlsx.create_xlsx_report(self.instance.ids, {})[0]
        self.assertIn(
            "xl/charts/chart1.xml", zipfile.ZipFile(BytesIO(content)).namelist()
        )
