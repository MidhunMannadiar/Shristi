
document.addEventListener("DOMContentLoaded", function () {

    "use strict";

    const form = document.getElementById("salesReportFilterForm");

    const periodSelect = document.getElementById("period");
    const startDate = document.getElementById("start_date");
    const endDate = document.getElementById("end_date");

    const customDateFields = document.querySelectorAll(
        ".custom-date-field"
    );

    const exportButtons = document.querySelectorAll(
        "[data-export]"
    );


    // ==================================================
    // SHOW / HIDE CUSTOM DATE FIELDS
    // ==================================================

    if (form && periodSelect) {

        function updateDateFields() {

            const isCustom = periodSelect.value === "custom";

            customDateFields.forEach(function (field) {
                field.style.display = isCustom ? "flex" : "none";
            });

            startDate.required = isCustom;
            endDate.required = isCustom;
        }

        periodSelect.addEventListener(
            "change",
            updateDateFields
        );

        updateDateFields();


        // ==================================================
        // CUSTOM DATE VALIDATION
        // ==================================================

        form.addEventListener("submit", function (event) {

            if (periodSelect.value !== "custom") {
                return;
            }

            if (!startDate.value || !endDate.value) {
                event.preventDefault();
                alert("Please select both start and end dates.");
                return;
            }

            if (startDate.value > endDate.value) {
                event.preventDefault();
                alert("Start date cannot be after end date.");
                return;
            }

            const today = new Date();

            const localToday = [
                today.getFullYear(),
                String(today.getMonth() + 1).padStart(2, "0"),
                String(today.getDate()).padStart(2, "0")
            ].join("-");

            if (endDate.value > localToday) {
                event.preventDefault();
                alert("End date cannot be in the future.");
            }

        });


        // ==================================================
        // PDF / EXCEL DOWNLOADS
        // ==================================================

        exportButtons.forEach(function (button) {

            button.addEventListener("click", function (event) {

                event.preventDefault();

                if (
                    periodSelect.value === "custom" &&
                    (!startDate.value || !endDate.value)
                ) {
                    alert("Please select both start and end dates.");
                    return;
                }

                if (
                    periodSelect.value === "custom" &&
                    startDate.value > endDate.value
                ) {
                    alert("Start date cannot be after end date.");
                    return;
                }

                const exportUrl = new URL(
                    button.href,
                    window.location.origin
                );

                const params = new URLSearchParams(
                    new FormData(form)
                );

                params.forEach(function (value, key) {
                    exportUrl.searchParams.set(key, value);
                });

                window.location.href = exportUrl.toString();

            });

        });

    }


    // ==================================================
    // SALES CHARTS
    // ==================================================

    const chartDataElement = document.getElementById(
        "sales-chart-data"
    );

    if (!chartDataElement) {
        console.error("Sales chart data element not found.");
        return;
    }

    if (typeof Chart === "undefined") {
        console.error("Chart.js has not loaded.");
        return;
    }

    let chartData;

    try {
        chartData = JSON.parse(chartDataElement.textContent);
    } catch (error) {
        console.error("Unable to read sales chart data:", error);
        return;
    }

    if (!chartData || !chartData.sales || !chartData.orders) {
        console.error("Sales or order chart data is missing.");
        return;
    }


    // ==================================================
    // COMMON CHART SETTINGS
    // ==================================================

    Chart.defaults.font.family = "'Jost', sans-serif";
    Chart.defaults.color = "#8B7B6C";

    const commonOptions = {
        responsive: true,
        maintainAspectRatio: false,

        interaction: {
            intersect: false,
            mode: "index"
        },

        plugins: {
            legend: {
                display: false
            },

            tooltip: {
                backgroundColor: "#49382C",
                titleColor: "#FFFFFF",
                bodyColor: "#FFFFFF",
                padding: 12,
                cornerRadius: 6
            }
        },

        scales: {
            x: {
                grid: {
                    display: false
                },

                ticks: {
                    color: "#8B7B6C",
                    maxRotation: 0,
                    autoSkip: true
                },

                border: {
                    display: false
                }
            },

            y: {
                beginAtZero: true,

                grid: {
                    color: "#F0EBE5"
                },

                ticks: {
                    color: "#8B7B6C"
                },

                border: {
                    display: false
                }
            }
        }
    };


    // ==================================================
    // SALES REVENUE LINE CHART
    // ==================================================

    const salesCanvas = document.getElementById(
    "salesRevenueChart"
    );

    if (salesCanvas) {

        new Chart(salesCanvas, {

            type: "line",

            data: {
                labels: chartData.sales.labels,

                datasets: [{
                    label: "Sales Revenue",

                    data: chartData.sales.values,

                    borderColor: "#755B46",
                    backgroundColor: "rgba(117, 91, 70, 0.12)",

                    borderWidth: 2.5,

                    fill: true,

                    tension: 0.35,

                    pointRadius: 3,
                    pointHoverRadius: 6,

                    pointBackgroundColor: "#49382C",
                    pointBorderColor: "#FFFFFF",
                    pointBorderWidth: 2
                }]
            },

            options: {
                ...commonOptions,

                plugins: {
                    ...commonOptions.plugins,

                    tooltip: {
                        ...commonOptions.plugins.tooltip,

                        callbacks: {
                            label: function (context) {
                                return " ₹" +
                                    Number(context.parsed.y).toLocaleString(
                                        "en-IN",
                                        {
                                            minimumFractionDigits: 2,
                                            maximumFractionDigits: 2
                                        }
                                    );
                            }
                        }
                    }
                },

                scales: {
                    ...commonOptions.scales,

                    y: {
                        ...commonOptions.scales.y,

                        ticks: {
                            color: "#8B7B6C",

                            callback: function (value) {
                                return "₹" +
                                    Number(value).toLocaleString("en-IN");
                            }
                        }
                    }
                }
            }

        });

    }


    // ==================================================
    // ORDER COUNT BAR CHART
    // ==================================================

const orderCanvas = document.getElementById(
    "salesOrdersChart"
);

    if (orderCanvas) {

        new Chart(orderCanvas, {

            type: "bar",

            data: {
                labels: chartData.orders.labels,

                datasets: [{
                    label: "Paid Orders",

                    data: chartData.orders.values,

                    backgroundColor: "#A89580",

                    hoverBackgroundColor: "#755B46",

                    borderRadius: 5,

                    borderSkipped: false,

                    maxBarThickness: 35
                }]
            },

            options: {
                ...commonOptions,

                plugins: {
                    ...commonOptions.plugins,

                    tooltip: {
                        ...commonOptions.plugins.tooltip,

                        callbacks: {
                            label: function (context) {
                                return " " +
                                    context.parsed.y +
                                    " Orders";
                            }
                        }
                    }
                },

                scales: {
                    ...commonOptions.scales,

                    y: {
                        ...commonOptions.scales.y,

                        ticks: {
                            precision: 0,
                            stepSize: 1
                        }
                    }
                }
            }

        });

    }

});
