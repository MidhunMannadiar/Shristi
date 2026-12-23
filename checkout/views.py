
from decimal import Decimal
import json
import logging

import razorpay

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Sum
from django.http import JsonResponse
from django.shortcuts import render, redirect, get_object_or_404
from django.urls import reverse
from django.views.decorators.http import require_POST
from django.views.decorators.cache import never_cache

from accounts.models import Address
from accounts.forms import AddressForm
from cart.models import CartItem
from products.models import Product, InventoryTransaction
from orders.models import Order, OrderItem
from coupons.models import Coupon

from wallet.models import Wallet, WalletReservation
from wallet.services import (
    reserve_wallet,
    consume_wallet_reservation,
    release_wallet_reservation,
)


FREE_SHIPPING_THRESHOLD = Decimal("499.00")
SHIPPING_CHARGE = Decimal("49.00")
CENT = Decimal("0.01")

logger = logging.getLogger(__name__)


# ---------------------------------------------------------
# CHECKOUT SESSION HELPERS
# ---------------------------------------------------------

def clear_checkout_selection(request):
    """Clear checkout selection, address, payment and coupon."""

    request.session.pop("checkout_selected_products", None)
    request.session.pop("checkout_address_id", None)
    request.session.pop("checkout_payment_method", None)
    request.session.pop("checkout_coupon_id", None)
    request.session.pop("razorpay_pending_order_id", None)
    request.session.pop("razorpay_pending_source", None)


def clear_direct_buy_checkout(request):
    """Clear the separate Buy Now checkout session."""

    request.session.pop("direct_buy_checkout", None)


def get_selected_cart_product_ids(request):
    selected_ids = request.session.get(
        "checkout_selected_products",
        []
    )

    if not isinstance(selected_ids, list) or not selected_ids:
        return []

    try:
        selected_ids = [int(product_id) for product_id in selected_ids]
    except (TypeError, ValueError):
        return []

    return list(dict.fromkeys(selected_ids))


def get_direct_buy_product(request):

    direct_buy = request.session.get("direct_buy_checkout")

    if not direct_buy:
        return None

    try:
        product_id = int(direct_buy.get("product_id"))
    except (TypeError, ValueError, AttributeError):
        return None

    return Product.objects.filter(id=product_id).first()


def direct_buy_return_url(request):

    product = get_direct_buy_product(request)

    if product:
        return reverse(
            "storefront:product_detail",
            kwargs={"slug": product.slug}
        )

    return reverse("storefront:shop")


# ---------------------------------------------------------
# WALLET HELPERS
# ---------------------------------------------------------

def get_wallet_available_balance(user):
    """
    Return the wallet balance excluding funds reserved
    for other pending orders.
    """

    wallet = Wallet.objects.filter(user=user).first()

    if not wallet:
        return Decimal("0.00")

    reserved_amount = (
        WalletReservation.objects.filter(
            wallet=wallet,
            status=WalletReservation.Status.RESERVED
        ).aggregate(
            total=Sum("amount")
        )["total"]
        or Decimal("0.00")
    )

    return max(
        wallet.balance - reserved_amount,
        Decimal("0.00")
    ).quantize(CENT)


def get_wallet_for_user(user):
    """Return the customer's wallet, creating it if necessary."""

    wallet, _ = Wallet.objects.get_or_create(
        user=user
    )

    return wallet


def release_order_wallet_reservation(order):
    """Release a pending reservation if one exists."""

    try:
        reservation = WalletReservation.objects.filter(
            order=order
        ).first()

        if not reservation:
            return

        if reservation.status == WalletReservation.Status.RESERVED:
            release_wallet_reservation(order)

    except Exception:
        logger.exception(
            "Could not release wallet reservation for order %s",
            order.order_id
        )
        raise


# ---------------------------------------------------------
# COUPON HELPERS
# ---------------------------------------------------------

def add_coupon_to_checkout_data(request, checkout_data):

    data = dict(checkout_data)

    data["applied_coupon"] = None
    data["coupon_code"] = ""
    data["coupon_discount"] = Decimal("0.00")
    data["coupon_applied"] = False

    coupon_id = request.session.get("checkout_coupon_id")

    if not coupon_id:
        return data

    coupon = Coupon.objects.filter(id=coupon_id).first()

    if not coupon or not coupon.is_valid():

        request.session.pop("checkout_coupon_id", None)

        messages.warning(
            request,
            "The applied coupon is no longer valid."
        )

        return data

    if data["product_total"] < coupon.min_order_amount:

        request.session.pop("checkout_coupon_id", None)

        messages.warning(
            request,
            "The order total no longer meets the minimum "
            "amount for this coupon."
        )

        return data

    coupon_discount = coupon.calculate_discount(
        data["product_total"]
    )

    if coupon_discount <= 0:

        request.session.pop("checkout_coupon_id", None)

        messages.warning(
            request,
            "This coupon cannot be applied to your order."
        )

        return data

    data["applied_coupon"] = coupon
    data["coupon_code"] = coupon.code
    data["coupon_discount"] = coupon_discount
    data["coupon_applied"] = True

    data["grand_total"] = (
        data["product_total"]
        - coupon_discount
        + data["shipping_charge"]
    )

    return data


def get_coupon_for_order(request, product_total):
    """
    Revalidate and lock the coupon during order placement.
    Must be called inside transaction.atomic().
    """

    coupon_id = request.session.get("checkout_coupon_id")

    if not coupon_id:
        return None, Decimal("0.00"), True

    try:
        coupon_id = int(coupon_id)

    except (TypeError, ValueError):

        request.session.pop("checkout_coupon_id", None)

        messages.error(
            request,
            "Your coupon session is invalid. "
            "Please apply the coupon again."
        )

        return None, Decimal("0.00"), False

    coupon = (
        Coupon.objects
        .select_for_update()
        .filter(id=coupon_id)
        .first()
    )

    if not coupon or not coupon.is_valid():

        request.session.pop("checkout_coupon_id", None)

        messages.error(
            request,
            "This coupon is no longer available. "
            "Please review your order."
        )

        return None, Decimal("0.00"), False

    if product_total < coupon.min_order_amount:

        request.session.pop("checkout_coupon_id", None)

        messages.error(
            request,
            "Your order does not meet the minimum "
            "amount required for this coupon."
        )

        return None, Decimal("0.00"), False

    coupon_discount = coupon.calculate_discount(product_total)

    if coupon_discount <= 0:

        request.session.pop("checkout_coupon_id", None)

        messages.error(
            request,
            "This coupon cannot be applied to your order."
        )

        return None, Decimal("0.00"), False

    return coupon, coupon_discount, True


