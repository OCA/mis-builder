/* global Chart */
import {Component, onWillStart, onWillUnmount, useEffect, useRef} from "@odoo/owl";
import {MisReportWidget} from "@mis_builder/components/mis_report_widget.esm";
import {cookie} from "@web/core/browser/cookie";
import {getColor} from "@web/core/colors/colors";
import {loadBundle} from "@web/core/assets";

export class MisReportChart extends Component {
    static template = "mis_builder_chart.MisReportChart";
    static props = {chart: Object};

    setup() {
        this.canvasRef = useRef("canvas");
        this.chart = null;
        onWillStart(() => loadBundle("web.chartjs_lib"));
        useEffect(
            () => this.renderChart(),
            () => [this.props.chart]
        );
        onWillUnmount(() => this.chart?.destroy());
    }

    renderChart() {
        this.chart?.destroy();
        // Chart.js mutates its data: give it a plain copy, not the reactive state
        const {type, labels, datasets} = JSON.parse(JSON.stringify(this.props.chart));
        const colorScheme = cookie.get("color_scheme");
        for (const [index, dataset] of datasets.entries()) {
            if (type === "pie") {
                dataset.backgroundColor = labels.map((label, i) =>
                    getColor(i, colorScheme, labels.length)
                );
            } else {
                const color = getColor(index, colorScheme, datasets.length);
                dataset.backgroundColor = color;
                dataset.borderColor = color;
                // Lines drawn over the bars in a combined chart
                dataset.order = dataset.type === "line" ? 0 : 1;
            }
        }
        this.chart = new Chart(this.canvasRef.el, {
            type,
            data: {labels, datasets},
            options: {
                maintainAspectRatio: false,
                responsive: true,
                // Keep the KPI order in the legend, not the drawing order
                plugins: {
                    legend: {labels: {sort: (a, b) => a.datasetIndex - b.datasetIndex}},
                },
            },
        });
    }
}

MisReportWidget.components = {...MisReportWidget.components, MisReportChart};
