
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import render, get_object_or_404, redirect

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

            if not request_id or not decision:

                messages.error(
                    request,
                    "Invalid customer request."
                )

                return redirect(
                    "orders:admin_order_detail",
                    order_id=order.order_id
                )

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

                locked_order = get_object_or_404(
                    Order.objects.select_for_update(),
                    order_id=order_id
                )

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
        # PAYMENT STATUS UPDATE
        # ---------------------------------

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
                    "The payment status is already "
                    "set to this value."
                )

            else:

                order.payment_status = new_payment_status

                order.save(
                    update_fields=[
                        "payment_status",
                        "updated_at",
                    ]
                )

                messages.success(
                    request,
                    "Payment status updated to "
                    f"{payment_status_choices[new_payment_status]}."
                )

            return redirect(
                "orders:admin_order_detail",
                order_id=order.order_id
            )

        # ---------------------------------
        # ORDER STATUS UPDATE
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

            # If the order is already delivered,
            # allow COD payment status to be updated
            # when payment is still pending.

            if (
                new_status == Order.OrderStatus.DELIVERED
                and order.payment_method == (
                    Order.PaymentMethod.CASH_ON_DELIVERY
                )
                and order.payment_status == (
                    Order.PaymentStatus.PENDING
                )
            ):

                order.payment_status = (
                    Order.PaymentStatus.PAID
                )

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

            # ---------------------------------
            # MARK COD PAYMENT AS PAID
            # WHEN ORDER IS DELIVERED
            # ---------------------------------

            if (
                new_status == Order.OrderStatus.DELIVERED
                and order.payment_method == (
                    Order.PaymentMethod.CASH_ON_DELIVERY
                )
                and order.payment_status == (
                    Order.PaymentStatus.PENDING
                )
            ):

                order.payment_status = (
                    Order.PaymentStatus.PAID
                )

                update_fields.append(
                    "payment_status"
                )

            order.save(
                update_fields=update_fields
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

        "payment_status_choices": (
            Order.PaymentStatus.choices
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
            Paragraph(
                " ",
                normal_style
            ),
            Paragraph(
                f"<b>Order No:</b> "
                f"{html_escape(order.order_id)}",
                normal_style
            ),
        ],
        [
            Paragraph(
                " ",
                normal_style
            ),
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
        [
            "Discount",
            f"- INR {order.discount_total:.2f}",
        ],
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
    ]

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

    # Download the PDF
    response["Content-Disposition"] = (
        f'attachment; filename="{filename}"'
    )

    return response
