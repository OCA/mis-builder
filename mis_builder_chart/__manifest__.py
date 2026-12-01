# Copyright 2026 KMEE
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl.html).

{
    "name": "MIS Builder Charts",
    "version": "18.0.1.0.0",
    "category": "Reporting",
    "summary": "Display MIS Builder reports as charts, on screen, in PDF and in Excel",
    "author": "KMEE, Odoo Community Association (OCA)",
    "website": "https://github.com/OCA/mis-builder",
    "depends": ["mis_builder"],
    "data": [
        "report/mis_report_instance_qweb.xml",
        "views/mis_report_instance.xml",
    ],
    "assets": {
        "web.assets_backend": [
            "mis_builder_chart/static/src/components/*",
        ],
    },
    "license": "AGPL-3",
    "development_status": "Alpha",
    "maintainers": ["mileo"],
}