def increase_coupon_usage(coupon):

    if not coupon:
        return

    coupon.used_count += 1
    coupon.save(update_fields=["used_count"])


# ---------------------------------------------------------
# BUY NOW
# ---------------------------------------------------------

@require_POST
def buy_now(request, product_id):

    product = get_object_or_404(
        Product,
        id=product_id,
        is_active=True,
        category__is_active=True
    )

    try:
        quantity = int(request.POST.get("quantity", 1))

        if quantity < 1:
            raise ValueError

    except (ValueError, TypeError):

        messages.error(
            request,
            "Please select a valid quantity."
        )

        return redirect(
            "storefront:product_detail",
            slug=product.slug
        )

    if product.stock <= 0:

        messages.warning(
            request,
            f"{product.name} is currently out of stock."
        )

        return redirect(
            "storefront:product_detail",
            slug=product.slug
        )

    if quantity > product.stock:

        messages.error(
            request,
            f"Only {product.stock} units of "
            f"{product.name} are available."
        )

        return redirect(
            "storefront:product_detail",
            slug=product.slug
        )

    clear_checkout_selection(request)

    request.session["direct_buy_checkout"] = {
        "product_id": product.id,
        "quantity": quantity,
    }

    if not request.user.is_authenticated:

        messages.info(
            request,
            "Please log in to continue with your purchase."
        )

        login_url = reverse("accounts:customer_login")
        next_url = reverse("checkout:address")

        return redirect(f"{login_url}?next={next_url}")

    return redirect("checkout:address")


# ---------------------------------------------------------
# DIRECT BUY CHECKOUT DATA
# ---------------------------------------------------------

def get_direct_buy_data(request):

    direct_buy = request.session.get("direct_buy_checkout")

    if not direct_buy:
        return None

    try:
        product_id = int(direct_buy.get("product_id"))
        quantity = int(direct_buy.get("quantity"))

        if quantity < 1:
            raise ValueError

    except (ValueError, TypeError, AttributeError):

        clear_direct_buy_checkout(request)
        clear_checkout_selection(request)

        messages.error(
            request,
            "Your direct checkout session is invalid. "
            "Please select the product again."
        )

        return None

    product = (
        Product.objects
        .filter(
            id=product_id,
            is_active=True,
            category__is_active=True
        )
        .select_related("category")
        .first()
    )

    if not product:

        clear_direct_buy_checkout(request)
        clear_checkout_selection(request)

        messages.error(
            request,
            "This product is no longer available."
        )

        return None

    if product.stock <= 0:

        messages.warning(
            request,
            f"{product.name} is currently out of stock."
        )

        return None

    if quantity > product.stock:

        messages.warning(
            request,
            f"Only {product.stock} units of "
            f"{product.name} are currently available."
        )

        return None

    unit_price = product.selling_price
    total_price = unit_price * quantity

    discount_per_item = max(
        product.original_price - product.selling_price,
        Decimal("0.00")
    )

    discount_total = discount_per_item * quantity
    original_total = product.original_price * quantity
    product_total = total_price

    shipping_charge = (
        Decimal("0.00")
        if product_total >= FREE_SHIPPING_THRESHOLD
        else SHIPPING_CHARGE
    )

    grand_total = product_total + shipping_charge

    cart_items = [{
        "product": product,
        "quantity": quantity,
        "unit_price": unit_price,
        "total_price": total_price,
        "is_out_of_stock": False,
    }]

    checkout_data = {
        "cart_items": cart_items,
        "original_total": original_total,
        "product_total": product_total,
        "discount_total": discount_total,
        "shipping_charge": shipping_charge,
        "free_shipping_threshold": FREE_SHIPPING_THRESHOLD,
        "grand_total": grand_total,
        "is_direct_buy": True,
        "direct_buy_product": product,
    }

    return add_coupon_to_checkout_data(
        request,
        checkout_data
    )


# ---------------------------------------------------------
# NORMAL CART CHECKOUT DATA
# ---------------------------------------------------------

def get_checkout_data(request):

    if request.session.get("direct_buy_checkout"):
        return get_direct_buy_data(request)

    selected_product_ids = get_selected_cart_product_ids(request)

    if not selected_product_ids:

        messages.warning(
            request,
            "Please select at least one product "
            "from your cart to continue."
        )

        return None

    selected_cart_items = list(
        CartItem.objects
        .filter(
            user=request.user,
            product_id__in=selected_product_ids
        )
        .select_related(
            "product",
            "product__category"
        )
        .order_by("product_id")
    )

    if len(selected_cart_items) != len(selected_product_ids):

        messages.warning(
            request,
            "Some selected products are no longer "
            "in your cart. Please select your products again."
        )

        clear_checkout_selection(request)

        return None

    cart_items = []

    for cart_item in selected_cart_items:

        product = cart_item.product

        if (
            not product.is_active
            or not product.category.is_active
        ):

            messages.warning(
                request,
                f"{product.name} is currently unavailable."
            )

            return None

        if product.stock <= 0:

            messages.warning(
                request,
                f"{product.name} is currently out of stock."
            )

            return None

        if cart_item.quantity > product.stock:

            messages.warning(
                request,
                f"Only {product.stock} units of "
                f"{product.name} are currently available. "
                "Please update your cart."
            )

            return None

        cart_items.append({
            "product": product,
            "quantity": cart_item.quantity,
            "unit_price": product.selling_price,
            "total_price": (
                product.selling_price * cart_item.quantity
            ),
            "is_out_of_stock": False,
        })

    product_total = sum(
        (item["total_price"] for item in cart_items),
        Decimal("0.00")
    )

    discount_total = sum(
        (
            max(
                item["product"].original_price
                - item["product"].selling_price,
                Decimal("0.00")
            )
            * item["quantity"]
            for item in cart_items
        ),
        Decimal("0.00")
    )

    original_total = product_total + discount_total

    shipping_charge = (
        Decimal("0.00")
        if product_total >= FREE_SHIPPING_THRESHOLD
        else SHIPPING_CHARGE
    )

    grand_total = product_total + shipping_charge

    checkout_data = {
        "cart_items": cart_items,
        "original_total": original_total,
        "product_total": product_total,
        "discount_total": discount_total,
        "shipping_charge": shipping_charge,
        "free_shipping_threshold": FREE_SHIPPING_THRESHOLD,
        "grand_total": grand_total,
        "is_direct_buy": False,
    }

    return add_coupon_to_checkout_data(
        request,
        checkout_data
    )


