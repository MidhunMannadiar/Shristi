from io import BytesIO

from django.http import HttpResponse

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment
from openpyxl.utils import get_column_letter

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_RIGHT
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import (
    SimpleDocTemplate,
    Paragraph,
    Spacer,
    Table,
    TableStyle,
)


def money(value):
    return f"Rs. {value:,.2f}"


def create_excel_response(report):
    workbook = Workbook()

    # --------------------------------------------------
    # SHEET 1: SUMMARY
    # --------------------------------------------------

    summary = workbook.active
    summary.title = "Sales Summary"

    summary.append(["SHRISTI - SALES REPORT"])
    summary.merge_cells("A1:B1")

    summary["A1"].font = Font(
        bold=True,
        size=16,
        color="FFFFFF",
    )
    summary["A1"].fill = PatternFill(
        "solid",
        fgColor="49382C",
    )
    summary["A1"].alignment = Alignment(
        horizontal="center",
    )

    summary.append([
        "Report Period",
        f"{report['start_date']} to {report['end_date']}",
    ])

    summary.append(["Generated On", __import__("datetime").datetime.now().strftime("%d-%m-%Y %I:%M %p")])
    summary.append([])

    summary.append(["SALES SUMMARY", "AMOUNT"])

    summary_rows = [
        ("Total Orders", report["order_count"]),
        ("Units Sold", report["units_sold"]),
        ("Original Order Amount", float(report["original_amount"])),
        ("Coupon Discount", float(report["coupon_discount"])),
        ("Other Discounts", float(report["other_discount"])),
        ("Total Discounts", float(report["total_discount"])),
        ("Product Total", float(report["product_total"])),
        ("Shipping Charges", float(report["shipping_total"])),
        ("Final Sales Amount", float(report["sales_amount"])),
        ("Wallet Amount Used", float(report["wallet_used"])),
    ]

    for row in summary_rows:
        summary.append(list(row))

    for cell in summary[5]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="755B46")

    for row in range(6, summary.max_row + 1):
        summary.cell(row=row, column=1).font = Font(bold=True)

    for row in range(8, summary.max_row + 1):
        summary.cell(row=row, column=2).number_format = '"₹"#,##0.00'

    summary.column_dimensions["A"].width = 30
    summary.column_dimensions["B"].width = 35

    # --------------------------------------------------
    # SHEET 2: ORDER DETAILS
    # --------------------------------------------------

    details = workbook.create_sheet("Order Details")

    headers = [
        "Order ID",
        "Order Date",
        "Customer",
        "Coupon Code",
        "Original Amount",
        "Coupon Discount",
        "Other Discount",
        "Total Discount",
        "Shipping",
        "Final Amount",
        "Wallet Used",
        "Payment Method",
    ]

    details.append(headers)

    for cell in details[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="49382C")
        cell.alignment = Alignment(horizontal="center")

    for item in report["orders"]:
        details.append([
            item["order_id"],
            item["date"].strftime("%d-%m-%Y %I:%M %p"),
            item["customer"],
            item["coupon_code"],
            float(item["original_amount"]),
            float(item["coupon_discount"]),
            float(item["other_discount"]),
            float(item["total_discount"]),
            float(item["shipping_charge"]),
            float(item["grand_total"]),
            float(item["wallet_used"]),
            item["payment_method"],
        ])

    for row in details.iter_rows(min_row=2, min_col=5, max_col=11):
        for cell in row:
            cell.number_format = '"₹"#,##0.00'

    column_widths = {
        "A": 24,
        "B": 22,
        "C": 28,
        "D": 18,
        "E": 18,
        "F": 18,
        "G": 18,
        "H": 18,
        "I": 18,
        "J": 18,
        "K": 18,
        "L": 20,
    }

    for column, width in column_widths.items():
        details.column_dimensions[column].width = width

    details.freeze_panes = "A2"
    details.auto_filter.ref = details.dimensions

    # --------------------------------------------------
    # RESPONSE
    # --------------------------------------------------

    output = BytesIO()
    workbook.save(output)
    output.seek(0)

    filename = (
        f"shristi_sales_report_"
        f"{report['start_date']}_to_{report['end_date']}.xlsx"
    )

    response = HttpResponse(
        output.getvalue(),
        content_type=(
            "application/vnd.openxmlformats-officedocument."
            "spreadsheetml.sheet"
        ),
    )

    response["Content-Disposition"] = (
        f'attachment; filename="{filename}"'
    )

    return response


