
from decimal import Decimal, ROUND_HALF_UP
from io import BytesIO
from html import escape as html_escape

from django import forms
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import (
    Count,
    Q,
    Sum,
    F,
    ExpressionWrapper,
    DecimalField,
)
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from products.models import Product, InventoryTransaction
from accounts.views import admin_required

from .models import Order, OrderItem, OrderRequest

from wallet.models import Wallet
from wallet.services import refund_wallet

from offers.referrals import reward_referral_for_delivered_order

from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import (
    SimpleDocTemplate,
    Paragraph,
    Spacer,
    Table,
    TableStyle,
)


# =========================================================
# COMMON HELPERS
# =========================================================

def calculate_item_refund(order, order_item, quantity):
    """Calculate the refund for the requested product quantity."""

    quantity = int(quantity)

    if quantity <= 0:
        return Decimal("0.00")

    unit_price = Decimal(str(order_item.selling_price))
    item_amount = unit_price * quantity

    product_total = Decimal(str(order.product_total or 0))
    coupon_discount = Decimal(str(order.coupon_discount or 0))

    if product_total > 0 and coupon_discount > 0:
        allocated_discount = (
            coupon_discount * item_amount / product_total
        )
    else:
        allocated_discount = Decimal("0.00")

    refund_amount = max(
        item_amount - allocated_discount,
        Decimal("0.00")
    )

    return refund_amount.quantize(
        Decimal("0.01"),
        rounding=ROUND_HALF_UP
    )


def refund_request_to_wallet(customer_request):
    """Credit an individual cancellation or return refund."""

    if customer_request.refunded_at:
        return False

    order = customer_request.order

    if order.payment_status not in [
        Order.PaymentStatus.PAID,
        Order.PaymentStatus.REFUND_PENDING,
    ]:
        raise ValidationError(
            "This order is not eligible for a wallet refund."
        )

    amount = Decimal(
        str(customer_request.refund_amount or 0)
    )

    if amount <= 0:
        raise ValidationError(
            "The refund amount must be greater than zero."
        )

    wallet, created = Wallet.objects.get_or_create(
        user=order.user
    )

    reference = (
        f"ORDER_ITEM_{customer_request.request_type.upper()}"
        f"_REFUND_{customer_request.pk}"
    )

    refund_wallet(
        wallet_id=wallet.pk,
        amount=amount,
        reference=reference,
        description=(
            f"{customer_request.get_request_type_display()} "
            f"refund for {customer_request.order_item.product_name} "
            f"in order {order.order_id} "
            f"(Qty: {customer_request.quantity})"
        ),
    )

    customer_request.refunded_at = timezone.now()
    customer_request.save(update_fields=["refunded_at"])

    return True


def get_item_available_quantity(order_item):
    """
    Quantity available for another cancellation or return request.

    Pending return quantities are reserved to prevent duplicate
    requests for the same units.
    """

    pending_return_quantity = (
        OrderRequest.objects.filter(
            order_item=order_item,
            request_type=OrderRequest.RequestType.RETURN,
            status=OrderRequest.RequestStatus.PENDING,
        ).aggregate(total=Sum("quantity"))["total"] or 0
    )

    return max(
        0,
        order_item.quantity
        - order_item.cancelled_quantity
        - order_item.returned_quantity
        - pending_return_quantity
    )


def get_item_image_url(item):
    """Build the product image URL from the stored snapshot."""

    if not item.product_image:
        return ""

    media_url = settings.MEDIA_URL or "/media/"
    image_value = item.product_image.strip()

    if image_value.startswith(
        ("http://", "https://", "//")
    ):
        return image_value

    if image_value.startswith(media_url):
        return image_value

    return (
        f"{media_url.rstrip('/')}/"
        f"{image_value.lstrip('/')}"
    )


def get_tracking_steps():
    return [
        {
            "status": OrderItem.ItemStatus.PENDING,
            "label": "Order Placed",
            "icon": "fa-bag-shopping",
        },
        {
            "status": OrderItem.ItemStatus.CONFIRMED,
            "label": "Confirmed",
            "icon": "fa-box-open",
        },
        {
            "status": OrderItem.ItemStatus.PROCESSING,
            "label": "Processing",
            "icon": "fa-box",
        },
        {
            "status": OrderItem.ItemStatus.SHIPPED,
            "label": "Shipped",
            "icon": "fa-truck",
        },
        {
            "status": OrderItem.ItemStatus.OUT_FOR_DELIVERY,
            "label": "Out for Delivery",
            "icon": "fa-truck-fast",
        },
        {
            "status": OrderItem.ItemStatus.DELIVERED,
            "label": "Delivered",
            "icon": "fa-house-circle-check",
        },
    ]


def update_item_terminal_status(order_item):
    """
    Update the item status when all its units have been
    cancelled or returned.

    Partial cancellation/return does not change the status
    of the remaining units.
    """

    if order_item.remaining_quantity > 0:
        return

    if order_item.returned_quantity > 0:
        order_item.status = OrderItem.ItemStatus.RETURNED
    else:
        order_item.status = OrderItem.ItemStatus.CANCELLED

    order_item.save(update_fields=["status"])


def update_order_terminal_status(order):
    """
    Synchronize the parent order's summary status from its items.
    """

    items = list(order.items.all())

    if not items:
        return

    active_items = [
        item for item in items
        if item.remaining_quantity > 0
    ]

    if not active_items:

        if any(item.returned_quantity > 0 for item in items):
            new_status = Order.OrderStatus.RETURNED
        else:
            new_status = Order.OrderStatus.CANCELLED

    else:

        status_priority = [
            OrderItem.ItemStatus.PENDING,
            OrderItem.ItemStatus.CONFIRMED,
            OrderItem.ItemStatus.PROCESSING,
            OrderItem.ItemStatus.SHIPPED,
            OrderItem.ItemStatus.OUT_FOR_DELIVERY,
            OrderItem.ItemStatus.DELIVERED,
        ]

        active_statuses = [
            item.status for item in active_items
        ]

        new_status = min(
            active_statuses,
            key=lambda status: (
                status_priority.index(status)
                if status in status_priority
                else 0
            )
        )

    if order.status != new_status:
        order.status = new_status
        order.save(update_fields=["status", "updated_at"])

    all_remaining_delivered = all(
        item.status == OrderItem.ItemStatus.DELIVERED
        or item.remaining_quantity == 0
        for item in items
    )

    if (
        all_remaining_delivered
        and order.payment_method == Order.PaymentMethod.CASH_ON_DELIVERY
        and order.payment_status == Order.PaymentStatus.PENDING
    ):
        order.payment_status = Order.PaymentStatus.PAID
        order.save(update_fields=["payment_status", "updated_at"])

    reward_referral_for_delivered_order(order)


