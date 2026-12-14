
from functools import wraps

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import IntegrityError, transaction
from django.db.models import Avg, Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.http import url_has_allowed_host_and_scheme

from products.models import Product
from orders.models import Order, OrderItem

from .forms import ReviewForm
from .models import Review


# ==================================================
# CUSTOMER REVIEW SUBMISSION
# ==================================================

@login_required
def submit_review(request, product_id):

    if request.method != 'POST':
        return redirect('/')

    product = get_object_or_404(
        Product,
        pk=product_id,
        is_active=True
    )

    # Check whether the customer purchased this product
    # and the order is delivered and paid.
    eligible = OrderItem.objects.filter(
        order__user=request.user,
        product=product,
        order__status=Order.OrderStatus.DELIVERED,
        order__payment_status=Order.PaymentStatus.PAID
    ).exists()

    if not eligible:
        messages.error(
            request,
            "You can review this product only after "
            "your order has been delivered and paid."
        )
        return redirect_to_product(request)

    # Prevent duplicate reviews.
    if Review.objects.filter(
        product=product,
        customer=request.user
    ).exists():

        messages.warning(
            request,
            "You have already submitted a review for this product."
        )
        return redirect_to_product(request)

    form = ReviewForm(
        request.POST,
        request.FILES
    )

    if form.is_valid():

        review = form.save(commit=False)

        review.product = product
        review.customer = request.user

        try:
            with transaction.atomic():
                review.save()

            messages.success(
                request,
                "Thank you! Your review has been published successfully."
            )

        except IntegrityError:
            messages.warning(
                request,
                "You have already reviewed this product."
            )

    else:
        for field_errors in form.errors.values():
            for error in field_errors:
                messages.error(request, error)

    return redirect_to_product(request)


def redirect_to_product(request):
    """
    Return to the page from which the review was submitted.
    Only allow redirects to the current host.
    """

    referer = request.META.get('HTTP_REFERER')

    if referer and url_has_allowed_host_and_scheme(
        referer,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure()
    ):
        return redirect(referer)

    return redirect('/')


# ==================================================
# PRODUCT RATING SUMMARY
# ==================================================

def get_product_rating_summary(product):

    result = Review.objects.filter(
        product=product
    ).aggregate(
        average_rating=Avg('rating'),
        total_reviews=Count('id')
    )

    return {
        'average_rating': result['average_rating'] or 0,
        'total_reviews': result['total_reviews'] or 0,
    }


def get_product_rating_summaries(products):

    return products.annotate(
        average_rating=Avg('reviews__rating'),
        total_reviews=Count(
            'reviews',
            distinct=True
        )
    )


# ==================================================
# CUSTOM ADMIN PERMISSION
# ==================================================

def admin_required(view_func):

    @wraps(view_func)
    @login_required(login_url="accounts:admin_login")
    def wrapper(request, *args, **kwargs):

        user = request.user

        is_admin = (
            getattr(user, "is_admin", False)
            or user.is_staff
            or user.is_superuser
        )

        if not user.is_active or not is_admin:
            raise PermissionDenied

        return view_func(request, *args, **kwargs)

    return wrapper


# ==================================================
# ADMIN REVIEW LIST
# ==================================================

@admin_required
def admin_review_list(request):

    reviews = Review.objects.select_related(
        "customer",
        "product"
    )

    # Search
    search_query = request.GET.get(
        "search",
        ""
    ).strip()

    if search_query:
        reviews = reviews.filter(
            Q(customer__full_name__icontains=search_query)
            | Q(product__name__icontains=search_query)
            | Q(title__icontains=search_query)
            | Q(description__icontains=search_query)
        )

    # Rating filter
    rating_filter = request.GET.get(
        "rating",
        ""
    )

    if rating_filter in ["1", "2", "3", "4", "5"]:
        reviews = reviews.filter(
            rating=int(rating_filter)
        )

    # Latest reviews first
    reviews = reviews.order_by("-created_at")

    # Statistics
    total_reviews = Review.objects.count()

    average_rating = (
        Review.objects.aggregate(
            average=Avg("rating")
        )["average"] or 0
    )

    rating_counts = {
        item["rating"]: item["total"]
        for item in Review.objects.values(
            "rating"
        ).annotate(
            total=Count("id")
        )
    }

    # Reply statistics
    replied_reviews = Review.objects.exclude(
        admin_reply=""
    ).count()

    pending_replies = Review.objects.filter(
        admin_reply=""
    ).count()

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
        "replied_reviews": replied_reviews,
        "pending_replies": pending_replies,
    }

    return render(
        request,
        "reviews/admin_review_list.html",
        context
    )


# ==================================================
# ADMIN REVIEW DETAILS AND REPLY
# ==================================================

@admin_required
def admin_review_detail(request, review_id):

    review = get_object_or_404(
        Review.objects.select_related(
            "customer",
            "product"
        ),
        id=review_id
    )

    # Save or update admin reply
    if request.method == "POST":

        admin_reply = request.POST.get(
            "admin_reply",
            ""
        ).strip()

        if not admin_reply:

            messages.error(
                request,
                "Please enter a reply before submitting."
            )

        else:

            review.admin_reply = admin_reply

            review.save(
                update_fields=[
                    "admin_reply",
                    "updated_at"
                ]
            )

            messages.success(
                request,
                "Your reply has been saved successfully."
            )

        return redirect(
            "accounts:admin_review_detail",
            review_id=review.id
        )

    return render(
        request,
        "reviews/admin_review_detail.html",
        {
            "review": review
        }
    )


# ==================================================
# ADMIN DELETE REVIEW
# ==================================================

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

        customer_name = (
            review.customer.full_name or "Customer"
        )

        review.delete()

        messages.success(
            request,
            f"Review by {customer_name} for "
            f"{product_name} deleted successfully."
        )

        return redirect(
            "accounts:admin_review_list"
        )

    return render(
        request,
        "reviews/admin_review_delete_confirm.html",
        {
            "review": review
        }
    )
