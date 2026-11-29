
from django.urls import path
from . import views

app_name = "checkout"

urlpatterns = [
    path(
        "address/",
        views.address_selection,
        name="address"
    ),

    path(
        "address/add/",
        views.add_checkout_address,
        name="add_address"
    ),

    path(
        "address/edit/<int:address_id>/",
        views.edit_checkout_address,
        name="edit_address"
    ),

    path(
        "payment/",
        views.payment_selection,
        name="payment"
    ),

    path(
        "confirm/",
        views.confirm_order,
        name="confirm"
    ),

    path(
        "success/<str:order_id>/",
        views.order_success,
        name="order_success"
    ),

    path(
        "cancel/",
        views.cancel_checkout,
        name="cancel"
    ),
]