def restock_order_item(
    order,
    customer_request,
    admin_user,
    transaction_type,
):
    """Restock only the quantity associated with one request."""

    order_item = customer_request.order_item

    if not order_item or not order_item.product_id:
        return False

    already_processed = InventoryTransaction.objects.filter(
        order_request=customer_request,
        transaction_type=transaction_type,
    ).exists()

    if already_processed:
        return False

    product = (
        Product.objects
        .select_for_update()
        .filter(pk=order_item.product_id)
        .first()
    )

    if not product:
        return False

    quantity = customer_request.quantity

    if quantity <= 0:
        return False

    stock_before = product.stock
    stock_after = stock_before + quantity

    product.stock = stock_after
    product.save(update_fields=["stock", "updated_at"])

    InventoryTransaction.objects.create(
        product=product,
        order=order,
        order_item=order_item,
        order_request=customer_request,
        transaction_type=transaction_type,
        quantity=quantity,
        stock_before=stock_before,
        stock_after=stock_after,
        note=(
            f"{customer_request.get_request_type_display()} "
            f"restock for order {order.order_id}. "
            f"Quantity: {quantity}."
        ),
        created_by=admin_user,
    )

    return True


# =========================================================
# ADMIN ORDER LIST
# =========================================================

@admin_required
def admin_order_list(request):

    search_query = request.GET.get("q", "").strip()
    sort_by = request.GET.get("sort", "latest")

    delivery_status = request.GET.get(
        "delivery_status", ""
    ).strip()

    payment_status = request.GET.get(
        "payment_status", ""
    ).strip()

    delivery_status_choices = Order._meta.get_field(
        "status"
    ).choices

    payment_status_choices = Order._meta.get_field(
        "payment_status"
    ).choices

    valid_delivery_statuses = {
        value for value, label in delivery_status_choices
    }

    valid_payment_statuses = {
        value for value, label in payment_status_choices
    }

    orders = (
        Order.objects
        .select_related("user")
        .prefetch_related("items")
        .annotate(
            pending_request_count=Count(
                "customer_requests",
                filter=Q(
                    customer_requests__status=(
                        OrderRequest.RequestStatus.PENDING
                    )
                ),
                distinct=True,
            )
        )
    )

    if search_query:
        orders = orders.filter(
            Q(order_id__icontains=search_query)
            | Q(items__product_name__icontains=search_query)
            | Q(full_name__icontains=search_query)
            | Q(user__email__icontains=search_query)
            | Q(phone_number__icontains=search_query)
        ).distinct()

    if delivery_status in valid_delivery_statuses:
        orders = orders.filter(status=delivery_status)
    else:
        delivery_status = ""

    if payment_status in valid_payment_statuses:
        orders = orders.filter(payment_status=payment_status)
    else:
        payment_status = ""

    sort_options = {
        "latest": "-order_date",
        "oldest": "order_date",
        "total_high": "-grand_total",
        "total_low": "grand_total",
        "customer_az": "full_name",
        "customer_za": "-full_name",
    }

    if sort_by not in sort_options:
        sort_by = "latest"

    orders = orders.order_by(
        sort_options[sort_by],
        "-order_date",
        "-pk",
    )

    total_orders = orders.count()
    all_orders_count = Order.objects.count()

    paginator = Paginator(orders, 6)
    page_obj = paginator.get_page(request.GET.get("page"))

    for order in page_obj.object_list:

        items = list(order.items.all())

        order.first_item = items[0] if items else None
        order.item_count = len(items)
        order.additional_item_count = max(len(items) - 1, 0)

        order.first_item_image_url = (
            get_item_image_url(order.first_item)
            if order.first_item else ""
        )

    pagination_links = []

    for page_number in paginator.page_range:
        query_params = request.GET.copy()
        query_params["page"] = page_number

        pagination_links.append({
            "number": page_number,
            "url": query_params.urlencode(),
        })

    previous_page_url = ""
    next_page_url = ""

    if page_obj.has_previous():
        query_params = request.GET.copy()
        query_params["page"] = page_obj.previous_page_number()
        previous_page_url = query_params.urlencode()

    if page_obj.has_next():
        query_params = request.GET.copy()
        query_params["page"] = page_obj.next_page_number()
        next_page_url = query_params.urlencode()

    context = {
        "orders": page_obj.object_list,
        "page_obj": page_obj,
        "search_query": search_query,
        "sort_by": sort_by,
        "delivery_status": delivery_status,
        "payment_status": payment_status,
        "delivery_status_choices": delivery_status_choices,
        "payment_status_choices": payment_status_choices,
        "total_orders": total_orders,
        "all_orders_count": all_orders_count,
        "pagination_links": pagination_links,
        "previous_page_url": previous_page_url,
        "next_page_url": next_page_url,
    }

    return render(
        request,
        "shristi_admin/order_list.html",
        context
    )


# =========================================================
# ADMIN ORDER DETAIL
# =========================================================

