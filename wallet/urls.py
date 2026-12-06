
from django.urls import path

from . import views


app_name = "wallet"

urlpatterns = [
    path("", views.wallet_detail, name="wallet_detail"),

    path(
        "create-topup/",
        views.create_wallet_topup,
        name="create_wallet_topup"
    ),

    path(
        "verify-topup/",
        views.verify_wallet_topup,
        name="verify_wallet_topup"
    ),
]
