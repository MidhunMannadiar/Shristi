
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Q
from django.shortcuts import (
    render,
    redirect,
    get_object_or_404,
)
from django.views.decorators.http import require_POST

from accounts.views import admin_required

from .models import Coupon
from .forms import CouponForm


@admin_required
def coupon_list(request):

    coupons = Coupon.objects.all()

    search_query = request.GET.get("q", "").strip()
    status_filter = request.GET.get("status", "")

    # Search coupons
    if search_query:
        coupons = coupons.filter(
            Q(code__icontains=search_query)
        )

    # Filter by status
    if status_filter == "active":
        coupons = coupons.filter(is_active=True)

    elif status_filter == "inactive":
        coupons = coupons.filter(is_active=False)

    # Pagination
    paginator = Paginator(coupons, 10)

    page_number = request.GET.get("page")
    page_obj = paginator.get_page(page_number)

    context = {
        "coupons": page_obj,
        "page_obj": page_obj,
        "search_query": search_query,
        "status_filter": status_filter,
    }

    return render(
        request,
        "coupons/admin/coupon_list.html",
        context
    )


@admin_required
def coupon_create(request):

    if request.method == "POST":
        form = CouponForm(request.POST)

        if form.is_valid():
            form.save()

            messages.success(
                request,
                "Coupon created successfully."
            )

            return redirect("coupons:coupon_list")

    else:
        form = CouponForm()

    context = {
        "form": form,
        "title": "Create Coupon",
        "button_text": "Create Coupon",
    }

    return render(
        request,
        "coupons/admin/coupon_form.html",
        context
    )


@admin_required
def coupon_update(request, coupon_id):

    coupon = get_object_or_404(
        Coupon,
        id=coupon_id
    )

    if request.method == "POST":
        form = CouponForm(
            request.POST,
            instance=coupon
        )

        if form.is_valid():
            form.save()

            messages.success(
                request,
                "Coupon updated successfully."
            )

            return redirect("coupons:coupon_list")

    else:
        form = CouponForm(instance=coupon)

    context = {
        "form": form,
        "coupon": coupon,
        "title": "Edit Coupon",
        "button_text": "Update Coupon",
    }

    return render(
        request,
        "coupons/admin/coupon_form.html",
        context
    )


@admin_required
def coupon_delete(request, coupon_id):

    coupon = get_object_or_404(
        Coupon,
        id=coupon_id
    )

    if request.method == "POST":
        coupon.delete()

        messages.success(
            request,
            "Coupon deleted successfully."
        )

        return redirect("coupons:coupon_list")

    context = {
        "coupon": coupon,
    }

    return render(
        request,
        "coupons/admin/coupon_delete.html",
        context
    )


@admin_required
@require_POST
def coupon_toggle_status(request, coupon_id):

    coupon = get_object_or_404(
        Coupon,
        id=coupon_id
    )

    coupon.is_active = not coupon.is_active
    coupon.save(update_fields=["is_active", "updated_at"])

    if coupon.is_active:
        messages.success(
            request,
            "Coupon activated successfully."
        )

    else:
        messages.success(
            request,
            "Coupon deactivated successfully."
        )

    return redirect("coupons:coupon_list")