# ---------------------------------------------------------
# CHECKOUT VALIDATION
# ---------------------------------------------------------

def redirect_if_cart_invalid(request):

    checkout_data = get_checkout_data(request)

    if checkout_data is None:

        if request.session.get("direct_buy_checkout"):
            return redirect(direct_buy_return_url(request))

        return redirect("cart:cart_detail")

    return checkout_data


# ---------------------------------------------------------
# ADDRESS SELECTION
# ---------------------------------------------------------

@never_cache
@login_required(login_url="accounts:customer_login")
def address_selection(request):

    checkout_data = redirect_if_cart_invalid(request)

    if not isinstance(checkout_data, dict):
        return checkout_data

    addresses = Address.objects.filter(
        user=request.user
    ).order_by(
        "-is_default",
        "-created_at"
    )

    if request.method == "POST":

        address_id = request.POST.get("address_id")

        selected_address = addresses.filter(
            id=address_id
        ).first()

        if not selected_address:

            messages.error(
                request,
                "Please select a valid delivery address."
            )

            return redirect("checkout:address")

        request.session["checkout_address_id"] = selected_address.id

        request.session.pop(
            "checkout_payment_method",
            None
        )

        return redirect("checkout:payment")

    selected_address_id = request.session.get(
        "checkout_address_id"
    )

    selected_address = addresses.filter(
        id=selected_address_id
    ).first()

    if not selected_address:

        selected_address = addresses.filter(
            is_default=True
        ).first()

    if not selected_address:
        selected_address = addresses.first()

    if selected_address:

        request.session["checkout_address_id"] = (
            selected_address.id
        )

    else:

        request.session.pop("checkout_address_id", None)
        request.session.pop("checkout_payment_method", None)

    return render(
        request,
        "checkout/address.html",
        {
            "addresses": addresses,
            "selected_address": selected_address,
            **checkout_data,
        }
    )


# ---------------------------------------------------------
# PAYMENT SELECTION
# ---------------------------------------------------------

@never_cache
@login_required(login_url="accounts:customer_login")
def payment_selection(request):

    checkout_data = redirect_if_cart_invalid(request)

    if not isinstance(checkout_data, dict):
        return checkout_data

    selected_address_id = request.session.get(
        "checkout_address_id"
    )

    selected_address = Address.objects.filter(
        id=selected_address_id,
        user=request.user
    ).first()

    if not selected_address:

        messages.warning(
            request,
            "Please select a delivery address first."
        )

        return redirect("checkout:address")

    wallet_balance = get_wallet_available_balance(
        request.user
    )

    if request.method == "POST":

        payment_method = request.POST.get("payment_method")

        allowed_methods = {
            Order.PaymentMethod.CASH_ON_DELIVERY,
            Order.PaymentMethod.RAZORPAY,
            Order.PaymentMethod.WALLET,
        }

        if payment_method not in allowed_methods:

            messages.error(
                request,
                "Please select a valid payment method."
            )

            return redirect("checkout:payment")

        if (
            payment_method == Order.PaymentMethod.WALLET
            and wallet_balance <= 0
        ):

            messages.error(
                request,
                "Your wallet balance is insufficient. "
                "Please choose Razorpay or Cash on Delivery."
            )

            return redirect("checkout:payment")

        request.session["checkout_payment_method"] = (
            payment_method
        )

        return redirect("checkout:confirm")

    return render(
        request,
        "checkout/payment.html",
        {
            "selected_address": selected_address,
            "selected_payment_method": request.session.get(
                "checkout_payment_method"
            ),
            "wallet_balance": wallet_balance,
            **checkout_data,
        }
    )


# ---------------------------------------------------------
# APPLY COUPON
# ---------------------------------------------------------

@login_required(login_url="accounts:customer_login")
@require_POST
def apply_coupon(request):

    checkout_data = redirect_if_cart_invalid(request)

    if not isinstance(checkout_data, dict):
        return checkout_data

    code = request.POST.get("coupon_code", "").strip()

    if not code:

        messages.error(
            request,
            "Please enter a coupon code."
        )

        return redirect("checkout:payment")

    coupon = Coupon.objects.filter(
        code__iexact=code
    ).first()

    if not coupon or not coupon.is_valid():

        messages.error(
            request,
            "Invalid or expired coupon code."
        )

        return redirect("checkout:payment")

    if checkout_data["product_total"] < coupon.min_order_amount:

        messages.error(
            request,
            f"This coupon requires a minimum product "
            f"total of ₹{coupon.min_order_amount:.2f}."
        )

        return redirect("checkout:payment")

    coupon_discount = coupon.calculate_discount(
        checkout_data["product_total"]
    )

    if coupon_discount <= 0:

        messages.error(
            request,
            "This coupon cannot be applied to your order."
        )

        return redirect("checkout:payment")

    request.session["checkout_coupon_id"] = coupon.id

    messages.success(
        request,
        f"Coupon {coupon.code} applied successfully! "
        f"You saved ₹{coupon_discount:.2f}."
    )

    return redirect("checkout:payment")


# ---------------------------------------------------------
# REMOVE COUPON
# ---------------------------------------------------------

@login_required(login_url="accounts:customer_login")
@require_POST
def remove_coupon(request):

    request.session.pop("checkout_coupon_id", None)

    messages.info(
        request,
        "Coupon removed from your order."
    )

    return redirect("checkout:payment")


# ---------------------------------------------------------
# RAZORPAY HELPERS
# ---------------------------------------------------------

def get_razorpay_client():

    key_id = getattr(settings, "RAZORPAY_KEY_ID", "")
    key_secret = getattr(settings, "RAZORPAY_KEY_SECRET", "")

    if not key_id or not key_secret:

        raise RuntimeError(
            "Razorpay API credentials are not configured."
        )

    return razorpay.Client(
        auth=(key_id, key_secret)
    )


def get_razorpay_due_amount(order):

    return (
        order.grand_total - order.wallet_amount_used
    ).quantize(CENT)


def razorpay_checkout_context(order):

    due_amount = get_razorpay_due_amount(order)

    amount_paise = int(
        (due_amount * Decimal("100")).quantize(Decimal("1"))
    )

    return {
        "razorpay_key_id": settings.RAZORPAY_KEY_ID,
        "razorpay_order_id": order.razorpay_order_id,
        "razorpay_amount": amount_paise,
        "razorpay_currency": "INR",
        "razorpay_verify_url": reverse(
            "checkout:razorpay_verify"
        ),
        "razorpay_success_url": reverse(
            "checkout:order_success",
            kwargs={"order_id": order.order_id}
        ),
        "razorpay_order": order,
        "open_razorpay_checkout": True,
        "razorpay_due_amount": due_amount,
    }


