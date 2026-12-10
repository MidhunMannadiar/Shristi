
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.views.decorators.http import require_POST
from django.http import JsonResponse

from products.models import Product
from .services import (
    get_wishlist,
    add_to_wishlist,
    remove_from_wishlist,
)


def is_ajax_request(request):
    """Check whether the request expects a JSON response."""

    return (
        request.headers.get("X-Requested-With") == "XMLHttpRequest"
        or "application/json" in request.headers.get("Accept", "")
    )


def wishlist_json_response(request, product, message, action):
    """Return a consistent AJAX response for wishlist actions."""

    return JsonResponse({
        "success": True,
        "message": message,
        "product_id": product.id,
        "action": action,
        "wishlist_count": len(get_wishlist(request)),
    })


@login_required
def wishlist_detail(request):
    """Display the logged-in customer's wishlist."""

    wishlist_products = get_wishlist(request)

    return render(
        request,
        "wishlist/wishlist.html",
        {
            "wishlist_products": wishlist_products,
        }
    )


@login_required
@require_POST
def add_wishlist(request, product_id):
    """Add a product to the customer's wishlist."""

    product = get_object_or_404(
        Product,
        id=product_id,
        is_active=True,
        category__is_active=True
    )

    add_to_wishlist(request, product)

    message = "Product added to your wishlist."

    if is_ajax_request(request):
        return wishlist_json_response(
            request,
            product,
            message,
            "added"
        )

    messages.success(request, message)

    return redirect(
        request.META.get(
            "HTTP_REFERER",
            "wishlist:wishlist_detail"
        )
    )


@login_required
@require_POST
def remove_wishlist(request, product_id):
    """Remove a product from the customer's wishlist."""

    product = get_object_or_404(
        Product,
        id=product_id
    )

    remove_from_wishlist(request, product)

    message = "Product removed from your wishlist."

    if is_ajax_request(request):
        return wishlist_json_response(
            request,
            product,
            message,
            "removed"
        )

    messages.success(request, message)

    return redirect(
        request.META.get(
            "HTTP_REFERER",
            "wishlist:wishlist_detail"
        )
    )
