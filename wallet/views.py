
from decimal import Decimal, InvalidOperation

import razorpay

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.http import JsonResponse
from django.shortcuts import render
from django.views.decorators.http import require_POST
import uuid

from .models import Wallet, WalletTopUp, WalletTransaction
from .services import credit_wallet
from django.shortcuts import redirect, get_object_or_404
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme

from .models import ReferralRewardNotification
from django.views.decorators.http import require_GET

def get_razorpay_client():
    return razorpay.Client(
        auth=(
            settings.RAZORPAY_KEY_ID,
            settings.RAZORPAY_KEY_SECRET
        )
    )


@login_required
def wallet_detail(request):

    wallet, created = Wallet.objects.get_or_create(
        user=request.user
    )

    transactions = wallet.transactions.filter(
        status=WalletTransaction.Status.SUCCESS
    ).order_by("-created_at")

    paginator = Paginator(transactions, 10)
    page_obj = paginator.get_page(request.GET.get("page"))

    context = {
        "wallet": wallet,
        "transactions": page_obj,
        "page_obj": page_obj,
        "razorpay_key_id": settings.RAZORPAY_KEY_ID,
    }

    return render(
        request,
        "wallet/wallet.html",
        context
    )


@login_required
@require_POST
def create_wallet_topup(request):

    try:
        amount = Decimal(
            request.POST.get("amount", "")
        ).quantize(Decimal("0.01"))

    except (InvalidOperation, ValueError):
        return JsonResponse({
            "success": False,
            "message": "Please enter a valid amount."
        }, status=400)

    if not amount.is_finite() or amount < Decimal("1.00"):
        return JsonResponse({
            "success": False,
            "message": "Minimum wallet top-up amount is ₹1."
        }, status=400)

    if amount > Decimal("100000.00"):
        return JsonResponse({
            "success": False,
            "message": "Maximum wallet top-up amount is ₹1,00,000."
        }, status=400)

    wallet, created = Wallet.objects.get_or_create(
        user=request.user
    )

    amount_in_paise = int(amount * 100)

    try:
        client = get_razorpay_client()

        razorpay_order = client.order.create({
            "amount": amount_in_paise,
            "currency": "INR",
            "receipt": f"wallet_{request.user.pk}_{uuid.uuid4().hex[:12]}",
            "notes": {
                "user_id": str(request.user.pk),
                "purpose": "Shristi wallet top-up"
            }
        })

        topup = WalletTopUp.objects.create(
            wallet=wallet,
            amount=amount,
            razorpay_order_id=razorpay_order["id"]
        )

        return JsonResponse({
            "success": True,
            "key_id": settings.RAZORPAY_KEY_ID,
            "order_id": razorpay_order["id"],
            "amount": amount_in_paise,
            "currency": "INR",
            "topup_id": topup.pk,
            "name": "Shristi",
            "description": "Wallet Top-up"
        })

    except Exception:
        return JsonResponse({
            "success": False,
            "message": "Unable to create payment order. Please try again."
        }, status=500)