# ---------------------------------------------------------
# CREATE LOCAL PENDING ORDER
# ---------------------------------------------------------

def create_pending_order(
    request,
    checkout_data,
    delivery_address,
    payment_method,
    wallet_amount_used=Decimal("0.00"),
):
    """
    Create a pending order and order items.

    No stock is deducted here.
    No coupon usage is increased here.
    """

    with transaction.atomic():

        products = {
            product.id: product
            for product in (
                Product.objects
                .select_for_update()
                .select_related("category")
                .filter(
                    id__in=[
                        item["product"].id
                        for item in checkout_data["cart_items"]
                    ]
                )
                .order_by("id")
            )
        }

        order_items_data = []

        original_total = Decimal("0.00")
        product_total = Decimal("0.00")
        discount_total = Decimal("0.00")

        for item in checkout_data["cart_items"]:

            product = products.get(item["product"].id)
            quantity = int(item["quantity"])

            if (
                not product
                or not product.is_active
                or not product.category.is_active
                or quantity < 1
                or product.stock < quantity
            ):

                raise ValueError(
                    f"{item['product'].name} is no longer "
                    "available in the requested quantity."
                )

            from offers.services import get_product_pricing
            pricing = get_product_pricing(product)
            original_total += pricing.base_price * quantity
            product_total += pricing.selling_price * quantity
            discount_total += pricing.discount_amount * quantity
            order_items_data.append((product, quantity, pricing))

        shipping_charge = (
            Decimal("0.00")
            if product_total >= FREE_SHIPPING_THRESHOLD
            else SHIPPING_CHARGE
        )

        coupon, coupon_discount, coupon_valid = (
            get_coupon_for_order(
                request,
                product_total
            )
        )

        if not coupon_valid:

            raise ValueError(
                "Your coupon is no longer valid. "
                "Please review checkout."
            )

        grand_total = (
            product_total
            - coupon_discount
            + shipping_charge
        ).quantize(CENT)

        wallet_amount_used = Decimal(
            wallet_amount_used
        ).quantize(CENT)

        if (
            wallet_amount_used < 0
            or wallet_amount_used > grand_total
        ):

            raise ValueError(
                "Invalid wallet payment amount."
            )

        order = Order.objects.create(
            user=request.user,

            full_name=delivery_address.full_name,
            phone_number=delivery_address.phone_number,
            address_line=delivery_address.address_line,
            landmark=delivery_address.landmark,
            city=delivery_address.city,
            state=delivery_address.state,
            pincode=delivery_address.pincode,

            original_total=original_total,
            discount_total=discount_total,
            product_total=product_total,
            shipping_charge=shipping_charge,
            grand_total=grand_total,

            wallet_amount_used=wallet_amount_used,

            coupon=coupon,
            coupon_code=coupon.code if coupon else "",
            coupon_discount=coupon_discount,

            payment_method=payment_method,
            payment_status=Order.PaymentStatus.PENDING,
            status=Order.OrderStatus.PENDING,
        )

        for product, quantity, pricing in order_items_data:

            OrderItem.objects.create(
                order=order,
                product=product,

                product_name=product.name,
                product_sku=product.sku,
                product_description=product.description,

                product_image=(
                    product.main_image.name
                    if product.main_image
                    else ""
                ),

                original_price=pricing.base_price,
                selling_price=pricing.selling_price,
                offer_name=pricing.offer.name if pricing.offer else "",
                offer_type=pricing.offer_type or "",
                offer_id=pricing.offer.pk if pricing.offer else None,
                offer_discount=pricing.discount_amount,
                quantity=quantity,
            )

    return order


# ---------------------------------------------------------
# FINALIZE A PAID ORDER
# ---------------------------------------------------------


def finalize_paid_order(order, user, cart_source=False):
    """
    Finalize an order after successful payment.

    - Validate stock.
    - Consume wallet reservation.
    - Deduct inventory.
    - Update coupon usage.
    - Remove purchased cart items.
    - Mark order as paid and confirmed.

    Must be called inside transaction.atomic().
    """

    locked_order = (
        Order.objects
        .select_for_update()
        .get(
            id=order.id,
            user=user
        )
    )

    # Prevent duplicate finalization.
    if locked_order.payment_status == Order.PaymentStatus.PAID:
        return locked_order, False

    order_items = list(
        locked_order.items.all()
    )

    product_ids = sorted({
        item.product_id
        for item in order_items
    })

    locked_products = {
        product.id: product
        for product in (
            Product.objects
            .select_for_update()
            .filter(id__in=product_ids)
            .order_by("id")
        )
    }

    # -----------------------------------------------------
    # VALIDATE ALL PRODUCTS BEFORE CHANGING ANYTHING
    # -----------------------------------------------------

    for order_item in order_items:

        product = locked_products.get(
            order_item.product_id
        )

        if (
            not product
            or product.stock < order_item.quantity
        ):
            return locked_order, True

    # -----------------------------------------------------
    # CONSUME WALLET RESERVATION
    # -----------------------------------------------------

    if locked_order.wallet_amount_used > 0:

        consume_wallet_reservation(
            locked_order
        )

    # -----------------------------------------------------
    # DEDUCT INVENTORY
    # -----------------------------------------------------

    for order_item in order_items:

        product = locked_products[
            order_item.product_id
        ]

        stock_before = product.stock
        stock_after = stock_before - order_item.quantity

        product.stock = stock_after

        product.save(
            update_fields=[
                "stock",
                "updated_at"
            ]
        )

        InventoryTransaction.objects.create(
            product=product,
            order=locked_order,
            order_item=order_item,

            transaction_type=(
                InventoryTransaction
                .TransactionType
                .ORDER_PLACED
            ),

            quantity=order_item.quantity,
            stock_before=stock_before,
            stock_after=stock_after,

            note=(
                f"Stock deducted after successful payment "
                f"for order {locked_order.order_id}"
            ),

            created_by=user,
        )

    # -----------------------------------------------------
    # UPDATE ORDER STATUS
    # -----------------------------------------------------

    locked_order.status = Order.OrderStatus.CONFIRMED
    locked_order.payment_status = Order.PaymentStatus.PAID

    locked_order.save(
        update_fields=[
            "status",
            "payment_status",
            "updated_at"
        ]
    )

    # -----------------------------------------------------
    # UPDATE OFFER USAGE (only after successful payment)
    # -----------------------------------------------------

    from django.db.models import F
    from offers.models import ProductOffer, CategoryOffer
    redeemed_offers = set()
    for order_item in order_items:
        if not order_item.offer_id or not order_item.offer_type:
            continue
        offer_key = (order_item.offer_type, order_item.offer_id)
        if offer_key in redeemed_offers:
            continue
        redeemed_offers.add(offer_key)
        offer_model = ProductOffer if order_item.offer_type == "product" else CategoryOffer
        offer_model.objects.filter(pk=order_item.offer_id).update(
            usage_count=F("usage_count") + 1
        )

    # -----------------------------------------------------
    # UPDATE COUPON USAGE
    # -----------------------------------------------------

    increase_coupon_usage(
        locked_order.coupon
    )

    # -----------------------------------------------------
    # REMOVE PURCHASED CART ITEMS
    # -----------------------------------------------------

    if cart_source:

        CartItem.objects.filter(
            user=user,
            product_id__in=product_ids
        ).delete()

    return locked_order, False

