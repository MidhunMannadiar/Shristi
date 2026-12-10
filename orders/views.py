from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import render, get_object_or_404, redirect
from products.models import Product, InventoryTransaction
from accounts.views import admin_required
from django.db import transaction
from django.utils import timezone

from .models import Order, OrderRequest

from django.db.models import Count, Q

from io import BytesIO
from html import escape as html_escape

from django.http import HttpResponse

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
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

from django import forms
from django.core.exceptions import ValidationError

from django.conf import settings
from django.core.paginator import Paginator

from wallet.models import Wallet
from wallet.services import refund_wallet

# Referral reward service
from offers.referrals import reward_referral_for_delivered_order


# =========================================
# REFUND ORDER AMOUNT TO CUSTOMER WALLET
# =========================================

def refund_order_to_wallet(order, refund_type):
    """
    Refund the complete order amount to the customer's wallet.

    Supports:
    - Customer cancellation
    - Admin cancellation
    - Completed returns

    Duplicate refunds are prevented using a unique reference.
    """

    if order.payment_status not in [
        Order.PaymentStatus.PAID,
        Order.PaymentStatus.REFUND_PENDING,
    ]:
        raise ValidationError(
            "This order is not eligible for a wallet refund."
        )

    wallet, created = Wallet.objects.get_or_create(
        user=order.user
    )

    reference = (
        f"ORDER_{refund_type.upper()}_REFUND_{order.pk}"
    )

    refund_wallet(
        wallet_id=wallet.pk,
        amount=order.grand_total,
        reference=reference,
        description=(
            f"{refund_type.title()} refund for "
            f"order {order.order_id}"
        ),
    )

    order.payment_status = Order.PaymentStatus.REFUNDED

    order.save(
        update_fields=[
            "payment_status",
            "updated_at",
        ]
    )

    return True


# =========================================
# ADMIN ORDER LIST
# =========================================

