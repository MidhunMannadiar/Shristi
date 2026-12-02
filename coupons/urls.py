
from django.urls import path
from . import views

app_name = "coupons"

urlpatterns = [
    path(
        "admin/coupons/",
        views.coupon_list,
        name="coupon_list"
    ),
    path(
        "admin/coupons/add/",
        views.coupon_create,
        name="coupon_create"
    ),
    path(
        "admin/coupons/<int:coupon_id>/edit/",
        views.coupon_update,
        name="coupon_update"
    ),
    path(
        "admin/coupons/<int:coupon_id>/delete/",
        views.coupon_delete,
        name="coupon_delete"
    ),
    path(
        "admin/coupons/<int:coupon_id>/toggle/",
        views.coupon_toggle_status,
        name="coupon_toggle_status"
    ),
]