@login_required
@require_POST
def verify_wallet_topup(request):

    topup_id = request.POST.get("topup_id")
    razorpay_order_id = request.POST.get("razorpay_order_id")
    razorpay_payment_id = request.POST.get("razorpay_payment_id")
    razorpay_signature = request.POST.get("razorpay_signature")

    if not all([
        topup_id,
        razorpay_order_id,
        razorpay_payment_id,
        razorpay_signature
    ]):
        return JsonResponse({
            "success": False,
            "message": "Payment verification details are missing."
        }, status=400)

    try:
        topup = WalletTopUp.objects.get(
            pk=topup_id,
            wallet__user=request.user
        )

    except WalletTopUp.DoesNotExist:
        return JsonResponse({
            "success": False,
            "message": "Wallet top-up not found."
        }, status=404)

    if topup.status == WalletTopUp.Status.SUCCESS:
        return JsonResponse({
            "success": True,
            "message": "This wallet top-up has already been credited."
        })

    if topup.razorpay_order_id != razorpay_order_id:
        return JsonResponse({
            "success": False,
            "message": "Invalid payment order."
        }, status=400)

    try:
        client = get_razorpay_client()

        client.utility.verify_payment_signature({
            "razorpay_order_id": razorpay_order_id,
            "razorpay_payment_id": razorpay_payment_id,
            "razorpay_signature": razorpay_signature
        })

        payment = client.payment.fetch(razorpay_payment_id)

        if (
            payment.get("order_id") != razorpay_order_id
            or payment.get("status") != "captured"
            or int(payment.get("amount", 0)) != int(topup.amount * 100)
            or payment.get("currency") != "INR"
        ):
            return JsonResponse({
                "success": False,
                "message": "Payment is not captured or its details do not match."
            }, status=400)

        with transaction.atomic():

            locked_topup = WalletTopUp.objects.select_for_update().get(
                pk=topup.pk,
                wallet__user=request.user
            )

            if locked_topup.status == WalletTopUp.Status.SUCCESS:
                return JsonResponse({
                    "success": True,
                    "message": "Wallet top-up already credited."
                })

            if (
                locked_topup.razorpay_order_id != razorpay_order_id
                or locked_topup.amount != topup.amount
            ):
                return JsonResponse({
                    "success": False,
                    "message": "Wallet top-up details do not match."
                }, status=400)

            credit_wallet(
                wallet_id=locked_topup.wallet_id,
                amount=locked_topup.amount,
                reference=f"WALLET_TOPUP_{locked_topup.pk}",
                description="Money added through Razorpay"
            )

            locked_topup.razorpay_payment_id = razorpay_payment_id
            locked_topup.status = WalletTopUp.Status.SUCCESS

            locked_topup.save(update_fields=[
                "razorpay_payment_id",
                "status",
                "updated_at"
            ])

        return JsonResponse({
            "success": True,
            "message": "Money added to your Shristi Wallet successfully."
        })

    except razorpay.errors.SignatureVerificationError:
        return JsonResponse({
            "success": False,
            "message": "Payment signature verification failed."
        }, status=400)

    except Exception:
        return JsonResponse({
            "success": False,
            "message": "Unable to verify payment. Please contact support if money was deducted."
        }, status=500)



@login_required
@require_GET
def check_referral_reward_notification(request):

    notification = (
        ReferralRewardNotification.objects
        .filter(
            user=request.user,
            dismissed_at__isnull=True
        )
        .first()
    )

    if not notification:
        return JsonResponse({
            "success": True,
            "notification": None
        })

    return JsonResponse({
        "success": True,
        "notification": {
            "id": notification.pk,
            "amount": str(notification.amount),
            "reward_type": notification.get_reward_type_display(),
        }
    })

@login_required
@require_POST
def dismiss_referral_reward_notification(request):

    notification_id = request.POST.get("notification_id")

    notification = get_object_or_404(
        ReferralRewardNotification,
        pk=notification_id,
        user=request.user,
        dismissed_at__isnull=True
    )

    notification.dismissed_at = timezone.now()

    notification.save(
        update_fields=["dismissed_at"]
    )

    action = request.POST.get("action")

    # AJAX request
    if request.headers.get("x-requested-with") == "XMLHttpRequest":

        response_data = {
            "success": True,
            "redirect_url": None
        }

        if action == "wallet":
            from django.urls import reverse
            response_data["redirect_url"] = reverse(
                "wallet:wallet_detail"
            )

        return JsonResponse(response_data)

    # Normal form submission fallback
    if action == "wallet":
        return redirect("wallet:wallet_detail")

    next_url = request.POST.get("next", "")

    if url_has_allowed_host_and_scheme(
        next_url,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure()
    ):
        return redirect(next_url)

    return redirect("wallet:wallet_detail")