# ---------------------------------------------------------
# CREATE OR GET RAZORPAY ORDER
# ---------------------------------------------------------

def create_or_get_razorpay_order(
    request,
    checkout_data,
    delivery_address
):
    """
    Create a Razorpay order for either:
    1. Full Razorpay payment.
    2. Wallet + Razorpay payment.

    Wallet funds are reserved, not deducted.
    """

    pending_id = request.session.get(
        "razorpay_pending_order_id"
    )

    order = None

    if pending_id:

        order = Order.objects.filter(
            id=pending_id,
            user=request.user,
            payment_method__in=[
                Order.PaymentMethod.RAZORPAY,
                Order.PaymentMethod.WALLET_RAZORPAY,
            ],
            payment_status=Order.PaymentStatus.PENDING,
        ).first()

    if order is None:

        selected_method = request.session.get(
            "checkout_payment_method"
        )

        wallet_amount_used = Decimal("0.00")

        if selected_method == Order.PaymentMethod.WALLET:

            available_balance = get_wallet_available_balance(
                request.user
            )

            if available_balance <= 0:

                raise ValueError(
                    "Your wallet balance is insufficient."
                )

            wallet_amount_used = min(
                available_balance,
                checkout_data["grand_total"]
            ).quantize(CENT)

            if wallet_amount_used >= checkout_data["grand_total"]:

                raise ValueError(
                    "Your wallet balance is sufficient "
                    "for full payment. Please use wallet payment."
                )

            actual_payment_method = (
                Order.PaymentMethod.WALLET_RAZORPAY
            )

        else:

            actual_payment_method = (
                Order.PaymentMethod.RAZORPAY
            )

        order = create_pending_order(
            request=request,
            checkout_data=checkout_data,
            delivery_address=delivery_address,
            payment_method=actual_payment_method,
            wallet_amount_used=wallet_amount_used,
        )

        if wallet_amount_used > 0:

            wallet = get_wallet_for_user(request.user)

            reserve_wallet(
                wallet_id=wallet.id,
                order=order,
                amount=wallet_amount_used
            )

        request.session["razorpay_pending_order_id"] = order.id

        request.session["razorpay_pending_source"] = (
            "buy_now"
            if request.session.get("direct_buy_checkout")
            else "cart"
        )

    # Create the Razorpay order for the remaining amount.

    if not order.razorpay_order_id:

        due_amount = get_razorpay_due_amount(order)

        if due_amount <= 0:

            raise ValueError(
                "Invalid Razorpay payment amount."
            )

        amount_paise = int(
            (due_amount * Decimal("100")).quantize(
                Decimal("1")
            )
        )

        gateway_order_data = {
            "amount": amount_paise,
            "currency": "INR",
            "receipt": str(order.order_id)[:40],

            "notes": {
                "shristi_order_id": str(order.order_id),
                "customer_id": str(request.user.pk),
            },
        }

        gateway_order = get_razorpay_client().order.create(
            gateway_order_data
        )

        order.razorpay_order_id = gateway_order["id"]

        order.save(
            update_fields=["razorpay_order_id"]
        )

    return order


# ---------------------------------------------------------
# RAZORPAY PAYMENT VERIFICATION
# ---------------------------------------------------------


