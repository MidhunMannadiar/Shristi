
from django.shortcuts import render, get_object_or_404, redirect
from django.core.paginator import Paginator
from django.db.models import Q, Avg, Count
from django.http import JsonResponse
from django.urls import reverse
from django.conf import settings
from django.contrib import messages
from django.core.mail import EmailMessage
from django.core.exceptions import ValidationError
from django.db import IntegrityError
from decimal import Decimal, InvalidOperation
import logging

from products.models import Product, Category
from wishlist.services import get_wishlist
from orders.models import Order, OrderItem
from reviews.models import Review
from reviews.forms import ReviewForm

from .forms import ContactForm


def home(request):
    categories = Category.objects.filter(
        is_active=True
    ).order_by("-created_at")

    contact_form = ContactForm(request.POST or None)

    if request.method == "POST":
        if contact_form.is_valid():
            name = contact_form.cleaned_data["name"]
            email = contact_form.cleaned_data["email"]
            subject = contact_form.cleaned_data["subject"]
            message = contact_form.cleaned_data["message"]

            try:
                email_message = EmailMessage(
                    subject=f"Shristi Contact: {subject}",
                    body=(
                        f"Name: {name}\n"
                        f"Email: {email}\n\n"
                        f"Message:\n{message}"
                    ),
                    from_email=settings.DEFAULT_FROM_EMAIL,
                    to=[settings.CONTACT_EMAIL],
                    reply_to=[email],
                )

                email_message.send(fail_silently=False)

                messages.success(
                    request,
                    "Thank you! Your message has been sent successfully."
                )

                return redirect("storefront:home")

            except Exception:
                logging.exception(
                    "Shristi contact form email sending failed."
                )

                messages.error(
                    request,
                    "Sorry, your message could not be sent. Please try again."
                )

    context = {
        "categories": categories,
        "contact_form": contact_form,
    }

    return render(
        request,
        "storefront/home.html",
        context
    )


def all_categories(request):
    categories = Category.objects.filter(
        is_active=True
    ).order_by("-created_at")

    context = {
        "categories": categories,
    }

    return render(
        request,
        "storefront/all_categories.html",
        context
    )


def shop(request):
    products = Product.objects.filter(
        is_active=True,
        category__is_active=True
    ).select_related("category")

    # Search products and categories
    search_query = request.GET.get("q", "").strip()

    if search_query:
        products = products.filter(
            Q(name__icontains=search_query) |
            Q(description__icontains=search_query) |
            Q(sku__icontains=search_query) |
            Q(category__name__icontains=search_query)
        )

    # Sorting options
    sort_options = {
        "newest": "-created_at",
        "oldest": "created_at",
        "price_low": "effective_price_ascending",
        "price_high": "effective_price_descending",
        "name_az": "name",
        "name_za": "-name",
    }

    sort_by = request.GET.get("sort", "newest")

    if sort_by not in sort_options:
        sort_by = "newest"

    # Active categories
    categories = Category.objects.filter(
        is_active=True
    ).order_by("name")

    # Category filtering
    selected_categories = request.GET.getlist("category")

    if selected_categories:
        products = products.filter(
            category__id__in=selected_categories
        )

    # Price filtering
    min_price = request.GET.get("min_price", "")
    max_price = request.GET.get("max_price", "")

    # Products per page
    per_page_options = [6, 10, 20, 30]

    try:
        per_page = int(request.GET.get("per_page", 6))
    except (ValueError, TypeError):
        per_page = 6

    if per_page not in per_page_options:
        per_page = 6

    # Availability filtering
    availability = request.GET.get("availability", "")

    if availability == "in_stock":
        products = products.filter(stock__gt=0)

    elif availability == "out_of_stock":
        products = products.filter(stock=0)

    # Calculate ratings using ALL customer reviews.
    # No approval/status filtering is required.
    products = products.annotate(
        average_rating=Avg("reviews__rating"),
        total_reviews=Count("reviews", distinct=True)
    )

    # Convert queryset into a list for price filtering and sorting
    product_list = list(products)

    if min_price:
        try:
            minimum = Decimal(min_price)

            product_list = [
                product for product in product_list
                if product.selling_price >= minimum
            ]

        except (InvalidOperation, ValueError, TypeError):
            min_price = ""

    if max_price:
        try:
            maximum = Decimal(max_price)

            product_list = [
                product for product in product_list
                if product.selling_price <= maximum
            ]

        except (InvalidOperation, ValueError, TypeError):
            max_price = ""

    # Apply sorting
    if sort_by == "price_low":
        product_list.sort(
            key=lambda product: (
                product.selling_price,
                product.name.lower()
            )
        )

    elif sort_by == "price_high":
        product_list.sort(
            key=lambda product: (
                product.selling_price,
                product.name.lower()
            ),
            reverse=True
        )

    elif sort_by == "oldest":
        product_list.sort(
            key=lambda product: product.created_at
        )

    elif sort_by == "name_az":
        product_list.sort(
            key=lambda product: product.name.lower()
        )

    elif sort_by == "name_za":
        product_list.sort(
            key=lambda product: product.name.lower(),
            reverse=True
        )

    else:
        product_list.sort(
            key=lambda product: product.created_at,
            reverse=True
        )

    # Pagination
    paginator = Paginator(product_list, per_page)

    page_number = request.GET.get("page")
    page_obj = paginator.get_page(page_number)

    # Wishlist product IDs
    wishlist_products = get_wishlist(request)

    wishlist_product_ids = [
        product.id for product in wishlist_products
    ]

    context = {
        "products": page_obj,
        "categories": categories,
        "page_obj": page_obj,
        "per_page": per_page,
        "per_page_options": per_page_options,
        "sort_by": sort_by,
        "sort_options": sort_options,
        "selected_categories": selected_categories,
        "min_price": min_price,
        "max_price": max_price,
        "availability": availability,
        "search_query": search_query,
        "wishlist_product_ids": wishlist_product_ids,
    }

    return render(
        request,
        "storefront/shop.html",
        context
    )