@admin_required
def admin_order_list(request):

    # =================================
    # SEARCH, SORT AND FILTER VALUES
    # =================================

    search_query = request.GET.get(
        "q",
        ""
    ).strip()

    sort_by = request.GET.get(
        "sort",
        "latest"
    )

    delivery_status = request.GET.get(
        "delivery_status",
        ""
    ).strip()

    payment_status = request.GET.get(
        "payment_status",
        ""
    ).strip()

    # =================================
    # STATUS CHOICES
    # =================================

    delivery_status_choices = (
        Order._meta.get_field("status").choices
    )

    payment_status_choices = (
        Order._meta.get_field("payment_status").choices
    )

    valid_delivery_statuses = {
        value
        for value, label in delivery_status_choices
    }

    valid_payment_statuses = {
        value
        for value, label in payment_status_choices
    }

    # =================================
    # BASE ORDER QUERYSET
    # =================================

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

    # =================================
    # SEARCH
    # ORDER ID / PRODUCT / CUSTOMER
    # =================================

    if search_query:

        orders = orders.filter(
            Q(order_id__icontains=search_query)
            | Q(items__product_name__icontains=search_query)
            | Q(full_name__icontains=search_query)
            | Q(user__email__icontains=search_query)
            | Q(phone_number__icontains=search_query)
        ).distinct()

    # =================================
    # DELIVERY STATUS FILTER
    # =================================

    if delivery_status in valid_delivery_statuses:

        orders = orders.filter(
            status=delivery_status
        )

    else:

        delivery_status = ""

    # =================================
    # PAYMENT STATUS FILTER
    # =================================

    if payment_status in valid_payment_statuses:

        orders = orders.filter(
            payment_status=payment_status
        )

    else:

        payment_status = ""

    # =================================
    # SORTING
    # =================================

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

    # =================================
    # TOTAL FILTERED ORDERS
    # =================================

    total_orders = orders.count()

    all_orders_count = Order.objects.count()

    # =================================
    # PAGINATION
    # 6 ORDERS PER PAGE
    # =================================

    paginator = Paginator(
        orders,
        6
    )

    page_obj = paginator.get_page(
        request.GET.get("page")
    )

    # =================================
    # PRODUCT IMAGE URL
    # =================================

    media_url = settings.MEDIA_URL or "/media/"

    for order in page_obj.object_list:

        items = list(order.items.all())

        # First product
        order.first_item = (
            items[0] if items else None
        )

        # Total products in this order
        order.item_count = len(items)

        # Additional products
        order.additional_item_count = max(
            len(items) - 1,
            0
        )

        order.first_item_image_url = ""

        if (
            order.first_item
            and order.first_item.product_image
        ):

            image_value = (
                order.first_item.product_image.strip()
            )

            # External image URL
            if image_value.startswith(
                ("http://", "https://", "//")
            ):

                order.first_item_image_url = image_value

            # Image path already contains MEDIA_URL
            elif image_value.startswith(media_url):

                order.first_item_image_url = image_value

            # Relative media image path
            else:

                order.first_item_image_url = (
                    f"{media_url.rstrip('/')}/"
                    f"{image_value.lstrip('/')}"
                )

    # =================================
    # PAGINATION LINKS
    # =================================

    pagination_links = []

    for page_number in paginator.page_range:

        query_params = request.GET.copy()

        query_params["page"] = page_number

        pagination_links.append({
            "number": page_number,
            "url": query_params.urlencode(),
        })

    # =================================
    # PREVIOUS / NEXT PAGE URLS
    # =================================

    previous_page_url = ""

    next_page_url = ""

    if page_obj.has_previous():

        query_params = request.GET.copy()

        query_params["page"] = (
            page_obj.previous_page_number()
        )

        previous_page_url = (
            query_params.urlencode()
        )

    if page_obj.has_next():

        query_params = request.GET.copy()

        query_params["page"] = (
            page_obj.next_page_number()
        )

        next_page_url = (
            query_params.urlencode()
        )

    # =================================
    # CONTEXT
    # =================================

    context = {
        "orders": page_obj.object_list,

        "page_obj": page_obj,

        "search_query": search_query,

        "sort_by": sort_by,

        "delivery_status": delivery_status,

        "payment_status": payment_status,

        "delivery_status_choices": (
            delivery_status_choices
        ),

        "payment_status_choices": (
            payment_status_choices
        ),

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


# =========================================
# RESTOCK ORDER ITEMS
# =========================================

def restock_order_items(
    order,
    customer_request,
    admin_user,
    transaction_type,
):
    """
    Restore stock for an approved cancellation or return.

    Prevents the same customer request from restoring
    stock more than once.
    """

    # Safety check: do not process the same request twice.
    already_processed = InventoryTransaction.objects.filter(
        order_request=customer_request,
        transaction_type=transaction_type,
    ).exists()

    if already_processed:
        return False

    order_items = list(
        order.items.all().order_by("product_id")
    )

    product_ids = {
        item.product_id
        for item in order_items
        if item.product_id
    }

    # Lock products before updating stock.
    locked_products = {
        product.pk: product
        for product in (
            Product.objects
            .select_for_update()
            .filter(pk__in=product_ids)
            .order_by("pk")
        )
    }

    for item in order_items:

        product = locked_products.get(
            item.product_id
        )

        if not product:
            continue

        quantity = item.quantity

        stock_before = product.stock
        stock_after = stock_before + quantity

        # Restore stock.
        product.stock = stock_after

        product.save(
            update_fields=[
                "stock",
                "updated_at",
            ]
        )

        # Record the restoration.
        InventoryTransaction.objects.create(
            product=product,
            order=order,
            order_item=item,
            order_request=customer_request,

            transaction_type=transaction_type,

            quantity=quantity,

            stock_before=stock_before,
            stock_after=stock_after,

            note=(
                f"Stock restored for order "
                f"{order.order_id}"
            ),

            created_by=admin_user,
        )

    return True


# =========================================
# ADMIN ORDER DETAIL
# =========================================

@admin_required
def admin_order_detail(request, order_id):

    order = get_object_or_404(
        Order.objects
        .select_related("user")
        .prefetch_related("items", "customer_requests"),
        order_id=order_id
    )

    if request.method == "POST":

        # =================================
        # COMPLETE RETURN WALLET REFUND
        # =================================

        if request.POST.get("action") == "complete_refund":

            request_id = request.POST.get("request_id")

            if not request_id:
                messages.error(
                    request,
                    "Invalid return request."
                )

                return redirect(
                    "orders:admin_order_detail",
                    order_id=order.order_id
                )

            with transaction.atomic():

                locked_order = get_object_or_404(
                    Order.objects.select_for_update(),
                    order_id=order_id
                )

                get_object_or_404(
                    OrderRequest.objects.select_for_update(),
                    id=request_id,
                    order=locked_order,
                    request_type=OrderRequest.RequestType.RETURN,
                    status=OrderRequest.RequestStatus.APPROVED
                )

                if locked_order.payment_status == (
                    Order.PaymentStatus.REFUNDED
                ):

                    messages.info(
                        request,
                        "This refund has already been completed."
                    )

                elif locked_order.payment_status != (
                    Order.PaymentStatus.REFUND_PENDING
                ):

                    messages.error(
                        request,
                        "This order does not have a pending refund."
                    )

                elif locked_order.status != (
                    Order.OrderStatus.RETURNED
                ):

                    messages.error(
                        request,
                        "The order must be marked as returned "
                        "before completing the refund."
                    )

                else:

                    # Credit the full refund to the customer's wallet.
                    refund_order_to_wallet(
                        order=locked_order,
                        refund_type="RETURN"
                    )

                    messages.success(
                        request,
                        "Refund completed successfully. "
                        "The amount has been credited to the customer's wallet."
                    )

            return redirect(
                "orders:admin_order_detail",
                order_id=order.order_id
            )

        # =================================
        # REVIEW CUSTOMER RETURN REQUEST
        # ONLY RETURNS REQUIRE ADMIN APPROVAL
        # =================================

        request_id = request.POST.get("request_id")
        decision = request.POST.get("decision")

        if request_id or decision:

            if (
                not request_id
                or decision not in ["approve", "reject"]
            ):

                messages.error(
                    request,
                    "Invalid return request."
                )

                return redirect(
                    "orders:admin_order_detail",
                    order_id=order.order_id
                )

            admin_note = request.POST.get(
                "admin_note",
                ""
            ).strip()

            with transaction.atomic():

                locked_order = get_object_or_404(
                    Order.objects.select_for_update(),
                    order_id=order_id
                )

                # Only pending RETURN requests can be reviewed.
                customer_request = get_object_or_404(
                    OrderRequest.objects.select_for_update(),
                    id=request_id,
                    order=locked_order,
                    request_type=OrderRequest.RequestType.RETURN,
                    status=OrderRequest.RequestStatus.PENDING
                )

                if decision == "approve":

                    # Only delivered orders can be returned.
                    if locked_order.status != (
                        Order.OrderStatus.DELIVERED
                    ):

                        messages.error(
                            request,
                            "Only delivered orders can be returned."
                        )

                        return redirect(
                            "orders:admin_order_detail",
                            order_id=locked_order.order_id
                        )

                    # Only paid orders are eligible for a return refund.
                    if locked_order.payment_status != (
                        Order.PaymentStatus.PAID
                    ):

                        messages.error(
                            request,
                            "The order must be marked as Paid "
                            "before approving a return."
                        )

                        return redirect(
                            "orders:admin_order_detail",
                            order_id=locked_order.order_id
                        )

                    # Restore returned product stock.
                    restock_order_items(
                        order=locked_order,
                        customer_request=customer_request,
                        admin_user=request.user,
                        transaction_type=(
                            InventoryTransaction.TransactionType
                            .RETURN_RESTOCK
                        ),
                    )

                    # Mark the order as returned.
                    locked_order.status = (
                        Order.OrderStatus.RETURNED
                    )

                    locked_order.payment_status = (
                        Order.PaymentStatus.REFUND_PENDING
                    )

                    locked_order.save(
                        update_fields=[
                            "status",
                            "payment_status",
                            "updated_at",
                        ]
                    )

                # Save the admin's decision.
                customer_request.status = (
                    OrderRequest.RequestStatus.APPROVED
                    if decision == "approve"
                    else OrderRequest.RequestStatus.REJECTED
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

            messages.success(
                request,
                (
                    "Return request approved. "
                    "Complete the wallet refund when ready."
                    if decision == "approve"
                    else "Return request rejected."
                )
            )

            return redirect(
                "orders:admin_order_detail",
                order_id=order.order_id
            )

        # =================================
        # PAYMENT STATUS UPDATE
        # =================================

        if "payment_status" in request.POST:

            new_payment_status = request.POST.get(
                "payment_status",
                ""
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
                    "Please use the Complete Wallet Refund action "
                    "to credit the customer's wallet."
                )

            else:

                order.payment_status = new_payment_status

                order.save(
                    update_fields=[
                        "payment_status",
                        "updated_at",
                    ]
                )

                # =================================
                # REFERRAL REWARD TRIGGER
                # =================================
                # If the order was already delivered and
                # its payment is now marked as paid,
                # process the referral reward.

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

        # =================================
        # ORDER STATUS UPDATE
        # =================================

        new_status = request.POST.get("status", "")

        status_choices = dict(
            Order._meta.get_field("status").choices
        )

        if new_status not in status_choices:

            messages.error(
                request,
                "Please select a valid order status."
            )

        elif order.status == new_status:

            if (
                new_status == Order.OrderStatus.DELIVERED
                and order.payment_method
                == Order.PaymentMethod.CASH_ON_DELIVERY
                and order.payment_status
                == Order.PaymentStatus.PENDING
            ):

                order.payment_status = Order.PaymentStatus.PAID

                order.save(
                    update_fields=[
                        "payment_status",
                        "updated_at",
                    ]
                )

                messages.success(
                    request,
                    "Order is already delivered. "
                    "Payment status updated to Paid."
                )

            else:

                messages.info(
                    request,
                    "The order already has this status."
                )

        else:

            order.status = new_status

            update_fields = [
                "status",
                "updated_at",
            ]

            if (
                new_status == Order.OrderStatus.DELIVERED
                and order.payment_method
                == Order.PaymentMethod.CASH_ON_DELIVERY
                and order.payment_status
                == Order.PaymentStatus.PENDING
            ):

                order.payment_status = Order.PaymentStatus.PAID
                update_fields.append("payment_status")

            order.save(update_fields=update_fields)

            messages.success(
                request,
                f"Order status updated to {status_choices[new_status]}."
            )

        # =================================
        # REFERRAL REWARD TRIGGER
        # =================================
        # This handles orders that become delivered
        # and are already paid, including COD orders.
        #
        # The reward function checks both conditions
        # before crediting either customer's wallet.

        reward_referral_for_delivered_order(order)

        return redirect(
            "orders:admin_order_detail",
            order_id=order.order_id
        )

    # =================================
    # GET REQUEST
    # =================================

    context = {
        "order": order,

        "status_choices": (
            Order._meta.get_field("status").choices
        ),

        "payment_status_choices": (
            Order.PaymentStatus.choices
        ),

        "customer_requests": (
            order.customer_requests.all()
        ),

        # Only pending RETURN requests need admin attention.
        "pending_requests": (
            order.customer_requests.filter(
                request_type=OrderRequest.RequestType.RETURN,
                status=OrderRequest.RequestStatus.PENDING
            )
        ),

        # Approved return requests awaiting/completing refunds.
        "approved_return_requests": (
            order.customer_requests.filter(
                request_type=OrderRequest.RequestType.RETURN,
                status=OrderRequest.RequestStatus.APPROVED
            )
        ),
    }

    return render(
        request,
        "shristi_admin/order_detail.html",
        context
    )


# =========================================
# CUSTOMER MY ORDERS
# =========================================

@login_required(login_url="accounts:customer_login")
def customer_order_list(request):

    # =========================================
    # GET SEARCH AND FILTER VALUES
    # =========================================

    search_query = request.GET.get("q", "").strip()

    sort_by = request.GET.get("sort", "latest")

    delivery_status = request.GET.get(
        "delivery_status",
        ""
    ).strip()

    payment_status = request.GET.get(
        "payment_status",
        ""
    ).strip()

    # =========================================
    # GET STATUS CHOICES FROM ORDER MODEL
    # =========================================

    status_field = Order._meta.get_field("status")

    payment_status_field = Order._meta.get_field(
        "payment_status"
    )

    delivery_status_choices = status_field.choices

    payment_status_choices = payment_status_field.choices

    valid_delivery_statuses = {
        value
        for value, label in delivery_status_choices
    }

    valid_payment_statuses = {
        value
        for value, label in payment_status_choices
    }

    # =========================================
    # BASE ORDER QUERYSET
    # =========================================

    orders = (
        Order.objects
        .filter(user=request.user)
        .prefetch_related("items")
    )

    # =========================================
    # SEARCH BY ORDER ID OR PRODUCT NAME
    # =========================================

    if search_query:

        orders = orders.filter(
            Q(order_id__icontains=search_query)
            | Q(items__product_name__icontains=search_query)
        ).distinct()

    # =========================================
    # FILTER BY DELIVERY / ORDER STATUS
    # =========================================

    if delivery_status in valid_delivery_statuses:

        orders = orders.filter(
            status=delivery_status
        )

    else:

        delivery_status = ""

    # =========================================
    # FILTER BY PAYMENT STATUS
    # =========================================

    if payment_status in valid_payment_statuses:

        orders = orders.filter(
            payment_status=payment_status
        )

    else:

        payment_status = ""

    # =========================================
    # SORT ORDERS
    # =========================================

    sort_options = {
        "latest": "-order_date",
        "oldest": "order_date",
        "total_high": "-grand_total",
        "total_low": "grand_total",
    }

    if sort_by not in sort_options:

        sort_by = "latest"

    orders = orders.order_by(
        sort_options[sort_by],
        "-order_date"
    )

    # =========================================
    # TOTAL FILTERED ORDER COUNT
    # =========================================

    total_orders = orders.count()

    # =========================================
    # PAGINATION
    # 6 ORDERS PER PAGE
    # =========================================

    paginator = Paginator(orders, 6)

    page_obj = paginator.get_page(
        request.GET.get("page")
    )

    # =========================================
    # PRODUCT IMAGE URL
    # =========================================

    media_url = settings.MEDIA_URL or "/media/"

    for order in page_obj.object_list:

        items = list(order.items.all())

        # First product in this order
        order.first_item = (
            items[0] if items else None
        )

        # Number of products in this order
        order.item_count = len(items)

        # Additional products after the first one
        order.additional_item_count = max(
            len(items) - 1,
            0
        )

        order.first_item_image_url = ""

        if (
            order.first_item
            and order.first_item.product_image
        ):

            image_value = (
                order.first_item.product_image.strip()
            )

            # External image URL
            if image_value.startswith(
                ("http://", "https://", "//")
            ):
                order.first_item_image_url = image_value

            # Image path already contains MEDIA_URL
            elif image_value.startswith(media_url):
                order.first_item_image_url = image_value

            # Relative media path
            else:
                order.first_item_image_url = (
                    f"{media_url.rstrip('/')}/"
                    f"{image_value.lstrip('/')}"
                )

    # =========================================
    # RENDER CUSTOMER ORDER LIST
    # =========================================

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

            "delivery_status_choices": (
                delivery_status_choices
            ),

            "payment_status_choices": (
                payment_status_choices
            ),

            "total_orders": total_orders,
        }
    )


