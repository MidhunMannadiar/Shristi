from django.contrib import messages
from django.shortcuts import render, redirect

from accounts.views import admin_required

from .services import (
    get_report_period,
    build_sales_report,
)

from .exports import (
    create_excel_response,
    create_pdf_response,
)


def get_report_from_request(request):
    period = request.GET.get("period", "daily")

    start_date_input = request.GET.get("start_date")
    end_date_input = request.GET.get("end_date")

    start_date, end_date = get_report_period(
        period=period,
        start_date=start_date_input,
        end_date=end_date_input,
    )

    report = build_sales_report(start_date, end_date)

    return report, period


@admin_required
def sales_report(request):
    period = request.GET.get("period", "daily")

    try:
        report, period = get_report_from_request(request)

    except ValueError as error:
        messages.error(request, str(error))

        return redirect("sales_reports:sales_report")

    context = {
        "report": report,
        "period": period,
        "start_date": report["start_date"].isoformat(),
        "end_date": report["end_date"].isoformat(),
    }

    return render(
        request,
        "sales_reports/sales_report.html",
        context,
    )


@admin_required
def download_sales_report_excel(request):
    try:
        report, period = get_report_from_request(request)

    except ValueError as error:
        messages.error(request, str(error))
        return redirect("sales_reports:sales_report")

    return create_excel_response(report)


@admin_required
def download_sales_report_pdf(request):
    try:
        report, period = get_report_from_request(request)

    except ValueError as error:
        messages.error(request, str(error))
        return redirect("sales_reports:sales_report")

    return create_pdf_response(report)