@admin_required
def admin_order_detail(request, order_id):

    order = get_object_or_404(
        Order.objects
        .select_related("user")
        .prefetch_related("items", "customer_requests"),
        order_id=order_id
    )

    if request.method == "POST":

        action = request.POST.get("action", "")

        # UPDATE INDIVIDUAL ITEM STATUS AND TRACKING

        if action == "update_item_status":

            item_id = request.POST.get("item_id")
            new_status = request.POST.get("status", "").strip()

            valid_statuses = dict(OrderItem.ItemStatus.choices)

            if not item_id or new_status not in valid_statuses:
                messages.error(
                    request,
                    "Please select a valid product and delivery status."
                )
                return redirect(
                    "orders:admin_order_detail",
                    order_id=order.order_id
                )

            try:
                estimated_date = request.POST.get(
                    "estimated_delivery_date", ""
                ).strip()

                with transaction.atomic():

                    locked_order = get_object_or_404(
                        Order.objects.select_for_update(),
                        order_id=order_id
                    )

                    item = get_object_or_404(
                        OrderItem.objects.select_for_update(),
                        pk=item_id,
                        order=locked_order
                    )

                    if item.remaining_quantity <= 0:
                        raise ValidationError(
                            "This product has no remaining units to deliver."
                        )

                    if item.status in [
                        OrderItem.ItemStatus.CANCELLED,
                        OrderItem.ItemStatus.RETURNED,
                    ]:
                        raise ValidationError(
                            "A cancelled or returned product cannot be shipped."
                        )

                    progression = [
                        OrderItem.ItemStatus.PENDING,
                        OrderItem.ItemStatus.CONFIRMED,
                        OrderItem.ItemStatus.PROCESSING,
                        OrderItem.ItemStatus.SHIPPED,
                        OrderItem.ItemStatus.OUT_FOR_DELIVERY,
                        OrderItem.ItemStatus.DELIVERED,
                    ]

                    if new_status not in progression:
                        raise ValidationError(
                            "Cancellation and return statuses must be "
                            "managed through their respective request workflows."
                        )

                    if (
                        item.status in progression
                        and progression.index(new_status)
                        < progression.index(item.status)
                    ):
                        raise ValidationError(
                            "The product delivery status cannot move backwards."
                        )

                    item.status = new_status

                    item.tracking_number = request.POST.get(
                        "tracking_number", ""
                    ).strip()

                    item.shipping_carrier = request.POST.get(
                        "shipping_carrier", ""
                    ).strip()

                    if estimated_date:
                        from datetime import date
                        item.estimated_delivery_date = date.fromisoformat(
                            estimated_date
                        )
                    else:
                        item.estimated_delivery_date = None

                    now = timezone.now()

                    if (
                        new_status == OrderItem.ItemStatus.SHIPPED
                        and not item.shipped_at
                    ):
                        item.shipped_at = now

                    if (
                        new_status == OrderItem.ItemStatus.DELIVERED
                        and not item.delivered_at
                    ):
                        item.delivered_at = now

                    item.save(
                        update_fields=[
                            "status",
                            "tracking_number",
                            "shipping_carrier",
                            "estimated_delivery_date",
                            "shipped_at",
                            "delivered_at",
                        ]
                    )

                    update_order_terminal_status(locked_order)

                messages.success(
                    request,
                    (
                        f"{item.product_name} delivery status updated to "
                        f"{valid_statuses[new_status]}."
                    )
                )

            except (ValidationError, ValueError) as error:
                messages.error(request, str(error))

            return redirect(
                "orders:admin_order_detail",
                order_id=order.order_id
            )

        # COMPLETE INDIVIDUAL WALLET REFUND

        if action == "complete_refund":

            request_id = request.POST.get("request_id")

            if not request_id:
                messages.error(request, "Invalid return request.")
                return redirect(
                    "orders:admin_order_detail",
                    order_id=order.order_id
                )

            try:
                with transaction.atomic():

                    customer_request = get_object_or_404(
                        OrderRequest.objects
                        .select_for_update()
                        .select_related("order", "order_item"),
                        pk=request_id,
                        order=order,
                        request_type=OrderRequest.RequestType.RETURN,
                        status=OrderRequest.RequestStatus.APPROVED,
                    )

                    if customer_request.refunded_at:
                        messages.info(
                            request,
                            "This item refund has already been completed."
                        )
                    else:
                        refund_request_to_wallet(customer_request)

                        messages.success(
                            request,
                            (
                                f"₹{customer_request.refund_amount:.2f} "
                                "has been credited to the customer's "
                                "Shristi Wallet."
                            )
                        )

            except ValidationError as error:
                messages.error(request, str(error))

            return redirect(
                "orders:admin_order_detail",
                order_id=order.order_id
            )

        # APPROVE OR REJECT INDIVIDUAL RETURN REQUEST

        request_id = request.POST.get("request_id")
        decision = request.POST.get("decision")

        if request_id or decision:

            if (
                not request_id
                or decision not in ["approve", "reject"]
            ):
                messages.error(request, "Invalid return request.")
                return redirect(
                    "orders:admin_order_detail",
                    order_id=order.order_id
                )

            admin_note = request.POST.get(
                "admin_note", ""
            ).strip()

            try:
                with transaction.atomic():

                    locked_order = get_object_or_404(
                        Order.objects.select_for_update(),
                        order_id=order_id
                    )

                    customer_request = get_object_or_404(
                        OrderRequest.objects
                        .select_for_update()
                        .select_related("order_item"),
                        pk=request_id,
                        order=locked_order,
                        request_type=OrderRequest.RequestType.RETURN,
                        status=OrderRequest.RequestStatus.PENDING,
                    )

                    order_item = customer_request.order_item

                    if not order_item:
                        raise ValidationError(
                            "The product associated with this request "
                            "could not be found."
                        )

                    if decision == "approve":

                        if order_item.status != (
                            OrderItem.ItemStatus.DELIVERED
                        ):
                            raise ValidationError(
                                "Only delivered products can be returned."
                            )

                        if locked_order.payment_status != (
                            Order.PaymentStatus.PAID
                        ):
                            raise ValidationError(
                                "The order must be marked as Paid "
                                "before approving a return."
                            )

                        available_for_this_request = (
                            get_item_available_quantity(order_item)
                            + customer_request.quantity
                        )

                        if (
                            customer_request.quantity
                            > available_for_this_request
                        ):
                            raise ValidationError(
                                "The requested quantity is no longer available."
                            )

                        customer_request.refund_amount = (
                            calculate_item_refund(
                                locked_order,
                                order_item,
                                customer_request.quantity,
                            )
                        )

                        order_item.returned_quantity += (
                            customer_request.quantity
                        )

                        customer_request.status = (
                            OrderRequest.RequestStatus.APPROVED
                        )

                        customer_request.admin_note = admin_note
                        customer_request.reviewed_by = request.user
                        customer_request.reviewed_at = timezone.now()

                        customer_request.save(
                            update_fields=[
                                "status",
                                "refund_amount",
                                "admin_note",
                                "reviewed_by",
                                "reviewed_at",
                            ]
                        )

                        update_item_terminal_status(order_item)

                        order_item.save(
                            update_fields=[
                                "returned_quantity",
                                "status",
                            ]
                        )

                        restock_order_item(
                            order=locked_order,
                            customer_request=customer_request,
                            admin_user=request.user,
                            transaction_type=(
                                InventoryTransaction.TransactionType
                                .RETURN_RESTOCK
                            ),
                        )

                        update_order_terminal_status(locked_order)

                    else:

                        customer_request.status = (
                            OrderRequest.RequestStatus.REJECTED
                        )

                        customer_request.admin_note = admin_note
                        customer_request.reviewed_by = request.user
                        customer_request.reviewed_at = timezone.now()

                        customer_request.save(
                            update_fields=[
                                "status",
                                "admin_note",
                                "reviewed_by",
                                "reviewed_at",
                            ]
                        )

            except ValidationError as error:
                messages.error(request, str(error))
                return redirect(
                    "orders:admin_order_detail",
                    order_id=order.order_id
                )

            messages.success(
                request,
                (
                    "Return request approved. Complete the "
                    "item-specific wallet refund when ready."
                    if decision == "approve"
                    else "Return request rejected."
                )
            )

            return redirect(
                "orders:admin_order_detail",
                order_id=order.order_id
            )

        # PAYMENT STATUS UPDATE

        if "payment_status" in request.POST:

            new_payment_status = request.POST.get(
                "payment_status", ""
            )

            payment_status_choices = dict(
                Order.PaymentStatus.choices
            )

            if new_payment_status not in payment_status_choices:
                messages.error(
                    request,
                    "Please select a valid payment status."
                )

            elif order.payment_status == new_payment_status:
                messages.info(
                    request,
                    "The payment status is already set to this value."
                )

            elif new_payment_status == Order.PaymentStatus.REFUNDED:
                messages.error(
                    request,
                    "Use the individual Complete Wallet Refund "
                    "action to credit a customer's wallet."
                )

            else:
                order.payment_status = new_payment_status
                order.save(
                    update_fields=["payment_status", "updated_at"]
                )

                reward_referral_for_delivered_order(order)

                messages.success(
                    request,
                    "Payment status updated to "
                    f"{payment_status_choices[new_payment_status]}."
                )

            return redirect(
                "orders:admin_order_detail",
                order_id=order.order_id
            )

        # LEGACY PARENT STATUS UPDATE

        new_status = request.POST.get("status", "")

        status_choices = dict(Order.OrderStatus.choices)

        if new_status not in status_choices:
            messages.error(
                request,
                "Please select a valid order status."
            )

        else:

            item_status_map = {
                Order.OrderStatus.PENDING:
                    OrderItem.ItemStatus.PENDING,
                Order.OrderStatus.CONFIRMED:
                    OrderItem.ItemStatus.CONFIRMED,
                Order.OrderStatus.PROCESSING:
                    OrderItem.ItemStatus.PROCESSING,
                Order.OrderStatus.SHIPPED:
                    OrderItem.ItemStatus.SHIPPED,
                Order.OrderStatus.OUT_FOR_DELIVERY:
                    OrderItem.ItemStatus.OUT_FOR_DELIVERY,
                Order.OrderStatus.DELIVERED:
                    OrderItem.ItemStatus.DELIVERED,
            }

            if new_status in item_status_map:

                with transaction.atomic():

                    locked_order = get_object_or_404(
                        Order.objects.select_for_update(),
                        order_id=order_id
                    )

                    for item in locked_order.items.select_for_update():

                        if item.remaining_quantity <= 0:
                            continue

                        item.status = item_status_map[new_status]

                        if (
                            new_status == Order.OrderStatus.SHIPPED
                            and not item.shipped_at
                        ):
                            item.shipped_at = timezone.now()

                        if (
                            new_status == Order.OrderStatus.DELIVERED
                            and not item.delivered_at
                        ):
                            item.delivered_at = timezone.now()

                        item.save(
                            update_fields=[
                                "status",
                                "shipped_at",
                                "delivered_at",
                            ]
                        )

                    update_order_terminal_status(locked_order)

                messages.success(
                    request,
                    (
                        "All active product statuses updated to "
                        f"{status_choices[new_status]}."
                    )
                )

            else:
                messages.error(
                    request,
                    "Use individual product actions to cancel or return items."
                )

        return redirect(
            "orders:admin_order_detail",
            order_id=order.order_id
        )

    items = order.items.all()

    for item in items:
        item.product_image_url = get_item_image_url(item)

    context = {
        "order": order,
        "items": items,
        "status_choices": Order.OrderStatus.choices,
        "item_status_choices": OrderItem.ItemStatus.choices,
        "payment_status_choices": Order.PaymentStatus.choices,
        "customer_requests": order.customer_requests.all(),
        "pending_requests": (
            order.customer_requests.filter(
                request_type=OrderRequest.RequestType.RETURN,
                status=OrderRequest.RequestStatus.PENDING,
            ).select_related("order_item")
        ),
        "approved_return_requests": (
            order.customer_requests.filter(
                request_type=OrderRequest.RequestType.RETURN,
                status=OrderRequest.RequestStatus.APPROVED,
            ).select_related("order_item")
        ),
    }

    return render(
        request,
        "shristi_admin/order_detail.html",
        context
    )