# =========================================
# CUSTOMER ORDER DETAILS
# =========================================

@login_required(login_url="accounts:customer_login")
def customer_order_detail(request, order_id):

    order = get_object_or_404(
        Order.objects
        .filter(user=request.user)
        .prefetch_related("items", "customer_requests"),
        order_id=order_id
    )

    # =================================
    # PRODUCT IMAGE URLS
    # =================================

    media_url = settings.MEDIA_URL or "/media/"

    for item in order.items.all():

        item.product_image_url = ""

        if item.product_image:

            image_value = item.product_image.strip()

            if image_value.startswith(
                ("http://", "https://", "//")
            ):
                item.product_image_url = image_value

            elif image_value.startswith(media_url):
                item.product_image_url = image_value

            else:
                item.product_image_url = (
                    f"{media_url.rstrip('/')}/"
                    f"{image_value.lstrip('/')}"
                )

    # =================================
    # TRACKING STEPS
    # =================================

    tracking_steps = [
        {
            "status": "pending",
            "label": "Order Placed",
            "icon": "fa-bag-shopping",
        },
        {
            "status": "confirmed",
            "label": "Confirmed",
            "icon": "fa-box-open",
        },
        {
            "status": "processing",
            "label": "Processing",
            "icon": "fa-box",
        },
        {
            "status": "shipped",
            "label": "Shipped",
            "icon": "fa-truck",
        },
        {
            "status": "out_for_delivery",
            "label": "Out for Delivery",
            "icon": "fa-truck-fast",
        },
        {
            "status": "delivered",
            "label": "Delivered",
            "icon": "fa-house-circle-check",
        },
    ]

    tracking_index = -1

    for index, step in enumerate(tracking_steps):

        if order.status == step["status"]:
            tracking_index = index
            break

    # =================================
    # PENDING CANCELLATION REQUEST
    # =================================

    pending_cancel_request = (
        order.customer_requests.filter(
            request_type=OrderRequest.RequestType.CANCEL,
            status=OrderRequest.RequestStatus.PENDING
        ).first()
    )

    # =================================
    # LATEST RETURN REQUEST
    # =================================

    latest_return_request = (
        order.customer_requests.filter(
            request_type=OrderRequest.RequestType.RETURN
        )
        .order_by("-created_at")
        .first()
    )

    pending_return_request = None
    approved_return_request = None

    if latest_return_request:

        if latest_return_request.status == (
            OrderRequest.RequestStatus.PENDING
        ):
            pending_return_request = latest_return_request

        elif latest_return_request.status == (
            OrderRequest.RequestStatus.APPROVED
        ):
            approved_return_request = latest_return_request

    # =================================
    # RENDER CUSTOMER ORDER DETAILS
    # =================================

    return render(
        request,
        "orders/customer_order_detail.html",
        {
            "order": order,
            "tracking_steps": tracking_steps,
            "tracking_index": tracking_index,
            "customer_requests": order.customer_requests.all(),

            "pending_cancel_request": pending_cancel_request,

            "pending_return_request": pending_return_request,

            "approved_return_request": approved_return_request,
        }
    )