@login_required(login_url="accounts:customer_login")
@require_POST
def razorpay_verify_payment(request):

    try:

        # ---------------------------------------------
        # READ REQUEST
        # ---------------------------------------------

        try:

            payload = json.loads(
                request.body.decode("utf-8")
            )

        except (json.JSONDecodeError, UnicodeDecodeError):

            return JsonResponse(
                {
                    "success": False,
                    "message": "Invalid payment verification request.",
                },
                status=400
            )

        if not isinstance(payload, dict):

            return JsonResponse(
                {
                    "success": False,
                    "message": "Invalid payment verification details.",
                },
                status=400
            )

        payment_id = payload.get("razorpay_payment_id")
        gateway_order_id = payload.get("razorpay_order_id")
        signature = payload.get("razorpay_signature")

        if not all([
            payment_id,
            gateway_order_id,
            signature
        ]):

            return JsonResponse(
                {
                    "success": False,
                    "message": (
                        "Payment verification details are incomplete."
                    ),
                },
                status=400
            )

        # ---------------------------------------------
        # FIND ORDER
        # ---------------------------------------------

        pending_id = request.session.get(
            "razorpay_pending_order_id"
        )

        order = Order.objects.filter(
            id=pending_id,
            user=request.user,
            payment_method__in=[
                Order.PaymentMethod.RAZORPAY,
                Order.PaymentMethod.WALLET_RAZORPAY,
            ],
        ).first()

        if not order:

            return JsonResponse(
                {
                    "success": False,
                    "message": (
                        "Your pending payment order could not be found. "
                        "Please contact support if money was deducted."
                    ),
                },
                status=404
            )

        # ---------------------------------------------
        # IDEMPOTENCY
        # ---------------------------------------------

        if order.payment_status == Order.PaymentStatus.PAID:

            return JsonResponse({
                "success": True,
                "redirect_url": reverse(
                    "checkout:order_success",
                    kwargs={"order_id": order.order_id}
                ),
            })

        if gateway_order_id != order.razorpay_order_id:

            return JsonResponse(
                {
                    "success": False,
                    "message": (
                        "The payment order does not match "
                        "your Shristi order."
                    ),
                },
                status=400
            )

        # ---------------------------------------------
        # VERIFY SIGNATURE
        # ---------------------------------------------

        client = get_razorpay_client()

        client.utility.verify_payment_signature({
            "razorpay_order_id": order.razorpay_order_id,
            "razorpay_payment_id": payment_id,
            "razorpay_signature": signature,
        })

        # ---------------------------------------------
        # FETCH PAYMENT
        # ---------------------------------------------

        payment = client.payment.fetch(payment_id)

        expected_amount = int(
            (
                get_razorpay_due_amount(order)
                * Decimal("100")
            ).quantize(Decimal("1"))
        )

        if (
            payment.get("id") != payment_id
            or payment.get("order_id") != order.razorpay_order_id
            or int(payment.get("amount", 0)) != expected_amount
            or payment.get("currency") != "INR"
        ):

            return JsonResponse(
                {
                    "success": False,
                    "message": (
                        "Payment details do not match your order."
                    ),
                },
                status=400
            )

        payment_status = payment.get("status")

        # ---------------------------------------------
        # CAPTURE AUTHORISED PAYMENT
        # ---------------------------------------------

        if payment_status == "authorized":

            try:

                client.payment.capture(
                    payment_id,
                    {
                        "amount": expected_amount,
                        "currency": "INR",
                    }
                )

            except Exception:

                logger.warning(
                    "Razorpay capture request returned an error "
                    "for payment %s. Checking payment status again.",
                    payment_id,
                    exc_info=True,
                )

            payment = client.payment.fetch(payment_id)
            payment_status = payment.get("status")

        if payment_status != "captured":

            return JsonResponse(
                {
                    "success": False,
                    "message": (
                        "Your payment has not been captured yet. "
                        "Please check your payment status before retrying."
                    ),
                },
                status=409
            )

        # ---------------------------------------------
        # VERIFY CAPTURED PAYMENT AGAIN
        # ---------------------------------------------

        if (
            payment.get("order_id") != order.razorpay_order_id
            or int(payment.get("amount", 0)) != expected_amount
            or payment.get("currency") != "INR"
        ):

            return JsonResponse(
                {
                    "success": False,
                    "message": (
                        "The captured payment does not match "
                        "your order amount."
                    ),
                },
                status=400
            )

        # ---------------------------------------------
        # PROCESS PAID ORDER
        # ---------------------------------------------

        stock_issue = False

        cart_source = (
            request.session.get("razorpay_pending_source") == "cart"
        )

        with transaction.atomic():

            locked_order = (
                Order.objects
                .select_for_update()
                .get(
                    id=order.id,
                    user=request.user
                )
            )

            if locked_order.payment_status != Order.PaymentStatus.PAID:

                # Save Razorpay details first.
                # Do NOT mark the order as PAID here.

                locked_order.razorpay_payment_id = payment_id
                locked_order.razorpay_signature = signature

                locked_order.save(
                    update_fields=[
                        "razorpay_payment_id",
                        "razorpay_signature",
                        "updated_at",
                    ]
                )

                # This function now consumes the wallet reservation
                # before marking the order as PAID.

                locked_order, stock_issue = finalize_paid_order(
                    locked_order,
                    request.user,
                    cart_source=cart_source
                )

                if stock_issue:

                    # Payment was captured, but inventory is unavailable.
                    # Mark payment as received for manual resolution.
                    # Do not consume the wallet reservation.

                    locked_order.payment_status = (
                        Order.PaymentStatus.PAID
                    )

                    locked_order.save(
                        update_fields=[
                            "payment_status",
                            "updated_at"
                        ]
                    )

                    release_order_wallet_reservation(
                        locked_order
                    )

                    logger.critical(
                        "Captured Razorpay payment %s for order %s "
                        "but stock is insufficient. Manual refund "
                        "or resolution is required.",
                        payment_id,
                        locked_order.order_id,
                    )

        # ---------------------------------------------
        # CLEAR SESSION
        # ---------------------------------------------

        pending_source = request.session.get(
            "razorpay_pending_source"
        )

        if pending_source == "buy_now":
            clear_direct_buy_checkout(request)

        clear_checkout_selection(request)

        if stock_issue:

            return JsonResponse({
                "success": True,
                "redirect_url": reverse(
                    "checkout:order_success",
                    kwargs={"order_id": order.order_id}
                ),
                "message": (
                    "Payment received. Your order requires "
                    "additional confirmation from support."
                ),
            })

        return JsonResponse({
            "success": True,
            "redirect_url": reverse(
                "checkout:order_success",
                kwargs={"order_id": order.order_id}
            ),
        })

    except razorpay.errors.SignatureVerificationError:

        return JsonResponse(
            {
                "success": False,
                "message": (
                    "Razorpay payment signature verification failed."
                ),
            },
            status=400
        )

    except Exception:

        logger.exception(
            "Razorpay payment verification failed for Shristi"
        )

        return JsonResponse(
            {
                "success": False,
                "message": (
                    "We could not verify your payment right now. "
                    "Please do not make another payment if money "
                    "was deducted. Contact support for assistance."
                ),
            },
            status=500
        )

# ---------------------------------------------------------
# WALLET-ONLY ORDER PLACEMENT
# ---------------------------------------------------------


def place_wallet_order(
    request,
    checkout_data,
    delivery_address
):
    """
    Place an order using the wallet only.

    Reservation consumption, wallet deduction, transaction creation,
    inventory deduction and order finalization happen atomically.
    """

    try:

        with transaction.atomic():

            available_balance = get_wallet_available_balance(
                request.user
            )

            grand_total = checkout_data["grand_total"].quantize(CENT)

            if available_balance < grand_total:

                raise ValueError(
                    "Your wallet balance is no longer sufficient. "
                    "Please select Wallet + Razorpay or another method."
                )

            wallet = get_wallet_for_user(request.user)

            order = create_pending_order(
                request=request,
                checkout_data=checkout_data,
                delivery_address=delivery_address,
                payment_method=Order.PaymentMethod.WALLET,
                wallet_amount_used=grand_total,
            )

            # Reserve the wallet amount.

            reserve_wallet(
                wallet_id=wallet.id,
                order=order,
                amount=grand_total
            )

            # Finalize the order.
            # This consumes the reservation, deducts the wallet balance,
            # creates the DEBIT transaction and deducts inventory.

            order, stock_issue = finalize_paid_order(
                order,
                request.user,
                cart_source=not bool(
                    request.session.get("direct_buy_checkout")
                )
            )

            if stock_issue:

                raise ValueError(
                    "Product stock changed during checkout. "
                    "Please try again."
                )
    
    except Exception:

        logger.exception(
            "Wallet-only order placement failed for Shristi"
        )

        raise

    return order

