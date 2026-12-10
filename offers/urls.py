from django.urls import path
from . import views

app_name = "offers"
urlpatterns = [
    path("admin/offers/", views.dashboard, name="dashboard"),
    path("admin/offers/<str:kind>/add/", views.offer_form, name="offer_add"),
    path("admin/offers/<str:kind>/<int:pk>/edit/", views.offer_form, name="offer_edit"),
    path("admin/offers/<str:kind>/<int:pk>/delete/", views.offer_delete, name="offer_delete"),
    path("admin/offers/referral-settings/", views.referral_settings, name="referral_settings"),
    path("referrals/", views.referral_center, name="referral_center"),
    path("ref/<str:code>/", views.capture_referral, name="capture_referral"),
]
