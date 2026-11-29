
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import render, get_object_or_404, redirect

from accounts.views import admin_required
from django.db import transaction
from django.utils import timezone

from .models import Order, OrderRequest

from django.db.models import Count, Q

# =========================
# ADMIN ORDER LIST
# =========================

# =========================
# ADMIN ORDER LIST
# =========================

@admin_required
def admin_order_list(request):

    orders = (
        Order.objects
        .select_related("user")
        .annotate(
            pending_request_count=Count(
                "customer_requests",
                filter=Q(
                    customer_requests__status=(
                        OrderRequest.RequestStatus.PENDING
                    )
                )
            )
        )
        .order_by("-order_date")
    )

    context = {
        "orders": orders,
        "total_orders": orders.count(),
    }

    return render(
        request,
        "shristi_admin/order_list.html",
        context
    )
# =========================
# ADMIN ORDER DETAIL
# =========================

# =========================
# ADMIN ORDER DETAIL
# =========================


@admin_required
def admin_order_detail(request, order_id):

    order = get_object_or_404(
        Order.objects
        .select_related("user")
        .prefetch_related("items", "customer_requests"),
        order_id=order_id
    )

    # =================================
    # POST REQUESTS
    # =================================

    if request.method == "POST":

        # ---------------------------------
        # REVIEW CUSTOMER CANCEL / RETURN
        # ---------------------------------

        request_id = request.POST.get("request_id")
        decision = request.POST.get("decision")

        if request_id or decision:

            # Both fields must be provided
            if not request_id or not decision:

                messages.error(
                    request,
                    "Invalid customer request."
                )

                return redirect(
                    "orders:admin_order_detail",
                    order_id=order.order_id
                )

            # Validate decision
            if decision not in ["approve", "reject"]:

                messages.error(
                    request,
                    "Invalid request decision."
                )

                return redirect(
                    "orders:admin_order_detail",
                    order_id=order.order_id
                )

            admin_note = request.POST.get(
                "admin_note",
                ""
            ).strip()

            # ---------------------------------
            # LOCK AND REVIEW REQUEST
            # ---------------------------------

            with transaction.atomic():

                # Lock the order to prevent concurrent updates
                locked_order = get_object_or_404(
                    Order.objects.select_for_update(),
                    order_id=order_id
                )

                # Lock the customer request and ensure it belongs
                # to this order and is still pending
                customer_request = get_object_or_404(
                    OrderRequest.objects.select_for_update(),
                    id=request_id,
                    order=locked_order,
                    status=OrderRequest.RequestStatus.PENDING
                )

                # ---------------------------------
                # VALIDATE REQUEST TYPE
                # ---------------------------------

                if customer_request.request_type not in [
                    "cancel",
                    "return"
                ]:

                    messages.error(
                        request,
                        "Invalid customer request type."
                    )

                    return redirect(
                        "orders:admin_order_detail",
                        order_id=locked_order.order_id
                    )

                # ---------------------------------
                # SAFETY CHECK BEFORE APPROVAL
                # ---------------------------------

                if decision == "approve":

                    # Cancellation safety
                    if customer_request.request_type == "cancel":

                        if locked_order.status in [
                            Order.OrderStatus.DELIVERED,
                            Order.OrderStatus.CANCELLED,
                            Order.OrderStatus.RETURNED,
                        ]:

                            messages.error(
                                request,
                                "This order cannot be cancelled "
                                "because its current status does "
                                "not allow cancellation."
                            )

                            return redirect(
                                "orders:admin_order_detail",
                                order_id=locked_order.order_id
                            )

                    # Return safety
                    elif customer_request.request_type == "return":

                        if locked_order.status != (
                            Order.OrderStatus.DELIVERED
                        ):

                            messages.error(
                                request,
                                "A return can only be approved "
                                "for a delivered order."
                            )

                            return redirect(
                                "orders:admin_order_detail",
                                order_id=locked_order.order_id
                            )

                # ---------------------------------
                # SAVE REQUEST DECISION
                # ---------------------------------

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

                # ---------------------------------
                # UPDATE ORDER STATUS
                # ---------------------------------

                if decision == "approve":

                    if customer_request.request_type == "cancel":

                        locked_order.status = (
                            Order.OrderStatus.CANCELLED
                        )

                    elif customer_request.request_type == "return":

                        locked_order.status = (
                            Order.OrderStatus.RETURNED
                        )

                    locked_order.save(
                        update_fields=[
                            "status",
                            "updated_at"
                        ]
                    )

            messages.success(
                request,
                "Customer request has been "
                + (
                    "approved."
                    if decision == "approve"
                    else "rejected."
                )
            )

            return redirect(
                "orders:admin_order_detail",
                order_id=order.order_id
            )

        # ---------------------------------
        # EXISTING ORDER STATUS UPDATE
        # ---------------------------------

        new_status = request.POST.get(
            "status",
            ""
        )

        status_choices = dict(
            Order._meta.get_field(
                "status"
            ).choices
        )

        if new_status not in status_choices:

            messages.error(
                request,
                "Please select a valid order status."
            )

        elif order.status == new_status:

            messages.info(
                request,
                "The order already has this status."
            )

        else:

            order.status = new_status

            order.save(
                update_fields=[
                    "status",
                    "updated_at"
                ]
            )

            messages.success(
                request,
                f"Order status updated to "
                f"{status_choices[new_status]}."
            )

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
        Order._meta.get_field(
            "status"
        ).choices
    ),

    "customer_requests": (
        order.customer_requests.all()
    ),

    "pending_requests": (
        order.customer_requests.filter(
            status=OrderRequest.RequestStatus.PENDING
        )
    ),
}

    return render(
        request,
        "shristi_admin/order_detail.html",
        context
    )