# =========================================================
# CUSTOMER MY ORDERS - INDIVIDUAL PRODUCT ENTRIES
# =========================================================

@login_required(login_url="accounts:customer_login")
def customer_order_list(request):

    search_query = request.GET.get("q", "").strip()
    sort_by = request.GET.get("sort", "latest")

    delivery_status = request.GET.get(
        "delivery_status", ""
    ).strip()

    payment_status = request.GET.get(
        "payment_status", ""
    ).strip()

    delivery_status_choices = OrderItem._meta.get_field(
        "status"
    ).choices

    payment_status_choices = Order._meta.get_field(
        "payment_status"
    ).choices

    valid_delivery_statuses = {
        value for value, label in delivery_status_choices
    }

    valid_payment_statuses = {
        value for value, label in payment_status_choices
    }

    # Each OrderItem is one independent row.
    order_items = (
        OrderItem.objects
        .filter(order__user=request.user)
        .select_related("order", "product")
        .annotate(
            item_total=ExpressionWrapper(
                F("selling_price") * F("quantity"),
                output_field=DecimalField(
                    max_digits=12,
                    decimal_places=2,
                ),
            )
        )
    )

    if search_query:
        order_items = order_items.filter(
            Q(order__order_id__icontains=search_query)
            | Q(product_name__icontains=search_query)
        )

    if delivery_status in valid_delivery_statuses:
        order_items = order_items.filter(
            status=delivery_status
        )
    else:
        delivery_status = ""

    if payment_status in valid_payment_statuses:
        order_items = order_items.filter(
            order__payment_status=payment_status
        )
    else:
        payment_status = ""

    sort_options = {
        "latest": "-order__order_date",
        "oldest": "order__order_date",
        "total_high": "-item_total",
        "total_low": "item_total",
    }

    if sort_by not in sort_options:
        sort_by = "latest"

    order_items = order_items.order_by(
        sort_options[sort_by],
        "-order__order_date",
        "-pk",
    )

    total_items = order_items.count()

    paginator = Paginator(order_items, 6)
    page_obj = paginator.get_page(request.GET.get("page"))

    for order_item in page_obj.object_list:

        order_item.product_image_url = get_item_image_url(
            order_item
        )

        order_item.available_quantity = (
            get_item_available_quantity(order_item)
        )

    return render(
        request,
        "orders/my_orders.html",
        {
            "orders": page_obj.object_list,
            "page_obj": page_obj,
            "search_query": search_query,
            "sort_by": sort_by,
            "delivery_status": delivery_status,
            "payment_status": payment_status,
            "delivery_status_choices": delivery_status_choices,
            "payment_status_choices": payment_status_choices,
            "total_items": total_items,
            "total_orders": total_items,
        }
    )


