from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Count, Sum
from django.shortcuts import render, redirect, get_object_or_404
from django.views.decorators.http import require_POST
from django.utils import timezone

from products.models import Product
from .models import ProductOffer, CategoryOffer, Referral, ReferralProgram, ReferralCode
from .forms import ProductOfferForm, CategoryOfferForm, ReferralProgramForm
from .referrals import attach_referral_to_new_customer


def admin_required(view):
    def wrapped(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect("accounts:admin_login")
        if not request.user.is_admin:
            raise PermissionDenied
        return view(request, *args, **kwargs)
    return wrapped


@admin_required
def dashboard(request):
    now = timezone.now()
    product_offers = ProductOffer.objects.select_related("product").order_by("-created_at")
    category_offers = CategoryOffer.objects.select_related("category").order_by("-created_at")
    referrals = Referral.objects.select_related("referrer", "referred_user", "qualifying_order")
    context = {
        "product_offers": product_offers[:8],
        "category_offers": category_offers[:8],
        "active_product_offers": product_offers.filter(is_active=True, starts_at__lte=now, ends_at__gte=now).count(),
        "active_category_offers": category_offers.filter(is_active=True, starts_at__lte=now, ends_at__gte=now).count(),
        "referral_count": referrals.count(),
        "rewarded_referrals": referrals.filter(status=Referral.Status.REWARDED).count(),
        "pending_referrals": referrals.filter(status=Referral.Status.PENDING).count(),
        "referrals": referrals[:20],
        "program": ReferralProgram.current(),
    }
    return render(request, "offers/admin/dashboard.html", context)


@admin_required
def offer_form(request, kind, pk=None):
    if kind == "product":
        model, form_class, title = ProductOffer, ProductOfferForm, "Product offer"
    elif kind == "category":
        model, form_class, title = CategoryOffer, CategoryOfferForm, "Category offer"
    else:
        raise PermissionDenied
    instance = get_object_or_404(model, pk=pk) if pk else None
    form = form_class(request.POST or None, instance=instance)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, f"{title} saved successfully.")
        return redirect("offers:dashboard")
    return render(request, "offers/admin/offer_form.html", {"form": form, "title": title})


@admin_required
@require_POST
def offer_delete(request, kind, pk):
    model = ProductOffer if kind == "product" else CategoryOffer if kind == "category" else None
    if model is None:
        raise PermissionDenied
    get_object_or_404(model, pk=pk).delete()
    messages.success(request, "Offer deleted.")
    return redirect("offers:dashboard")


@admin_required
def referral_settings(request):
    program = ReferralProgram.current()
    form = ReferralProgramForm(request.POST or None, instance=program)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Referral settings updated.")
        return redirect("offers:dashboard")
    return render(request, "offers/admin/referral_settings.html", {"form": form})


@login_required
def referral_center(request):
    code, _ = ReferralCode.objects.get_or_create(user=request.user)
    referrals = Referral.objects.filter(referrer=request.user).select_related("referred_user", "qualifying_order")
    return render(request, "offers/customer/referral_center.html", {
        "referral_code": code.code,
        "referral_url": request.build_absolute_uri(f"/ref/{code.code}/"),
        "referrals": referrals,
        "rewarded_count": referrals.filter(status=Referral.Status.REWARDED).count(),
    })


def capture_referral(request, code):
    referral_code = ReferralCode.objects.filter(code__iexact=code, user__is_active=True).first()
    if referral_code and (not request.user.is_authenticated or referral_code.user_id != request.user.pk):
        request.session["shristi_referral_code"] = referral_code.code
        messages.success(request, "Referral code applied. Create your account to receive the welcome reward after your first qualifying delivered order.")
    return redirect("accounts:customer_signup")