# ---------------------------------------------------------
# CASH ON DELIVERY ORDER PLACEMENT
# ---------------------------------------------------------

def place_cod_order(
    request,
    checkout_data,
    delivery_address
):
    """Create and complete a Cash on Delivery order."""

    with transaction.atomic():

        order = create_pending_order(
            request=request,
            checkout_data=checkout_data,
            delivery_address=delivery_address,
            payment_method=Order.PaymentMethod.CASH_ON_DELIVERY,
        )

        locked_order = (
            Order.objects
            .select_for_update()
            .get(id=order.id)
        )

        order_items = list(
            locked_order.items.all()
        )

        product_ids = sorted({
            item.product_id
            for item in order_items
        })

        locked_products = {
            product.id: product
            for product in (
                Product.objects
                .select_for_update()
                .filter(id__in=product_ids)
                .order_by("id")
            )
        }

        for order_item in order_items:

            product = locked_products.get(
                order_item.product_id
            )

            if (
                not product
                or product.stock < order_item.quantity
            ):

                raise ValueError(
                    f"{order_item.product_name} is no longer "
                    "available in the requested quantity."
                )

        for order_item in order_items:

            product = locked_products[
                order_item.product_id
            ]

            stock_before = product.stock
            stock_after = stock_before - order_item.quantity

            product.stock = stock_after

            product.save(
                update_fields=[
                    "stock",
                    "updated_at"
                ]
            )

            InventoryTransaction.objects.create(
                product=product,
                order=locked_order,
                order_item=order_item,

                transaction_type=(
                    InventoryTransaction
                    .TransactionType
                    .ORDER_PLACED
                ),

                quantity=order_item.quantity,
                stock_before=stock_before,
                stock_after=stock_after,

                note=(
                    f"Stock deducted for COD order "
                    f"{locked_order.order_id}"
                ),

                created_by=request.user,
            )

        locked_order.status = Order.OrderStatus.CONFIRMED

        locked_order.save(
            update_fields=[
                "status",
                "updated_at"
            ]
        )

        increase_coupon_usage(
            locked_order.coupon
        )

        if not request.session.get("direct_buy_checkout"):

            CartItem.objects.filter(
                user=request.user,
                product_id__in=product_ids
            ).delete()

    return order


# ---------------------------------------------------------
# CONFIRM ORDER
# ---------------------------------------------------------

@never_cache
@login_required(login_url="accounts:customer_login")
def confirm_order(request):

    checkout_data = redirect_if_cart_invalid(request)

    if not isinstance(checkout_data, dict):
        return checkout_data

    selected_address_id = request.session.get(
        "checkout_address_id"
    )

    payment_method = request.session.get(
        "checkout_payment_method"
    )

    selected_address = Address.objects.filter(
        id=selected_address_id,
        user=request.user
    ).first()

    if not selected_address:

        messages.warning(
            request,
            "Please select a delivery address first."
        )

        return redirect("checkout:address")

    allowed_methods = {
        Order.PaymentMethod.CASH_ON_DELIVERY,
        Order.PaymentMethod.RAZORPAY,
        Order.PaymentMethod.WALLET,
    }

    if payment_method not in allowed_methods:

        messages.warning(
            request,
            "Please select a payment method to continue."
        )

        return redirect("checkout:payment")

    wallet_balance = get_wallet_available_balance(
        request.user
    )

    context = {
        "selected_address": selected_address,
        "payment_method": payment_method,
        "wallet_balance": wallet_balance,

        "payment_method_label": (
            "Online Payment (Razorpay)"
            if payment_method == Order.PaymentMethod.RAZORPAY
            else (
                "Wallet Payment"
                if payment_method == Order.PaymentMethod.WALLET
                else "Cash on Delivery"
            )
        ),

        **checkout_data,
    }

    # -----------------------------------------------------
    # WALLET + RAZORPAY PREVIEW
    # -----------------------------------------------------

    if (
        payment_method == Order.PaymentMethod.WALLET
        and wallet_balance < checkout_data["grand_total"]
    ):

        wallet_amount_used = min(
            wallet_balance,
            checkout_data["grand_total"]
        ).quantize(CENT)

        razorpay_due_amount = (
            checkout_data["grand_total"] - wallet_amount_used
        ).quantize(CENT)

        context.update({
            "payment_method": Order.PaymentMethod.WALLET_RAZORPAY,
            "payment_method_label": "Wallet + Razorpay",
            "wallet_amount_used": wallet_amount_used,
            "razorpay_due_amount": razorpay_due_amount,
        })

    # -----------------------------------------------------
    # GET REQUEST
    # -----------------------------------------------------

    if request.method == "GET":

        pending_id = request.session.get(
            "razorpay_pending_order_id"
        )

        if payment_method in [
            Order.PaymentMethod.RAZORPAY,
            Order.PaymentMethod.WALLET,
        ] and pending_id:

            pending_order = Order.objects.filter(
                id=pending_id,
                user=request.user,
                payment_status=Order.PaymentStatus.PENDING,
                payment_method__in=[
                    Order.PaymentMethod.RAZORPAY,
                    Order.PaymentMethod.WALLET_RAZORPAY,
                ],
            ).first()

            if (
                pending_order
                and pending_order.razorpay_order_id
            ):

                context.update(
                    razorpay_checkout_context(pending_order)
                )

                context["payment_method"] = (
                    pending_order.payment_method
                )

                context["wallet_amount_used"] = (
                    pending_order.wallet_amount_used
                )

                context["grand_total"] = (
                    pending_order.grand_total
                )

        return render(
            request,
            "checkout/confirm_order.html",
            context
        )

    # -----------------------------------------------------
    # POST REQUEST
    # -----------------------------------------------------

    if request.method == "POST":

        # ---------------------------------------------
        # RAZORPAY OR WALLET + RAZORPAY
        # ---------------------------------------------

        if payment_method in [
            Order.PaymentMethod.RAZORPAY,
            Order.PaymentMethod.WALLET,
        ]:

            try:

                # Wallet selected and sufficient balance:
                # complete the order entirely using wallet.

                if (
                    payment_method == Order.PaymentMethod.WALLET
                    and wallet_balance >= checkout_data["grand_total"]
                ):

                    order = place_wallet_order(
                        request,
                        checkout_data,
                        selected_address
                    )

                    clear_direct_buy_checkout(request)
                    clear_checkout_selection(request)

                    messages.success(
                        request,
                        "Your order has been placed successfully "
                        "using your wallet!"
                    )

                    return redirect(
                        "checkout:order_success",
                        order_id=order.order_id
                    )

                # Wallet selected but insufficient balance:
                # wallet + Razorpay split payment.
                #
                # Razorpay selected:
                # full payment through Razorpay.

                order = create_or_get_razorpay_order(
                    request,
                    checkout_data,
                    selected_address,
                )

                context.update(
                    razorpay_checkout_context(order)
                )

                context["razorpay_order"] = order
                context["order"] = order
                context["grand_total"] = order.grand_total

                context["wallet_amount_used"] = (
                    order.wallet_amount_used
                )

                context["payment_method"] = order.payment_method

                context["wallet_balance"] = wallet_balance

                context["payment_method_label"] = (
                    "Wallet + Razorpay"
                    if order.payment_method
                    == Order.PaymentMethod.WALLET_RAZORPAY
                    else "Online Payment (Razorpay)"
                )

                return render(
                    request,
                    "checkout/confirm_order.html",
                    context
                )

            except ValueError as exc:

                messages.error(
                    request,
                    str(exc)
                )

                return redirect("checkout:payment")

            except ValidationError as exc:

                messages.error(
                    request,
                    str(exc)
                )

                return redirect("checkout:payment")

            except Exception:

                logger.exception(
                    "Could not create payment order for Shristi"
                )

                messages.error(
                    request,
                    "We couldn't start your payment. "
                    "Please try again."
                )

                return redirect("checkout:confirm")

        # ---------------------------------------------
        # CASH ON DELIVERY
        # ---------------------------------------------

        if payment_method == Order.PaymentMethod.CASH_ON_DELIVERY:

            try:

                order = place_cod_order(
                    request,
                    checkout_data,
                    selected_address
                )

            except Exception:

                logger.exception(
                    "Unexpected error while placing a Shristi COD order"
                )

                messages.error(
                    request,
                    "We couldn't place your order. Please try again."
                )

                return redirect("checkout:confirm")

            clear_direct_buy_checkout(request)
            clear_checkout_selection(request)

            messages.success(
                request,
                "Your order has been placed successfully!"
            )

            return redirect(
                "checkout:order_success",
                order_id=order.order_id
            )

