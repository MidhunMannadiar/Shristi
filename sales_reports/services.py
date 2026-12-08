
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo
from collections import defaultdict

from django.conf import settings
from django.db.models import Sum
from django.utils import timezone

from orders.models import Order, OrderItem


ZERO = Decimal("0.00")


# ==========================================================
# TIMEZONE
# ==========================================================

def get_report_timezone():
    return ZoneInfo(settings.TIME_ZONE)


# ==========================================================
# REPORT PERIOD
# ==========================================================

def get_report_period(period, start_date=None, end_date=None):
    """
    Returns the start and end dates for the selected report period.
    All dates follow the configured project timezone.
    """

    today = timezone.localdate()

    if period == "daily":
        start = today
        end = today

    elif period == "weekly":
        start = today - timedelta(days=today.weekday())
        end = start + timedelta(days=6)

    elif period == "monthly":
        start = today.replace(day=1)

        if today.month == 12:
            next_month = date(today.year + 1, 1, 1)
        else:
            next_month = date(today.year, today.month + 1, 1)

        end = next_month - timedelta(days=1)

    elif period == "yearly":
        start = date(today.year, 1, 1)
        end = date(today.year, 12, 31)

    elif period == "custom":

        if not start_date or not end_date:
            raise ValueError(
                "Please select both start and end dates."
            )

        try:
            start = date.fromisoformat(start_date)
            end = date.fromisoformat(end_date)

        except (TypeError, ValueError):
            raise ValueError(
                "Please enter valid dates."
            )

        if start > end:
            raise ValueError(
                "Start date cannot be after end date."
            )

        if end > today:
            raise ValueError(
                "End date cannot be in the future."
            )

    else:
        raise ValueError("Invalid report period.")

    if start > today:
        raise ValueError(
            "The selected date cannot be in the future."
        )

    return start, end


# ==========================================================
# PAID SALES ORDERS
# ==========================================================

def get_paid_sales_orders(start_date, end_date):
    """
    Only successfully paid orders are included.

    Excluded:
    - Cancelled orders
    - Returned orders
    - Refunded orders
    - Refund-pending orders
    - Unpaid orders

    COD orders are included only after payment is confirmed.
    """

    report_timezone = get_report_timezone()

    start_datetime = datetime.combine(
        start_date,
        time.min,
        tzinfo=report_timezone,
    )

    end_datetime = datetime.combine(
        end_date + timedelta(days=1),
        time.min,
        tzinfo=report_timezone,
    )

    return (
        Order.objects.filter(
            payment_status=Order.PaymentStatus.PAID,
            order_date__gte=start_datetime,
            order_date__lt=end_datetime,
        )
        .exclude(
            status__in=[
                Order.OrderStatus.CANCELLED,
                Order.OrderStatus.RETURNED,
            ]
        )
        .select_related("user", "coupon")
        .order_by("-order_date")
    )


# ==========================================================
# CUSTOMER NAME
# ==========================================================

def get_customer_name(order):
    """
    Safely gets the customer name from the custom user model.
    """

    full_name = ""

    if hasattr(order.user, "get_full_name"):
        full_name = order.user.get_full_name()

    if not full_name:
        full_name = getattr(
            order.user,
            "email",
            "",
        )

    if not full_name:
        full_name = str(order.user)

    return full_name


# ==========================================================
# CHART GROUPING
# ==========================================================

def get_chart_grouping(start_date, end_date):
    """
    Automatically chooses a suitable chart grouping.

    One day       -> Hourly
    Up to 31 days -> Daily
    Up to 120 days -> Weekly
    More than 120 days -> Monthly
    """

    total_days = (end_date - start_date).days + 1

    if total_days == 1:
        return "hourly"

    elif total_days <= 31:
        return "daily"

    elif total_days <= 120:
        return "weekly"

    return "monthly"


def get_chart_bucket(order_date, grouping):
    """
    Returns the chart bucket key for an order.
    """

    if grouping == "hourly":
        return order_date.hour

    elif grouping == "daily":
        return order_date.date()

    elif grouping == "weekly":
        local_date = order_date.date()

        return (
            local_date
            - timedelta(days=local_date.weekday())
        )

    elif grouping == "monthly":
        return (
            order_date.year,
            order_date.month,
        )


def get_chart_labels(start_date, end_date, grouping):
    """
    Creates all chart labels, including periods with zero sales.
    """

    labels = []
    bucket_keys = []

    if grouping == "hourly":

        for hour in range(24):
            bucket_keys.append(hour)

            labels.append(
                datetime.strptime(
                    str(hour),
                    "%H",
                ).strftime("%I %p").lstrip("0")
            )

    elif grouping == "daily":

        current_date = start_date

        while current_date <= end_date:
            bucket_keys.append(current_date)

            labels.append(
                current_date.strftime("%d %b")
            )

            current_date += timedelta(days=1)

    elif grouping == "weekly":

        current_date = (
            start_date
            - timedelta(days=start_date.weekday())
        )

        while current_date <= end_date:

            bucket_keys.append(current_date)

            week_end = current_date + timedelta(days=6)

            labels.append(
                f"{current_date.strftime('%d %b')} - "
                f"{week_end.strftime('%d %b')}"
            )

            current_date += timedelta(days=7)

    elif grouping == "monthly":

        current_year = start_date.year
        current_month = start_date.month

        while (
            current_year < end_date.year
            or (
                current_year == end_date.year
                and current_month <= end_date.month
            )
        ):

            bucket_keys.append(
                (current_year, current_month)
            )

            labels.append(
                date(
                    current_year,
                    current_month,
                    1,
                ).strftime("%b %Y")
            )

            if current_month == 12:
                current_month = 1
                current_year += 1
            else:
                current_month += 1

    return bucket_keys, labels


