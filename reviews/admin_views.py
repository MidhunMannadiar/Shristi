
from functools import wraps

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Avg, Count, Q
from django.shortcuts import render, get_object_or_404, redirect

from .models import Review


def admin_required(view_func):
    @wraps(view_func)
    @login_required(login_url="accounts:admin_login")
    def wrapper(request, *args, **kwargs):
        if not request.user.is_active or not request.user.is_admin:
            raise PermissionDenied

        return view_func(request, *args, **kwargs)

    return wrapper


@admin_required
def admin_review_list(request):
    reviews = Review.objects.select_related(
        "customer",
        "product"
    )

    # Search
    search_query = request.GET.get("search", "").strip()

    if search_query:
        reviews = reviews.filter(
            Q(customer__full_name__icontains=search_query) |
            Q(product__name__icontains=search_query) |
            Q(title__icontains=search_query) |
            Q(description__icontains=search_query)
        )

    # Rating filter
    rating_filter = request.GET.get("rating", "")

    if rating_filter in ["1", "2", "3", "4", "5"]:
        reviews = reviews.filter(rating=int(rating_filter))

    # Latest reviews first
    reviews = reviews.order_by("-created_at")

    # Statistics (all reviews, not just filtered results)
    total_reviews = Review.objects.count()

    average_rating = (
        Review.objects.aggregate(
            average=Avg("rating")
        )["average"] or 0
    )

    rating_counts = {
        item["rating"]: item["total"]
        for item in Review.objects.values("rating").annotate(
            total=Count("id")
        )
    }

    # Pagination
    paginator = Paginator(reviews, 10)

    page_obj = paginator.get_page(
        request.GET.get("page")
    )

    context = {
        "reviews": page_obj,
        "page_obj": page_obj,
        "search_query": search_query,
        "rating_filter": rating_filter,
        "total_reviews": total_reviews,
        "average_rating": average_rating,
        "rating_counts": rating_counts,
    }

    return render(
        request,
        "shristi_admin/review_list.html",
        context
    )


@admin_required
def admin_review_detail(request, review_id):
    review = get_object_or_404(
        Review.objects.select_related(
            "customer",
            "product"
        ),
        id=review_id
    )

    return render(
        request,
        "shristi_admin/review_detail.html",
        {
            "review": review,
        }
    )


@admin_required
def admin_review_delete(request, review_id):
    review = get_object_or_404(
        Review.objects.select_related(
            "customer",
            "product"
        ),
        id=review_id
    )

    if request.method == "POST":
        product_name = review.product.name
        customer_name = review.customer.full_name or "Customer"

        review.delete()

        messages.success(
            request,
            f"Review by {customer_name} for {product_name} deleted successfully."
        )

        return redirect("accounts:admin_review_list")

    return render(
        request,
        "shristi_admin/review_delete_confirm.html",
        {
            "review": review,
        }
    )