# ---------------------------------------------------------
# ORDER SUCCESS
# ---------------------------------------------------------

@login_required(login_url="accounts:customer_login")
def order_success(request, order_id):

    order = get_object_or_404(
        Order.objects.prefetch_related("items"),
        order_id=order_id,
        user=request.user
    )

    return render(
        request,
        "checkout/order_success.html",
        {
            "order": order
        }
    )


# ---------------------------------------------------------
# CANCEL CHECKOUT
# ---------------------------------------------------------

@login_required(login_url="accounts:customer_login")
def cancel_checkout(request):

    is_direct_buy = bool(
        request.session.get("direct_buy_checkout")
    )

    return_url = (
        direct_buy_return_url(request)
        if is_direct_buy
        else reverse("cart:cart_detail")
    )

    pending_id = request.session.get(
        "razorpay_pending_order_id"
    )

    if pending_id:

        pending_order = Order.objects.filter(
            id=pending_id,
            user=request.user,
            payment_status=Order.PaymentStatus.PENDING,
        ).first()

        if pending_order:

            try:

                release_order_wallet_reservation(
                    pending_order
                )

            except Exception:

                logger.exception(
                    "Could not release wallet reservation "
                    "during checkout cancellation."
                )

                messages.error(
                    request,
                    "We couldn't safely cancel this checkout. "
                    "Please contact support."
                )

                return redirect("checkout:confirm")

    clear_direct_buy_checkout(request)
    clear_checkout_selection(request)

    messages.info(
        request,
        "Checkout cancelled. Your cart is saved."
    )

    return redirect(return_url)


# ---------------------------------------------------------
# ADD CHECKOUT ADDRESS
# ---------------------------------------------------------

@login_required(login_url="accounts:customer_login")
def add_checkout_address(request):

    if request.method == "POST":

        form = AddressForm(request.POST)

        if form.is_valid():

            with transaction.atomic():

                address = form.save(commit=False)
                address.user = request.user

                has_existing_address = (
                    Address.objects.filter(
                        user=request.user
                    ).exists()
                )

                if address.is_default or not has_existing_address:

                    Address.objects.filter(
                        user=request.user,
                        is_default=True
                    ).update(is_default=False)

                    address.is_default = True

                address.save()

            request.session["checkout_address_id"] = address.id

            request.session.pop(
                "checkout_payment_method",
                None
            )

            messages.success(
                request,
                "Delivery address added successfully!"
            )

            return redirect("checkout:address")

    else:
        form = AddressForm()

    return render(
        request,
        "accounts/address_form.html",
        {
            "form": form,
            "page_title": "Add Delivery Address",
            "button_text": "Save Address",
            "back_url": "checkout:address",
            "back_text": "Back to Checkout",
            "page_section": "CHECKOUT",
        }
    )


# ---------------------------------------------------------
# EDIT CHECKOUT ADDRESS
# ---------------------------------------------------------

@login_required(login_url="accounts:customer_login")
def edit_checkout_address(request, address_id):

    address = get_object_or_404(
        Address,
        id=address_id,
        user=request.user
    )

    if request.method == "POST":

        form = AddressForm(
            request.POST,
            instance=address
        )

        if form.is_valid():

            with transaction.atomic():

                updated_address = form.save(commit=False)

                if updated_address.is_default:

                    Address.objects.filter(
                        user=request.user,
                        is_default=True
                    ).exclude(
                        id=address.id
                    ).update(
                        is_default=False
                    )

                updated_address.save()

            request.session["checkout_address_id"] = address.id

            request.session.pop(
                "checkout_payment_method",
                None
            )

            messages.success(
                request,
                "Delivery address updated successfully!"
            )

            return redirect("checkout:address")

    else:
        form = AddressForm(instance=address)

    return render(
        request,
        "accounts/address_form.html",
        {
            "form": form,
            "page_title": "Edit Delivery Address",
            "button_text": "Update Address",
            "back_url": "checkout:address",
            "back_text": "Back to Checkout",
            "page_section": "CHECKOUT",
        }
    )
