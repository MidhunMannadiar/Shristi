
from django.urls import path
from . import views

app_name = "customer_orders"

urlpatterns = [

    path(
        "",
        views.customer_order_list,
        name="my_orders"
    ),

    path(
        "<str:order_id>/",
        views.customer_order_detail,
        name="order_detail"
    ),

]