# =========================================
# CUSTOMER CANCEL / RETURN REQUEST
# =========================================

@login_required(login_url="accounts:customer_login")
def customer_order_request(request, order_id, request_type):

    # =========================================
    # GET CUSTOMER ORDER
    # =========================================

    order = get_object_or_404(
        Order,
        order_id=order_id,
        user=request.user
    )

    # =========================================
    # VALIDATE REQUEST TYPE
    # =========================================

    if request_type not in ["cancel", "return"]:

        messages.error(
            request,
            "Invalid order request."
        )

        return redirect(
            "orders:customer_order_detail",
            order_id=order.order_id
        )

    # =========================================
    # CHECK ORDER ELIGIBILITY
    # =========================================

    if request_type == "cancel":

        if order.status not in [
            Order.OrderStatus.PENDING,
            Order.OrderStatus.CONFIRMED,
            Order.OrderStatus.PROCESSING,
        ]:

            messages.error(
                request,
                "This order can no longer be cancelled."
            )

            return redirect(
                "orders:customer_order_detail",
                order_id=order.order_id
            )

    elif request_type == "return":

        if order.status != Order.OrderStatus.DELIVERED:

            messages.error(
                request,
                "Only delivered orders can be returned."
            )

            return redirect(
                "orders:customer_order_detail",
                order_id=order.order_id
            )

    # =========================================
    # PREVENT DUPLICATE PENDING REQUESTS
    # =========================================

    existing_request = OrderRequest.objects.filter(
        order=order,
        request_type=request_type,
        status=OrderRequest.RequestStatus.PENDING
    ).exists()

    if existing_request:

        messages.warning(
            request,
            "You already have a pending request for this order."
        )

        return redirect(
            "orders:customer_order_detail",
            order_id=order.order_id
        )

    # =========================================
    # PROCESS FORM
    # =========================================

    if request.method == "POST":

        selected_reason = request.POST.get(
            "reason",
            ""
        ).strip()

        custom_reason = request.POST.get(
            "custom_reason",
            ""
        ).strip()

        if selected_reason == "Other":
            reason = custom_reason
        else:
            reason = selected_reason

        # =========================================
        # VALIDATE REASON
        # =========================================

        if not reason:

            messages.error(
                request,
                "Please select or enter a reason."
            )

            return render(
                request,
                "orders/order_request_form.html",
                {
                    "order": order,
                    "request_type": request_type,
                }
            )

        if len(reason) > 2000:

            messages.error(
                request,
                "The reason must be 2000 characters or less."
            )

            return render(
                request,
                "orders/order_request_form.html",
                {
                    "order": order,
                    "request_type": request_type,
                }
            )

        # =========================================
        # VALIDATE RETURN IMAGE
        # =========================================

        return_image = None
        image_error = False

        if request_type == "return":

            uploaded_image = request.FILES.get(
                "return_image"
            )

            if uploaded_image:

                max_image_size = 5 * 1024 * 1024

                if uploaded_image.size > max_image_size:

                    messages.error(
                        request,
                        "Image size must be 5 MB or less."
                    )

                    image_error = True

                else:

                    image_field = forms.ImageField(
                        required=False
                    )

                    try:

                        cleaned_image = image_field.clean(
                            uploaded_image
                        )

                        image_format = (
                            cleaned_image.image.format
                        )

                        allowed_formats = [
                            "JPEG",
                            "PNG",
                            "WEBP",
                        ]

                        if image_format not in allowed_formats:

                            messages.error(
                                request,
                                "Please upload a JPG, PNG, or WEBP image."
                            )

                            image_error = True

                        else:

                            return_image = cleaned_image

                    except ValidationError:

                        messages.error(
                            request,
                            "Please upload a valid image file."
                        )

                        image_error = True

        if image_error:

            return render(
                request,
                "orders/order_request_form.html",
                {
                    "order": order,
                    "request_type": request_type,
                }
            )

        # =========================================
        # CREATE REQUEST AND UPDATE ORDER
        # =========================================

        with transaction.atomic():

            locked_order = get_object_or_404(
                Order.objects.select_for_update(),
                order_id=order_id,
                user=request.user
            )

            # Recheck order status after acquiring the lock.
            if request_type == "cancel":

                if locked_order.status not in [
                    Order.OrderStatus.PENDING,
                    Order.OrderStatus.CONFIRMED,
                    Order.OrderStatus.PROCESSING,
                ]:

                    messages.error(
                        request,
                        "This order can no longer be cancelled."
                    )

                    return redirect(
                        "orders:customer_order_detail",
                        order_id=locked_order.order_id
                    )

            elif request_type == "return":

                if locked_order.status != (
                    Order.OrderStatus.DELIVERED
                ):

                    messages.error(
                        request,
                        "Only delivered orders can be returned."
                    )

                    return redirect(
                        "orders:customer_order_detail",
                        order_id=locked_order.order_id
                    )

            # Recheck duplicate pending requests.
            duplicate_request = OrderRequest.objects.filter(
                order=locked_order,
                request_type=request_type,
                status=OrderRequest.RequestStatus.PENDING
            ).exists()

            if duplicate_request:

                messages.warning(
                    request,
                    "You already have a pending request for this order."
                )

                return redirect(
                    "orders:customer_order_detail",
                    order_id=locked_order.order_id
                )

            # -------------------------------------
            # AUTOMATIC CANCELLATION
            # -------------------------------------

            if request_type == "cancel":

                customer_request = OrderRequest.objects.create(
                    order=locked_order,
                    request_type=OrderRequest.RequestType.CANCEL,
                    reason=reason,
                    status=OrderRequest.RequestStatus.APPROVED,
                    reviewed_at=timezone.now(),
                )

                # Restore product stock.
                restock_order_items(
                    order=locked_order,
                    customer_request=customer_request,
                    admin_user=request.user,
                    transaction_type=(
                        InventoryTransaction.TransactionType
                        .CANCELLATION_RESTOCK
                    ),
                )

                # Cancel the order.
                locked_order.status = (
                    Order.OrderStatus.CANCELLED
                )

                locked_order.save(
                    update_fields=[
                        "status",
                        "updated_at",
                    ]
                )

                # Refund paid orders to the customer's wallet.
                if locked_order.payment_status == (
                    Order.PaymentStatus.PAID
                ):

                    refund_order_to_wallet(
                        order=locked_order,
                        refund_type="CANCEL"
                    )

                    messages.success(
                        request,
                        "Your order has been cancelled successfully. "
                        "The refund has been credited to your wallet."
                    )

                else:

                    messages.success(
                        request,
                        "Your order has been cancelled successfully."
                    )

            # -------------------------------------
            # RETURN REQUEST
            # ADMIN APPROVAL REQUIRED
            # -------------------------------------

            elif request_type == "return":

                if locked_order.payment_status != (
                    Order.PaymentStatus.PAID
                ):

                    messages.error(
                        request,
                        "Only paid orders can be returned."
                    )

                    return redirect(
                        "orders:customer_order_detail",
                        order_id=locked_order.order_id
                    )

                OrderRequest.objects.create(
                    order=locked_order,
                    request_type=OrderRequest.RequestType.RETURN,
                    reason=reason,
                    return_image=return_image,
                    status=OrderRequest.RequestStatus.PENDING,
                )

                messages.success(
                    request,
                    "Your return request has been submitted "
                    "successfully. It is waiting for admin approval."
                )

        return redirect(
            "orders:customer_order_detail",
            order_id=order.order_id
        )

    # =========================================
    # DISPLAY REQUEST FORM
    # =========================================

    return render(
        request,
        "orders/order_request_form.html",
        {
            "order": order,
            "request_type": request_type,
        }
    )