# =========================
# CUSTOMER MY ORDERS
# =========================

@login_required(login_url="accounts:customer_login")
def customer_order_list(request):

    orders = (
        Order.objects
        .filter(user=request.user)
        .order_by("-order_date")
    )

    return render(
        request,
        "orders/my_orders.html",
        {
            "orders": orders
        }
    )


# =========================
# CUSTOMER ORDER DETAILS
# =========================



@login_required(login_url="accounts:customer_login")
def customer_order_detail(request, order_id):

    order = get_object_or_404(
        Order.objects
        .filter(user=request.user)
        .prefetch_related("items", "customer_requests"),
        order_id=order_id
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
            request_type="cancel",
            status=OrderRequest.RequestStatus.PENDING
        ).first()
    )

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

            # NEW: Pending cancellation request
            "pending_cancel_request": pending_cancel_request,
        }
    )


# =========================
# CUSTOMER CANCEL / RETURN REQUEST
# =========================

@login_required(login_url="accounts:customer_login")
def customer_order_request(request, order_id, request_type):

    order = get_object_or_404(
        Order.objects
        .filter(user=request.user)
        .prefetch_related("items"),
        order_id=order_id
    )

    # =================================
    # VALIDATE REQUEST TYPE
    # =================================

    if request_type not in ["cancel", "return"]:
        messages.error(
            request,
            "Invalid order request."
        )

        return redirect(
            "orders:customer_order_detail",
            order_id=order.order_id
        )

    # =================================
    # CANCELLATION ELIGIBILITY
    # =================================

    if request_type == "cancel":

        if order.status in [
            Order.OrderStatus.DELIVERED,
            Order.OrderStatus.CANCELLED,
            Order.OrderStatus.RETURNED,
        ]:

            messages.error(
                request,
                "This order is no longer eligible for cancellation."
            )

            return redirect(
                "orders:customer_order_detail",
                order_id=order.order_id
            )

    # =================================
    # RETURN ELIGIBILITY
    # =================================

    if request_type == "return":

        if order.status != Order.OrderStatus.DELIVERED:

            messages.error(
                request,
                "You can request a return only after the order is delivered."
            )

            return redirect(
                "orders:customer_order_detail",
                order_id=order.order_id
            )

    # =================================
    # REASON OPTIONS
    # =================================

    if request_type == "cancel":

        reason_options = [
            ("ordered_by_mistake", "Ordered by mistake"),
            ("better_price", "Found a better price elsewhere"),
            ("delivery_delay", "Delivery is taking too long"),
            ("no_longer_needed", "Product is no longer needed"),
            ("wrong_product", "Ordered the wrong product"),
            ("wrong_quantity", "Incorrect quantity ordered"),
            ("payment_issue", "Payment-related issue"),
            ("other", "Other reason"),
        ]

    else:

        reason_options = [
            ("damaged_product", "Product arrived damaged"),
            ("wrong_product", "Received the wrong product"),
            ("defective_product", "Product is defective"),
            ("not_as_described", "Product is not as described"),
            ("quality_issue", "Product quality issue"),
            ("wrong_size", "Wrong size or dimensions"),
            ("other", "Other reason"),
        ]

    reason_labels = dict(reason_options)

    # =================================
    # PREVENT DUPLICATE PENDING REQUESTS
    # =================================

    existing_request = OrderRequest.objects.filter(
        order=order,
        request_type=request_type,
        status=OrderRequest.RequestStatus.PENDING
    ).exists()

    if existing_request:

        messages.info(
            request,
            "You already have a pending request for this order."
        )

        return redirect(
            "orders:customer_order_detail",
            order_id=order.order_id
        )

    # =================================
    # FORM VALUES
    # =================================

    selected_reason = ""
    custom_reason = ""

    # =================================
    # POST REQUEST
    # =================================

    if request.method == "POST":

        selected_reason = request.POST.get(
            "reason_choice",
            ""
        ).strip()

        custom_reason = request.POST.get(
            "custom_reason",
            ""
        ).strip()

        # ---------------------------------
        # VALIDATE SELECTED REASON
        # ---------------------------------

        if selected_reason not in reason_labels:

            messages.error(
                request,
                "Please select a valid reason."
            )

        # ---------------------------------
        # VALIDATE CUSTOM REASON
        # ---------------------------------

        elif selected_reason == "other":

            if not custom_reason:

                messages.error(
                    request,
                    "Please explain your reason."
                )

            elif len(custom_reason) > 2000:

                messages.error(
                    request,
                    "Your reason must be 2000 characters or less."
                )

            else:

                selected_reason = "other"

        # ---------------------------------
        # SAVE REQUEST
        # ---------------------------------

        if (
            selected_reason in reason_labels
            and (
                selected_reason != "other"
                or (
                    custom_reason
                    and len(custom_reason) <= 2000
                )
            )
        ):

            if selected_reason == "other":

                reason = custom_reason

            else:

                reason = reason_labels[selected_reason]

            OrderRequest.objects.create(
                order=order,
                request_type=request_type,
                reason=reason
            )

            messages.success(
                request,
                "Your request has been submitted for admin review."
            )

            return redirect(
                "orders:customer_order_detail",
                order_id=order.order_id
            )

    # =================================
    # RENDER REQUEST PAGE
    # =================================

    return render(
        request,
        "orders/order_request_form.html",
        {
            "order": order,
            "request_type": request_type,
            "reason_options": reason_options,
            "selected_reason": selected_reason,
            "custom_reason": custom_reason,
        }
    )