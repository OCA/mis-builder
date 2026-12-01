# Copyright 2026 KMEE
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl.html).

from odoo import fields, models

from odoo.addons.mis_builder.models.kpimatrix import KpiMatrix

from ..report.chart_svg import chart_to_svg


class MisReportInstance(models.Model):
    _inherit = "mis.report.instance"

    chart_type = fields.Selection(
        [("bar", "Bar"), ("line", "Line"), ("pie", "Pie")],
        help="Display the report as a chart above the table, in the preview, "
        "the PDF and the Excel export. Pie charts show the last column.",
    )
    chart_kpi_ids = fields.Many2many(
        comodel_name="mis.report.kpi",
        relation="mis_report_instance_chart_kpi_rel",
        string="Chart KPIs",
        domain="[('report_id', '=', report_id)]",
        help="Leave empty to plot all the KPIs of the report.",
    )
    chart_line_kpi_ids = fields.Many2many(
        comodel_name="mis.report.kpi",
        relation="mis_report_instance_chart_line_kpi_rel",
        string="KPIs as Lines",
        domain="[('report_id', '=', report_id)]",
        help="KPIs drawn as lines over the bars, such as a balance over the flows.",
    )

    def compute(self):
        res = super().compute()
        if self.chart_type:
            res["chart"] = self._compute_chart(res["body"])
        return res

    def _get_chart_svg(self, kpi_matrix):
        return chart_to_svg(self._compute_chart(kpi_matrix.as_dict()["body"]))

    def _compute_chart(self, body):
        """Build the chart data from the rendered rows, without computing again.

        Each series is a (kpi, subkpi) pair and each label is a column.
        Pie charts are transposed: the KPIs of the last column become the slices.
        """
        kpi_ids = set(self.chart_kpi_ids.ids)
        line_kpi_ids = (
            set(self.chart_line_kpi_ids.ids) if self.chart_type == "bar" else set()
        )
        col_names = {period.id: period.name for period in self.period_ids}
        subkpi_names = {sub.id: sub.description for sub in self.report_id.subkpi_ids}
        col_ids = []
        series = {}
        for row in body:
            for cell in row["cells"]:
                if not cell.get("cell_id"):
                    continue
                kpi_id, account_id, col_id, subkpi_id = KpiMatrix._unpack_cell_id(
                    cell["cell_id"]
                )
                if account_id or (kpi_ids and kpi_id not in kpi_ids):
                    continue
                if col_id not in col_ids:
                    col_ids.append(col_id)
                label = row["label"]
                if subkpi_id:
                    label = f"{label} ({subkpi_names[subkpi_id]})"
                val = cell["val"]
                if not isinstance(val, int | float):
                    val = None
                serie = series.setdefault(
                    (kpi_id, subkpi_id),
                    {"label": label, "line": kpi_id in line_kpi_ids, "data": {}},
                )
                serie["data"][col_id] = val
        if self.chart_type == "pie":
            return {
                "type": "pie",
                "labels": [s["label"] for s in series.values()],
                "datasets": [
                    {
                        "label": col_names[col_id],
                        "data": [s["data"].get(col_id) for s in series.values()],
                    }
                    for col_id in col_ids[-1:]
                ],
            }
        datasets = []
        for serie in series.values():
            dataset = {
                "label": serie["label"],
                "data": [serie["data"].get(col_id) for col_id in col_ids],
            }
            if serie["line"]:
                dataset["type"] = "line"
            datasets.append(dataset)
        return {
            "type": self.chart_type,
            "labels": [col_names[col_id] for col_id in col_ids],
            "datasets": datasets,
        }