def search_suggestions(request):
    query = request.GET.get("q", "").strip()

    # Return empty results for short searches
    if len(query) < 2:
        return JsonResponse({"results": []})

    products = Product.objects.filter(
        is_active=True,
        category__is_active=True
    ).filter(
        Q(name__icontains=query) |
        Q(description__icontains=query) |
        Q(sku__icontains=query) |
        Q(category__name__icontains=query)
    ).select_related(
        "category"
    ).distinct().order_by(
        "name"
    )[:6]

    results = []

    for product in products:
        results.append({
            "name": product.name,
            "price": str(product.selling_price),
            "image": (
                product.main_image.url
                if product.main_image
                else ""
            ),
            "url": reverse(
                "storefront:product_detail",
                kwargs={"slug": product.slug}
            ),
        })

    return JsonResponse({
        "results": results
    })


def product_detail(request, slug):
    product = get_object_or_404(
        Product,
        slug=slug,
        is_active=True,
        category__is_active=True
    )

    # Product gallery images
    gallery_images = product.gallery_images.all()

    # Similar products with ratings from ALL reviews
    similar_products = Product.objects.filter(
        category=product.category,
        is_active=True,
        category__is_active=True
    ).exclude(
        id=product.id
    ).annotate(
        average_rating=Avg("reviews__rating"),
        total_reviews=Count("reviews", distinct=True)
    ).order_by(
        "-created_at"
    )[:3]

    # Wishlist
    wishlist_products = get_wishlist(request)
    is_in_wishlist = product in wishlist_products

    # Product pricing
    from offers.services import get_product_pricing

    pricing = get_product_pricing(product)

    # Get ALL customer reviews.
    # Reviews are published immediately after submission.
    reviews = Review.objects.filter(
        product=product
    ).select_related(
        "customer"
    ).order_by(
        "-created_at"
    )

    # Rating summary using all reviews
    rating_summary = reviews.aggregate(
        average_rating=Avg("rating"),
        total_reviews=Count("id")
    )

    average_rating = rating_summary["average_rating"] or 0
    total_reviews = rating_summary["total_reviews"] or 0

    # Review pagination
    review_paginator = Paginator(reviews, 5)

    review_page_number = request.GET.get("reviews_page")

    reviews_page_obj = review_paginator.get_page(
        review_page_number
    )

    # Review submission eligibility
    can_review = False
    has_reviewed = False
    existing_review = None

    if request.user.is_authenticated:

        # Check whether this customer has already reviewed
        existing_review = Review.objects.filter(
            product=product,
            customer=request.user
        ).first()

        has_reviewed = existing_review is not None

        # Only customers with a delivered and paid order
        # can submit a review.
        if not has_reviewed:
            can_review = OrderItem.objects.filter(
                order__user=request.user,
                product=product,
                order__status=Order.OrderStatus.DELIVERED,
                order__payment_status=Order.PaymentStatus.PAID
            ).exists()

    # Review form
    review_form = ReviewForm()

    context = {
        "product": product,
        "pricing": pricing,
        "gallery_images": gallery_images,
        "similar_products": similar_products,
        "is_in_wishlist": is_in_wishlist,

        # Review information
        "reviews": reviews_page_obj,
        "reviews_page_obj": reviews_page_obj,
        "average_rating": average_rating,
        "total_reviews": total_reviews,
        "can_review": can_review,
        "has_reviewed": has_reviewed,
        "existing_review": existing_review,
        "review_form": review_form,
    }

    return render(
        request,
        "storefront/product_detail.html",
        context
    )