# =========================================
# CUSTOMER INVOICE PREVIEW
# =========================================

@login_required(login_url="accounts:customer_login")
def customer_invoice_preview(request, order_id):

    order = get_object_or_404(
        Order.objects
        .filter(user=request.user)
        .prefetch_related("items"),
        order_id=order_id
    )

    return render(
        request,
        "orders/customer_invoice.html",
        {
            "order": order,
            "invoice_number": f"INV-{order.order_id}",
        }
    )


# =========================================
# CUSTOMER INVOICE PDF DOWNLOAD
# =========================================

@login_required(login_url="accounts:customer_login")
def customer_invoice_pdf(request, order_id):

    # Only the customer who owns this order
    # can download its invoice.

    order = get_object_or_404(
        Order.objects
        .filter(user=request.user)
        .prefetch_related("items"),
        order_id=order_id
    )

    buffer = BytesIO()

    document = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        rightMargin=18 * mm,
        leftMargin=18 * mm,
        topMargin=18 * mm,
        bottomMargin=18 * mm,
        title=f"Invoice {order.order_id}",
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

    # ---------------------------------
    # INVOICE HEADER
    # ---------------------------------

    header_data = [
        [
            Paragraph("SHRISTI", brand_style),
            Paragraph("ORDER INVOICE", invoice_title_style),
        ],
        [
            Paragraph(
                "Handcrafted pieces for your home",
                small_style
            ),
            Paragraph(
                f"<b>Invoice No:</b> "
                f"{html_escape('INV-' + order.order_id)}",
                normal_style
            ),
        ],
        [
            Paragraph(" ", normal_style),
            Paragraph(
                f"<b>Order No:</b> "
                f"{html_escape(order.order_id)}",
                normal_style
            ),
        ],
        [
            Paragraph(" ", normal_style),
            Paragraph(
                f"<b>Invoice Date:</b> "
                f"{order.order_date.strftime('%d %b %Y')}",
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

    # ---------------------------------
    # CUSTOMER INFORMATION
    # ---------------------------------

    story.append(
        Paragraph("BILL TO", heading_style)
    )

    customer_address = [
        f"<b>{html_escape(order.full_name)}</b>",
        html_escape(order.address_line),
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

    # ---------------------------------
    # PRODUCT TABLE
    # ---------------------------------

    story.append(
        Paragraph("ORDER ITEMS", heading_style)
    )

    product_data = [
        [
            "Product",
            "SKU",
            "Qty",
            "Unit Price",
            "Amount",
        ]
    ]

    for item in order.items.all():

        product_data.append([
            Paragraph(
                html_escape(item.product_name),
                normal_style
            ),
            Paragraph(
                html_escape(item.product_sku or "-"),
                small_style
            ),
            str(item.quantity),
            f"INR {item.selling_price:.2f}",
            f"INR {item.subtotal:.2f}",
        ])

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

    # ---------------------------------
    # PRICE SUMMARY
    # ---------------------------------

    summary_data = [
        [
            "Original Product Total",
            f"INR {order.original_total:.2f}",
        ],
    ]

    # Product discount
    if order.discount_total > 0:
        summary_data.append([
            "Product Discount",
            f"- INR {order.discount_total:.2f}",
        ])

    # Coupon discount
    if order.coupon_discount > 0:

        coupon_label = "Coupon Discount"

        if order.coupon_code:
            coupon_label += (
                f" ({html_escape(order.coupon_code)})"
            )

        summary_data.append([
            Paragraph(coupon_label, normal_style),
            f"- INR {order.coupon_discount:.2f}",
        ])

    # Remaining price details
    summary_data.extend([
        [
            "Product Total",
            f"INR {order.product_total:.2f}",
        ],
        [
            "Shipping",
            (
                "FREE"
                if order.shipping_charge == 0
                else f"INR {order.shipping_charge:.2f}"
            ),
        ],
        [
            "Grand Total",
            f"INR {order.grand_total:.2f}",
        ],
    ])

    summary_table = Table(
        summary_data,
        colWidths=[65 * mm, 45 * mm],
        hAlign="RIGHT",
    )

    summary_table.setStyle(
        TableStyle([
            (
                "ALIGN",
                (1, 0),
                (1, -1),
                "RIGHT",
            ),
            (
                "VALIGN",
                (0, 0),
                (-1, -1),
                "MIDDLE",
            ),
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
                "TEXTCOLOR",
                (0, 0),
                (-1, -2),
                colors.HexColor("#755B46"),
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

    # ---------------------------------
    # PAYMENT INFORMATION
    # ---------------------------------

    story.append(
        Paragraph(
            f"<b>Payment Method:</b> "
            f"{html_escape(order.get_payment_method_display())}",
            normal_style
        )
    )

    story.append(
        Paragraph(
            f"<b>Payment Status:</b> "
            f"{html_escape(order.get_payment_status_display())}",
            normal_style
        )
    )

    story.append(Spacer(1, 8 * mm))

    story.append(
        Paragraph(
            "Thank you for shopping with Shristi.",
            heading_style
        )
    )

    story.append(
        Paragraph(
            "This invoice reflects the order details and prices "
            "recorded when the order was placed. "
            "This document is an order invoice and not a payment receipt.",
            small_style
        )
    )

    # ---------------------------------
    # BUILD PDF
    # ---------------------------------

    document.build(story)

    pdf = buffer.getvalue()
    buffer.close()

    response = HttpResponse(
        pdf,
        content_type="application/pdf"
    )

    filename = f"Shristi_Invoice_{order.order_id}.pdf"

    response["Content-Disposition"] = (
        f'attachment; filename="{filename}"'
    )

    return response