from django.urls import path
from . import views

app_name = "orders"

urlpatterns = [

    # CUSTOMER ORDER URLS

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

    # Parent invoice
    path(
        "my-orders/<str:order_id>/invoice/",
        views.customer_invoice_preview,
        name="customer_invoice_preview"
    ),

    path(
        "my-orders/<str:order_id>/invoice/download/",
        views.customer_invoice_pdf,
        name="customer_invoice_pdf"
    ),

    # Individual product cancellation / return
    path(
        "my-orders/<str:order_id>/items/<int:item_id>/<str:request_type>/",
        views.customer_order_request,
        name="customer_order_item_request"
    ),

    # Keep the old parent-level request URL for compatibility
    path(
        "my-orders/<str:order_id>/<str:request_type>/",
        views.customer_order_request,
        name="customer_order_request"
    ),

    # ADMIN ORDER URLS

    path(
        "admin/",
        views.admin_order_list,
        name="admin_order_list"
    ),

    path(
        "admin/<str:order_id>/",
        views.admin_order_detail,
        name="admin_order_detail"
    ),
]