# =========================================================
# CUSTOMER PARENT ORDER DETAILS
# =========================================================

@login_required(login_url="accounts:customer_login")
def customer_order_detail(request, order_id):

    order = get_object_or_404(
        Order.objects
        .filter(user=request.user)
        .prefetch_related("items", "customer_requests"),
        order_id=order_id
    )

    items = order.items.all()

    for item in items:
        item.product_image_url = get_item_image_url(item)
        item.available_quantity = get_item_available_quantity(item)

        item.pending_item_requests = item.requests.filter(
            status=OrderRequest.RequestStatus.PENDING
        )

    return render(
        request,
        "orders/customer_order_detail.html",
        {
            "order": order,
            "items": items,
            "customer_requests": order.customer_requests.all(),
        }
    )


# =========================================================
# CUSTOMER INDIVIDUAL PRODUCT DETAILS AND TRACKING
# =========================================================

@login_required(login_url="accounts:customer_login")
def customer_order_item_detail(request, order_id, item_id):

    order = get_object_or_404(
        Order,
        order_id=order_id,
        user=request.user
    )

    item = get_object_or_404(
        OrderItem.objects.select_related("order", "product"),
        pk=item_id,
        order=order
    )

    item.product_image_url = get_item_image_url(item)
    item.available_quantity = get_item_available_quantity(item)

    tracking_steps = get_tracking_steps()

    tracking_index = -1

    for index, step in enumerate(tracking_steps):
        if item.status == step["status"]:
            tracking_index = index
            break

    pending_cancel_request = item.requests.filter(
        request_type=OrderRequest.RequestType.CANCEL,
        status=OrderRequest.RequestStatus.PENDING,
    ).first()

    pending_return_request = item.requests.filter(
        request_type=OrderRequest.RequestType.RETURN,
        status=OrderRequest.RequestStatus.PENDING,
    ).first()

    latest_return_request = item.requests.filter(
        request_type=OrderRequest.RequestType.RETURN
    ).order_by("-created_at").first()

    return render(
        request,
        "orders/customer_order_item_detail.html",
        {
            "order": order,
            "item": item,
            "tracking_steps": tracking_steps,
            "tracking_index": tracking_index,
            "pending_cancel_request": pending_cancel_request,
            "pending_return_request": pending_return_request,
            "latest_return_request": latest_return_request,
            "customer_requests": item.requests.all(),
        }
    )


# =========================================================
# CUSTOMER CANCEL / RETURN REQUEST - ITEM SPECIFIC
# =========================================================

