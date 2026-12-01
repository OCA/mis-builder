# Copyright 2026 KMEE
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl.html).

from odoo import models

XLSX_CHART_TYPES = {"bar": "column", "line": "line", "pie": "pie"}


class MisBuilderXlsx(models.AbstractModel):
    _inherit = "report.mis_builder.mis_report_instance_xlsx"

    def _generate_xlsx_one_report(self, workbook, mis_instance):
        sheet = super()._generate_xlsx_one_report(workbook, mis_instance)
        if mis_instance.chart_type:
            self._add_xlsx_chart(workbook, sheet, mis_instance.compute()["chart"])
        return sheet

    def _add_xlsx_chart(self, workbook, sheet, chart_data):
        """Insert a native Excel chart below the table.

        The chart reads its values from a hidden sheet, because the table
        layout does not tell in which cells each KPI was written.
        """
        data_sheet = workbook.add_worksheet(f"{sheet.name[:24]} chart")
        data_sheet.hide()
        data_sheet.write_row(0, 1, chart_data["labels"])
        last_col = len(chart_data["labels"])
        chart = workbook.add_chart({"type": XLSX_CHART_TYPES[chart_data["type"]]})
        line_chart = None
        for row, dataset in enumerate(chart_data["datasets"], 1):
            data_sheet.write(row, 0, dataset["label"])
            data_sheet.write_row(row, 1, dataset["data"])
            target = chart
            if dataset.get("type") == "line":
                line_chart = line_chart or workbook.add_chart({"type": "line"})
                target = line_chart
            target.add_series(
                {
                    "name": [data_sheet.name, row, 0],
                    "categories": [data_sheet.name, 0, 1, 0, last_col],
                    "values": [data_sheet.name, row, 1, row, last_col],
                }
            )
        if line_chart:
            chart.combine(line_chart)
        chart.set_size({"width": 900, "height": 360})
        sheet.insert_chart(sheet.dim_rowmax + 2, 0, chart)