# ==========================================================
# SALES CHART DATA
# ==========================================================

def build_sales_charts(orders, start_date, end_date):
    """
    Generates actual sales chart data from paid orders.

    Returns:
    - Sales revenue trend
    - Order count trend
    - Discount breakdown
    """

    grouping = get_chart_grouping(
        start_date,
        end_date,
    )

    bucket_keys, labels = get_chart_labels(
        start_date,
        end_date,
        grouping,
    )

    sales_by_bucket = defaultdict(
        lambda: ZERO
    )

    orders_by_bucket = defaultdict(int)

    for order in orders:

        local_order_date = timezone.localtime(
            order.order_date,
            get_report_timezone(),
        )

        bucket = get_chart_bucket(
            local_order_date,
            grouping,
        )

        sales_by_bucket[bucket] += (
            order.grand_total or ZERO
        )

        orders_by_bucket[bucket] += 1

    sales_values = [
        float(sales_by_bucket[key])
        for key in bucket_keys
    ]

    order_values = [
        orders_by_bucket[key]
        for key in bucket_keys
    ]

    total_coupon_discount = sum(
        (
            order.coupon_discount or ZERO
            for order in orders
        ),
        ZERO,
    )

    total_discount = sum(
        (
            order.discount_total or ZERO
            for order in orders
        ),
        ZERO,
    )

    total_other_discount = max(
        total_discount - total_coupon_discount,
        ZERO,
    )

    return {
        "grouping": grouping,

        "sales": {
            "labels": labels,
            "values": sales_values,
        },

        "orders": {
            "labels": labels,
            "values": order_values,
        },

        "discounts": {
            "labels": [
                "Coupon Discounts",
                "Other Discounts",
            ],

            "values": [
                float(total_coupon_discount),
                float(total_other_discount),
            ],
        },
    }


# ==========================================================
# MAIN SALES REPORT
# ==========================================================

def build_sales_report(start_date, end_date):
    """
    Calculates report totals, order details and chart data.
    """

    orders = get_paid_sales_orders(
        start_date,
        end_date,
    )

    # Evaluate orders once and reuse them for calculations.
    order_list = list(orders)

    # ------------------------------------------------------
    # SALES TOTALS
    # ------------------------------------------------------

    totals = orders.aggregate(
        original_amount=Sum("original_total"),
        total_discount=Sum("discount_total"),
        coupon_discount=Sum("coupon_discount"),
        product_total=Sum("product_total"),
        shipping_total=Sum("shipping_charge"),
        sales_amount=Sum("grand_total"),
        wallet_used=Sum("wallet_amount_used"),
    )

    original_amount = (
        totals["original_amount"] or ZERO
    )

    total_discount = (
        totals["total_discount"] or ZERO
    )

    coupon_discount = (
        totals["coupon_discount"] or ZERO
    )

    product_total = (
        totals["product_total"] or ZERO
    )

    shipping_total = (
        totals["shipping_total"] or ZERO
    )

    sales_amount = (
        totals["sales_amount"] or ZERO
    )

    wallet_used = (
        totals["wallet_used"] or ZERO
    )

    other_discount = max(
        total_discount - coupon_discount,
        ZERO,
    )

    # ------------------------------------------------------
    # ORDER COUNT
    # ------------------------------------------------------

    order_count = len(order_list)

    # ------------------------------------------------------
    # UNITS SOLD
    # ------------------------------------------------------

    order_ids = [
        order.pk
        for order in order_list
    ]

    if order_ids:

        order_items = OrderItem.objects.filter(
            order_id__in=order_ids
        ).aggregate(
            total_quantity=Sum("quantity")
        )

        units_sold = (
            order_items["total_quantity"] or 0
        )

    else:
        units_sold = 0

    # ------------------------------------------------------
    # ORDER DETAILS
    # ------------------------------------------------------

    order_details = []

    for order in order_list:

        order_details.append({
            "order": order,

            "order_id": order.order_id,

            "date": timezone.localtime(
                order.order_date,
                get_report_timezone(),
            ),

            "customer": get_customer_name(order),

            "coupon_code": order.coupon_code or "-",

            "original_amount": (
                order.original_total or ZERO
            ),

            "coupon_discount": (
                order.coupon_discount or ZERO
            ),

            "other_discount": max(
                (order.discount_total or ZERO)
                - (order.coupon_discount or ZERO),
                ZERO,
            ),

            "total_discount": (
                order.discount_total or ZERO
            ),

            "shipping_charge": (
                order.shipping_charge or ZERO
            ),

            "grand_total": (
                order.grand_total or ZERO
            ),

            "wallet_used": (
                order.wallet_amount_used or ZERO
            ),

            "payment_method": (
                order.payment_method or "-"
            ),
        })

    # ------------------------------------------------------
    # CHART DATA
    # ------------------------------------------------------

    charts = build_sales_charts(
        order_list,
        start_date,
        end_date,
    )

    # ------------------------------------------------------
    # FINAL REPORT
    # ------------------------------------------------------

    return {
        "start_date": start_date,
        "end_date": end_date,

        "order_count": order_count,
        "units_sold": units_sold,

        "original_amount": original_amount,
        "coupon_discount": coupon_discount,
        "other_discount": other_discount,
        "total_discount": total_discount,

        "product_total": product_total,
        "shipping_total": shipping_total,
        "sales_amount": sales_amount,
        "wallet_used": wallet_used,

        "orders": order_details,

        # New chart data
        "charts": charts,
    }