def create_pdf_response(report):
    output = BytesIO()

    document = SimpleDocTemplate(
        output,
        pagesize=landscape(A4),
        rightMargin=12 * mm,
        leftMargin=12 * mm,
        topMargin=12 * mm,
        bottomMargin=12 * mm,
    )

    styles = getSampleStyleSheet()

    title_style = ParagraphStyle(
        "ReportTitle",
        parent=styles["Title"],
        textColor=colors.HexColor("#49382C"),
        alignment=TA_CENTER,
        fontSize=18,
        spaceAfter=8,
    )

    subtitle_style = ParagraphStyle(
        "ReportSubtitle",
        parent=styles["Normal"],
        alignment=TA_CENTER,
        fontSize=9,
        spaceAfter=12,
    )

    story = []

    story.append(
        Paragraph("SHRISTI - SALES REPORT", title_style)
    )

    story.append(
        Paragraph(
            f"Report Period: {report['start_date']} "
            f"to {report['end_date']}",
            subtitle_style,
        )
    )

    # --------------------------------------------------
    # SUMMARY TABLE
    # --------------------------------------------------

    summary_data = [
        ["Sales Summary", "Value"],
        ["Total Orders", str(report["order_count"])],
        ["Units Sold", str(report["units_sold"])],
        ["Original Order Amount", money(report["original_amount"])],
        ["Coupon Discount", money(report["coupon_discount"])],
        ["Other Discounts", money(report["other_discount"])],
        ["Total Discounts", money(report["total_discount"])],
        ["Product Total", money(report["product_total"])],
        ["Shipping Charges", money(report["shipping_total"])],
        ["Final Sales Amount", money(report["sales_amount"])],
        ["Wallet Amount Used", money(report["wallet_used"])],
    ]

    summary_table = Table(
        summary_data,
        colWidths=[90 * mm, 55 * mm],
    )

    summary_table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#49382C")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTNAME", (0, 1), (0, -1), "Helvetica-Bold"),
        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#D8D0C5")),
        ("PADDING", (0, 0), (-1, -1), 6),
        ("BACKGROUND", (0, 1), (-1, -1), colors.HexColor("#F8F6F1")),
    ]))

    story.append(summary_table)
    story.append(Spacer(1, 12))

    # --------------------------------------------------
    # ORDER DETAILS TABLE
    # --------------------------------------------------

    story.append(
        Paragraph("ORDER DETAILS", styles["Heading2"])
    )

    order_data = [[
        "Order ID",
        "Date",
        "Customer",
        "Coupon",
        "Original",
        "Coupon Disc.",
        "Other Disc.",
        "Total Disc.",
        "Shipping",
        "Final Amount",
    ]]

    for item in report["orders"]:
        order_data.append([
            item["order_id"],
            item["date"].strftime("%d-%m-%Y"),
            item["customer"],
            item["coupon_code"],
            money(item["original_amount"]),
            money(item["coupon_discount"]),
            money(item["other_discount"]),
            money(item["total_discount"]),
            money(item["shipping_charge"]),
            money(item["grand_total"]),
        ])

    order_table = Table(
        order_data,
        repeatRows=1,
        colWidths=[
            25 * mm,
            19 * mm,
            29 * mm,
            18 * mm,
            23 * mm,
            22 * mm,
            22 * mm,
            22 * mm,
            20 * mm,
            24 * mm,
        ],
    )

    order_table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#49382C")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 6),
        ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#D8D0C5")),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("PADDING", (0, 0), (-1, -1), 4),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [
            colors.white,
            colors.HexColor("#F8F6F1"),
        ]),
    ]))

    story.append(order_table)

    document.build(story)
    output.seek(0)

    filename = (
        f"shristi_sales_report_"
        f"{report['start_date']}_to_{report['end_date']}.pdf"
    )

    response = HttpResponse(
        output.getvalue(),
        content_type="application/pdf",
    )

    response["Content-Disposition"] = (
        f'attachment; filename="{filename}"'
    )

    return response