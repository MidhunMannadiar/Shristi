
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

    path(
        "my-orders/<str:order_id>/",
        views.customer_order_detail,
        name="customer_order_detail"
    ),

    # Invoice preview - before generic request URL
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

    # Keep this after the invoice preview URL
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
