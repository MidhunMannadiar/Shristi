
from django.urls import path
from . import views
from reviews import admin_views

app_name = 'reviews'

urlpatterns = [
    path(
        'submit/<int:product_id>/',
        views.submit_review,
        name='submit_review'
    ),
    # REVIEW MANAGEMENT

    path(
        "admin/reviews/",
        admin_views.admin_review_list,
        name="admin_review_list"
    ),

    path(
        "admin/reviews/<int:review_id>/",
        admin_views.admin_review_detail,
        name="admin_review_detail"
    ),

    path(
        "admin/reviews/<int:review_id>/delete/",
        admin_views.admin_review_delete,
        name="admin_review_delete"
    ),
]
