
from django.urls import path
from . import views

app_name = "checkout"

urlpatterns = [
    # Buy Now
    path(
        "buy-now/<int:product_id>/",
        views.buy_now,
        name="buy_now"
    ),

    # Address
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

    # Payment
    path(
        "payment/",
        views.payment_selection,
        name="payment"
    ),

    # Coupon
    path(
        "coupon/apply/",
        views.apply_coupon,
        name="apply_coupon"
    ),

    path(
        "coupon/remove/",
        views.remove_coupon,
        name="remove_coupon"
    ),

    # Order confirmation
    path(
        "confirm/",
        views.confirm_order,
        name="confirm"
    ),

    # Order success
    path(
        "success/<str:order_id>/",
        views.order_success,
        name="order_success"
    ),

    # Cancel checkout
    path(
        "cancel/",
        views.cancel_checkout,
        name="cancel"
    ),

    path(
    "razorpay/verify/",
    views.razorpay_verify_payment,
    name="razorpay_verify"
    ),
]
