
from django.urls import path
from . import views

app_name = "orders"

urlpatterns = [

    # =====================================================
    # CUSTOMER ORDER URLS
    # =====================================================

    # Customer order list
    path(
        "",
        views.customer_order_list,
        name="my_orders"
    ),

    # Parent order overview
    path(
        "my-orders/<str:order_id>/",
        views.customer_order_detail,
        name="customer_order_detail"
    ),

    # Individual product order details
    path(
        "my-orders/<str:order_id>/items/<int:item_id>/",
        views.customer_order_item_detail,
        name="customer_order_item_detail"
    ),

    # Individual product invoice preview
    path(
        "my-orders/<str:order_id>/items/<int:item_id>/invoice/",
        views.customer_invoice_preview,
        name="customer_invoice_preview"
    ),

    # Individual product invoice PDF download
    path(
        "my-orders/<str:order_id>/items/<int:item_id>/invoice/download/",
        views.customer_invoice_pdf,
        name="customer_invoice_pdf"
    ),

    # Individual product cancellation / return
    path(
        "my-orders/<str:order_id>/items/<int:item_id>/<str:request_type>/",
        views.customer_order_request,
        name="customer_order_item_request"
    ),

    # Parent-level request URL for compatibility
    path(
        "my-orders/<str:order_id>/<str:request_type>/",
        views.customer_order_request,
        name="customer_order_request"
    ),

    # =====================================================
    # ADMIN ORDER URLS
    # =====================================================

    # Admin order list
    path(
        "admin/",
        views.admin_order_list,
        name="admin_order_list"
    ),

    # Admin order details
    path(
        "admin/<str:order_id>/",
        views.admin_order_detail,
        name="admin_order_detail"
    ),

]