@login_required(login_url="accounts:customer_login")
def customer_order_request(
    request,
    order_id,
    request_type,
    item_id=None,
):

    order = get_object_or_404(
        Order,
        order_id=order_id,
        user=request.user
    )

    if request_type not in ["cancel", "return"]:
        messages.error(request, "Invalid order request.")
        return redirect("orders:my_orders")

    # Customer cancellation and return requests must always
    # identify one specific OrderItem.

    if item_id is None:
        messages.error(
            request,
            "Please select an individual product to cancel or return."
        )
        return redirect("orders:my_orders")

    selected_item = get_object_or_404(
        OrderItem.objects.select_related("order", "product"),
        pk=item_id,
        order=order
    )

    def item_redirect():
        return redirect(
            "orders:customer_order_item_detail",
            order_id=order.order_id,
            item_id=selected_item.pk
        )

    def check_item_eligibility(item, current_order=None):

        current_order = current_order or order

        if request_type == "cancel":

            if item.status not in [
                OrderItem.ItemStatus.PENDING,
                OrderItem.ItemStatus.CONFIRMED,
                OrderItem.ItemStatus.PROCESSING,
            ]:
                raise ValidationError(
                    f"{item.product_name} can no longer be cancelled."
                )

        elif request_type == "return":

            if item.status != OrderItem.ItemStatus.DELIVERED:
                raise ValidationError(
                    f"{item.product_name} must be delivered before return."
                )

            if current_order.payment_status != Order.PaymentStatus.PAID:
                raise ValidationError(
                    "Only paid orders can be returned."
                )

    try:
        check_item_eligibility(selected_item)

    except ValidationError as error:
        messages.error(request, str(error))
        return item_redirect()

    if request.method == "POST":

        selected_reason = request.POST.get(
            "reason", ""
        ).strip()

        custom_reason = request.POST.get(
            "custom_reason", ""
        ).strip()

        reason = (
            custom_reason
            if selected_reason == "Other"
            else selected_reason
        )

        if not reason:
            messages.error(
                request,
                "Please select or enter a reason."
            )
            return redirect(request.path)

        if len(reason) > 2000:
            messages.error(
                request,
                "The reason must be 2000 characters or less."
            )
            return redirect(request.path)

        return_image = None

        if request_type == "return":

            uploaded_image = request.FILES.get("return_image")

            if uploaded_image:

                if uploaded_image.size > 5 * 1024 * 1024:
                    messages.error(
                        request,
                        "Image size must be 5 MB or less."
                    )
                    return redirect(request.path)

                image_field = forms.ImageField(required=False)

                try:
                    cleaned_image = image_field.clean(
                        uploaded_image
                    )

                    if cleaned_image.image.format not in [
                        "JPEG",
                        "PNG",
                        "WEBP",
                    ]:
                        messages.error(
                            request,
                            "Please upload a JPG, PNG, or WEBP image."
                        )
                        return redirect(request.path)

                    return_image = cleaned_image

                except ValidationError:
                    messages.error(
                        request,
                        "Please upload a valid image file."
                    )
                    return redirect(request.path)

        try:

            with transaction.atomic():

                locked_order = get_object_or_404(
                    Order.objects.select_for_update(),
                    order_id=order_id,
                    user=request.user
                )

                item = get_object_or_404(
                    OrderItem.objects.select_for_update(),
                    pk=selected_item.pk,
                    order=locked_order
                )

                check_item_eligibility(
                    item,
                    current_order=locked_order
                )

                available_quantity = (
                    get_item_available_quantity(item)
                )

                if request_type == "cancel":

                    quantity = available_quantity

                else:

                    raw_quantity = request.POST.get(
                        f"quantity_{item.pk}",
                        "0"
                    ).strip()

                    try:
                        quantity = int(raw_quantity or 0)

                    except (TypeError, ValueError):
                        quantity = -1

                if quantity < 0:
                    raise ValidationError(
                        "Please enter a valid product quantity."
                    )

                if quantity == 0:
                    raise ValidationError(
                        "There are no eligible units available for this request."
                    )

                if quantity > available_quantity:
                    raise ValidationError(
                        (
                            f"Only {available_quantity} unit(s) of "
                            f"{item.product_name} are available "
                            "for this request."
                        )
                    )

                refund_amount = calculate_item_refund(
                    locked_order,
                    item,
                    quantity
                )

                if request_type == "cancel":

                    customer_request = OrderRequest.objects.create(
                        order=locked_order,
                        order_item=item,
                        quantity=quantity,
                        request_type=(
                            OrderRequest.RequestType.CANCEL
                        ),
                        reason=reason,
                        refund_amount=refund_amount,
                        status=(
                            OrderRequest.RequestStatus.APPROVED
                        ),
                        reviewed_by=request.user,
                        reviewed_at=timezone.now(),
                    )

                    item.cancelled_quantity += quantity

                    update_item_terminal_status(item)

                    item.save(
                        update_fields=[
                            "cancelled_quantity",
                            "status",
                        ]
                    )

                    restock_order_item(
                        order=locked_order,
                        customer_request=customer_request,
                        admin_user=request.user,
                        transaction_type=(
                            InventoryTransaction.TransactionType
                            .CANCELLATION_RESTOCK
                        ),
                    )

                    if locked_order.payment_status in [
                        Order.PaymentStatus.PAID,
                        Order.PaymentStatus.REFUND_PENDING,
                    ]:

                        refund_request_to_wallet(
                            customer_request
                        )

                    update_order_terminal_status(locked_order)

                    messages.success(
                        request,
                        (
                            f"{item.product_name} has been cancelled "
                            "successfully. All remaining eligible units "
                            "of this product were cancelled. Eligible "
                            "refunds have been credited to your "
                            "Shristi Wallet."
                        )
                    )

                else:

                    OrderRequest.objects.create(
                        order=locked_order,
                        order_item=item,
                        quantity=quantity,
                        request_type=(
                            OrderRequest.RequestType.RETURN
                        ),
                        reason=reason,
                        return_image=return_image,
                        refund_amount=refund_amount,
                        status=(
                            OrderRequest.RequestStatus.PENDING
                        ),
                    )

                    messages.success(
                        request,
                        (
                            f"Your return request for {item.product_name} "
                            "has been submitted successfully and is "
                            "waiting for admin approval."
                        )
                    )

        except ValidationError as error:

            messages.error(request, str(error))
            return item_redirect()

        return item_redirect()

    selected_item.available_for_request = (
        get_item_available_quantity(selected_item)
    )

    return render(
        request,
        "orders/order_request_form.html",
        {
            "order": order,
            "items": [selected_item],
            "order_items": [selected_item],
            "request_type": request_type,
            "selected_item": selected_item,
        }
    )


# =========================================================
# INDIVIDUAL PRODUCT INVOICE HELPERS
# =========================================================

def get_item_invoice_number(order, item):
    """
    Generate a unique invoice number for one product in an order.
    """

    return f"INV-{order.order_id}-{item.pk}"


def get_item_invoice_data(order, item):
    """
    Calculate invoice totals for one OrderItem.

    Coupon discount and shipping are allocated proportionally
    according to this item's selling-price subtotal.

    The invoice always uses the original purchased quantity,
    not the remaining quantity after cancellation or return.
    """

    money_places = Decimal("0.01")

    original_price = Decimal(str(item.original_price or 0))
    selling_price = Decimal(str(item.selling_price or 0))
    quantity = int(item.quantity or 0)

    original_subtotal = (
        original_price * quantity
    ).quantize(
        money_places,
        rounding=ROUND_HALF_UP
    )

    product_subtotal = (
        selling_price * quantity
    ).quantize(
        money_places,
        rounding=ROUND_HALF_UP
    )

    product_discount = max(
        original_subtotal - product_subtotal,
        Decimal("0.00")
    ).quantize(
        money_places,
        rounding=ROUND_HALF_UP
    )

    order_product_total = Decimal(
        str(order.product_total or 0)
    )

    order_coupon_discount = Decimal(
        str(order.coupon_discount or 0)
    )

    order_shipping_charge = Decimal(
        str(order.shipping_charge or 0)
    )

    if order_product_total > 0:

        allocation_ratio = (
            product_subtotal / order_product_total
        )

        coupon_discount = (
            order_coupon_discount * allocation_ratio
        ).quantize(
            money_places,
            rounding=ROUND_HALF_UP
        )

        shipping_charge = (
            order_shipping_charge * allocation_ratio
        ).quantize(
            money_places,
            rounding=ROUND_HALF_UP
        )

    else:

        coupon_discount = Decimal("0.00")
        shipping_charge = Decimal("0.00")

    coupon_discount = min(
        coupon_discount,
        product_subtotal
    )

    grand_total = max(
        product_subtotal
        - coupon_discount
        + shipping_charge,
        Decimal("0.00")
    ).quantize(
        money_places,
        rounding=ROUND_HALF_UP
    )

    return {
        "original_subtotal": original_subtotal,
        "product_discount": product_discount,
        "product_subtotal": product_subtotal,
        "coupon_discount": coupon_discount,
        "shipping_charge": shipping_charge,
        "grand_total": grand_total,
    }


