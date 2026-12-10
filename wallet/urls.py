from django.urls import path
from . import views

app_name = "wallet"

urlpatterns = [
    path("", views.wallet_detail, name="wallet_detail"),
    path("create-topup/", views.create_wallet_topup, name="create_wallet_topup"),
    path("verify-topup/", views.verify_wallet_topup, name="verify_wallet_topup"),

    path(
        "check-referral-notification/",
        views.check_referral_reward_notification,
        name="check_referral_reward_notification"
    ),

    path(
        "dismiss-referral-notification/",
        views.dismiss_referral_reward_notification,
        name="dismiss_referral_reward_notification"
    ),
]