# =========================================================
# CUSTOMER INDIVIDUAL PRODUCT INVOICE PREVIEW
# =========================================================

@login_required(login_url="accounts:customer_login")
def customer_invoice_preview(request, order_id, item_id):

    order_item = get_object_or_404(
        OrderItem.objects
        .select_related("order", "order__user"),
        pk=item_id,
        order__order_id=order_id,
        order__user=request.user,
    )

    order = order_item.order

    invoice_number = get_item_invoice_number(
        order,
        order_item
    )

    invoice_data = get_item_invoice_data(
        order,
        order_item
    )

    return render(
        request,
        "orders/customer_invoice.html",
        {
            "order": order,
            "item": order_item,
            "invoice_number": invoice_number,
            "invoice_data": invoice_data,
        }
    )


# =========================================================
# CUSTOMER INDIVIDUAL PRODUCT INVOICE PDF DOWNLOAD
# =========================================================

@login_required(login_url="accounts:customer_login")
def customer_invoice_pdf(request, order_id, item_id):

    order_item = get_object_or_404(
        OrderItem.objects
        .select_related("order", "order__user"),
        pk=item_id,
        order__order_id=order_id,
        order__user=request.user,
    )

    order = order_item.order

    invoice_number = get_item_invoice_number(
        order,
        order_item
    )

    invoice_data = get_item_invoice_data(
        order,
        order_item
    )

    buffer = BytesIO()

    document = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        rightMargin=18 * mm,
        leftMargin=18 * mm,
        topMargin=18 * mm,
        bottomMargin=18 * mm,
        title=f"Invoice {invoice_number}",
        author="Shristi",
    )

    styles = getSampleStyleSheet()

    brand_style = ParagraphStyle(
        "ShristiBrand",
        parent=styles["Title"],
        fontName="Helvetica-Bold",
        fontSize=24,
        leading=28,
        textColor=colors.HexColor("#755B46"),
        alignment=TA_LEFT,
        spaceAfter=4,
    )

    invoice_title_style = ParagraphStyle(
        "InvoiceTitle",
        parent=styles["Heading1"],
        fontName="Helvetica-Bold",
        fontSize=18,
        leading=22,
        textColor=colors.HexColor("#49382C"),
        alignment=TA_RIGHT,
    )

    normal_style = ParagraphStyle(
        "InvoiceNormal",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=9,
        leading=14,
        textColor=colors.HexColor("#49382C"),
    )

    small_style = ParagraphStyle(
        "InvoiceSmall",
        parent=normal_style,
        fontSize=8,
        leading=11,
        textColor=colors.HexColor("#755B46"),
    )

    heading_style = ParagraphStyle(
        "InvoiceSectionHeading",
        parent=styles["Heading2"],
        fontName="Helvetica-Bold",
        fontSize=10,
        leading=14,
        textColor=colors.HexColor("#755B46"),
        spaceAfter=6,
    )

    story = []

    # -----------------------------------------------------
    # INVOICE HEADER
    # -----------------------------------------------------

    header_data = [
        [
            Paragraph("SHRISTI", brand_style),
            Paragraph("PRODUCT INVOICE", invoice_title_style),
        ],
        [
            Paragraph(
                "Handcrafted pieces for your home",
                small_style
            ),
            Paragraph(
                (
                    f"<b>Invoice No:</b> "
                    f"{html_escape(invoice_number)}"
                ),
                normal_style
            ),
        ],
        [
            Paragraph(" ", normal_style),
            Paragraph(
                (
                    f"<b>Order No:</b> "
                    f"{html_escape(order.order_id)}"
                ),
                normal_style
            ),
        ],
        [
            Paragraph(" ", normal_style),
            Paragraph(
                (
                    f"<b>Invoice Date:</b> "
                    f"{order.order_date.strftime('%d %b %Y')}"
                ),
                normal_style
            ),
        ],
        [
            Paragraph(" ", normal_style),
            Paragraph(
                (
                    f"<b>Order Date:</b> "
                    f"{order.order_date.strftime('%d %b %Y, %I:%M %p')}"
                ),
                normal_style
            ),
        ],
    ]

    header_table = Table(
        header_data,
        colWidths=[85 * mm, 85 * mm]
    )

    header_table.setStyle(
        TableStyle([
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("ALIGN", (1, 0), (1, -1), "RIGHT"),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
        ])
    )

    story.append(header_table)
    story.append(Spacer(1, 10 * mm))

    # -----------------------------------------------------
    # CUSTOMER DETAILS
    # -----------------------------------------------------

    story.append(
        Paragraph("BILL TO", heading_style)
    )

    customer_address = [
        f"<b>{html_escape(order.full_name)}</b>",
        html_escape(order.address_line or ""),
    ]

    if order.landmark:
        customer_address.append(
            html_escape(order.landmark)
        )

    customer_address.append(
        html_escape(
            f"{order.city}, {order.state} - {order.pincode}"
        )
    )

    customer_address.append(
        html_escape(f"Phone: {order.phone_number}")
    )

    story.append(
        Paragraph(
            "<br/>".join(customer_address),
            normal_style
        )
    )

    story.append(Spacer(1, 8 * mm))

    # -----------------------------------------------------
    # SELECTED PRODUCT ONLY
    # -----------------------------------------------------

    story.append(
        Paragraph("PRODUCT DETAILS", heading_style)
    )

    product_data = [
        ["Product", "SKU", "Qty", "Unit Price", "Amount"],
        [
            Paragraph(
                html_escape(order_item.product_name),
                normal_style
            ),
            Paragraph(
                html_escape(order_item.product_sku or "-"),
                small_style
            ),
            str(order_item.quantity),
            f"INR {Decimal(str(order_item.selling_price)):.2f}",
            f"INR {invoice_data['product_subtotal']:.2f}",
        ],
    ]

    product_table = Table(
        product_data,
        colWidths=[
            65 * mm,
            30 * mm,
            15 * mm,
            30 * mm,
            30 * mm,
        ],
        repeatRows=1,
    )

    product_table.setStyle(
        TableStyle([
            (
                "BACKGROUND",
                (0, 0),
                (-1, 0),
                colors.HexColor("#755B46"),
            ),
            (
                "TEXTCOLOR",
                (0, 0),
                (-1, 0),
                colors.white,
            ),
            (
                "FONTNAME",
                (0, 0),
                (-1, 0),
                "Helvetica-Bold",
            ),
            (
                "FONTSIZE",
                (0, 0),
                (-1, 0),
                8,
            ),
            (
                "ALIGN",
                (2, 0),
                (-1, -1),
                "RIGHT",
            ),
            (
                "VALIGN",
                (0, 0),
                (-1, -1),
                "MIDDLE",
            ),
            (
                "GRID",
                (0, 0),
                (-1, -1),
                0.4,
                colors.HexColor("#EAE1D7"),
            ),
            (
                "ROWBACKGROUNDS",
                (0, 1),
                (-1, -1),
                [
                    colors.white,
                    colors.HexColor("#F8F6F1"),
                ],
            ),
            (
                "LEFTPADDING",
                (0, 0),
                (-1, -1),
                7,
            ),
            (
                "RIGHTPADDING",
                (0, 0),
                (-1, -1),
                7,
            ),
            (
                "TOPPADDING",
                (0, 0),
                (-1, -1),
                8,
            ),
            (
                "BOTTOMPADDING",
                (0, 0),
                (-1, -1),
                8,
            ),
        ])
    )

    story.append(product_table)
    story.append(Spacer(1, 8 * mm))

    # -----------------------------------------------------
    # INDIVIDUAL PRODUCT PRICE SUMMARY
    # -----------------------------------------------------

    summary_data = [
        [
            "Original Product Total",
            f"INR {invoice_data['original_subtotal']:.2f}",
        ],
    ]

    if invoice_data["product_discount"] > 0:
        summary_data.append([
            "Product Discount",
            f"- INR {invoice_data['product_discount']:.2f}",
        ])

    if invoice_data["coupon_discount"] > 0:

        coupon_label = "Coupon Discount"

        if order.coupon_code:
            coupon_label += (
                f" ({html_escape(order.coupon_code)})"
            )

        summary_data.append([
            Paragraph(coupon_label, normal_style),
            f"- INR {invoice_data['coupon_discount']:.2f}",
        ])

    summary_data.extend([
        [
            "Product Total",
            f"INR {invoice_data['product_subtotal']:.2f}",
        ],
        [
            "Shipping",
            (
                "FREE"
                if invoice_data["shipping_charge"] == 0
                else (
                    f"INR "
                    f"{invoice_data['shipping_charge']:.2f}"
                )
            ),
        ],
        [
            "Grand Total",
            f"INR {invoice_data['grand_total']:.2f}",
        ],
    ])

    summary_table = Table(
        summary_data,
        colWidths=[65 * mm, 45 * mm],
        hAlign="RIGHT",
    )

    summary_table.setStyle(
        TableStyle([
            ("ALIGN", (1, 0), (1, -1), "RIGHT"),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            (
                "TEXTCOLOR",
                (0, 0),
                (-1, -2),
                colors.HexColor("#755B46"),
            ),
            (
                "FONTNAME",
                (0, 0),
                (-1, -2),
                "Helvetica",
            ),
            (
                "FONTSIZE",
                (0, 0),
                (-1, -2),
                9,
            ),
            (
                "LINEABOVE",
                (0, -1),
                (-1, -1),
                1,
                colors.HexColor("#755B46"),
            ),
            (
                "FONTNAME",
                (0, -1),
                (-1, -1),
                "Helvetica-Bold",
            ),
            (
                "FONTSIZE",
                (0, -1),
                (-1, -1),
                11,
            ),
            (
                "TEXTCOLOR",
                (0, -1),
                (-1, -1),
                colors.HexColor("#49382C"),
            ),
            (
                "TOPPADDING",
                (0, -1),
                (-1, -1),
                10,
            ),
            (
                "BOTTOMPADDING",
                (0, -1),
                (-1, -1),
                10,
            ),
        ])
    )

    story.append(summary_table)
    story.append(Spacer(1, 10 * mm))

    # -----------------------------------------------------
    # PAYMENT DETAILS
    # -----------------------------------------------------

    story.append(
        Paragraph(
            (
                f"<b>Payment Method:</b> "
                f"{html_escape(order.get_payment_method_display())}"
            ),
            normal_style
        )
    )

    story.append(
        Paragraph(
            (
                f"<b>Payment Status:</b> "
                f"{html_escape(order.get_payment_status_display())}"
            ),
            normal_style
        )
    )

    story.append(Spacer(1, 8 * mm))

    # -----------------------------------------------------
    # FOOTER
    # -----------------------------------------------------

    story.append(
        Paragraph(
            "Thank you for shopping with Shristi.",
            heading_style
        )
    )

    story.append(
        Paragraph(
            (
                "This invoice reflects the details and prices of "
                "this product recorded when the order was placed. "
                "This document is an order invoice and not a "
                "payment receipt."
            ),
            small_style
        )
    )

    document.build(story)

    pdf = buffer.getvalue()
    buffer.close()

    response = HttpResponse(
        pdf,
        content_type="application/pdf"
    )

    filename = (
        f"Shristi_Invoice_{order.order_id}_"
        f"Item_{order_item.pk}.pdf"
    )

    response["Content-Disposition"] = (
        f'attachment; filename="{filename}"'
    )

    return response
