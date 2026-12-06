from decimal import Decimal
import json
import logging

import razorpay

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import JsonResponse
from django.shortcuts import render, redirect, get_object_or_404
from django.urls import reverse
from django.views.decorators.http import require_POST

from accounts.models import Address
from accounts.forms import AddressForm
from cart.models import CartItem
from products.models import Product, InventoryTransaction
from orders.models import Order, OrderItem
from coupons.models import Coupon


FREE_SHIPPING_THRESHOLD = Decimal("499.00")
SHIPPING_CHARGE = Decimal("49.00")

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
    """Return unique selected cart product IDs from session."""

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
    """Return the product stored in the Buy Now session."""

    direct_buy = request.session.get("direct_buy_checkout")

    if not direct_buy:
        return None

    try:
        product_id = int(direct_buy.get("product_id"))
    except (TypeError, ValueError, AttributeError):
        return None

    return Product.objects.filter(id=product_id).first()


def direct_buy_return_url(request):
    """Return the product page for direct checkout."""

    product = get_direct_buy_product(request)

    if product:
        return reverse(
            "storefront:product_detail",
            kwargs={"slug": product.slug}
        )

    return reverse("storefront:shop")


# ---------------------------------------------------------
# COUPON HELPERS
# ---------------------------------------------------------

def add_coupon_to_checkout_data(request, checkout_data):
    """Add the applied coupon and discount to checkout totals."""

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

    Returns:
        coupon, coupon_discount, is_valid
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
    """Increase coupon usage once after creating an order."""

    if not coupon:
        return

    coupon.used_count += 1
    coupon.save(update_fields=["used_count"])


# ---------------------------------------------------------
# BUY NOW
# ---------------------------------------------------------

@require_POST
def buy_now(request, product_id):
    """Start direct checkout without modifying the cart."""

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
    """Prepare checkout data for one Buy Now product."""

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

    cart_items = [
        {
            "product": product,
            "quantity": quantity,
            "unit_price": unit_price,
            "total_price": total_price,
            "is_out_of_stock": False,
        }
    ]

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
    """
    Prepare checkout data for selected cart products
    or a direct Buy Now product.
    """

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
        (
            item["total_price"]
            for item in cart_items
        ),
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

        request.session["checkout_address_id"] = (
            selected_address.id
        )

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

    if request.method == "POST":
        payment_method = request.POST.get("payment_method")

        allowed_methods = {
            Order.PaymentMethod.CASH_ON_DELIVERY,
            Order.PaymentMethod.RAZORPAY,
        }

        if payment_method not in allowed_methods:
            messages.error(
                request,
                "Please select a valid payment method."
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
# DIRECT BUY ORDER PLACEMENT — CASH ON DELIVERY
# ---------------------------------------------------------

def place_direct_buy_order(request):
    """Place an order for the product in the Buy Now session."""

    direct_buy = request.session.get("direct_buy_checkout")

    if not direct_buy:
        messages.warning(
            request,
            "Your direct checkout session has expired."
        )

        return redirect("cart:cart_detail")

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
            "Your direct checkout session is invalid."
        )

        return redirect("storefront:shop")

    selected_address_id = request.session.get(
        "checkout_address_id"
    )

    if (
        request.session.get("checkout_payment_method")
        != Order.PaymentMethod.CASH_ON_DELIVERY
    ):
        messages.warning(
            request,
            "Please select Cash on Delivery to continue."
        )

        return redirect("checkout:payment")

    try:
        with transaction.atomic():

            product = (
                Product.objects
                .select_for_update()
                .select_related("category")
                .filter(
                    id=product_id,
                    is_active=True,
                    category__is_active=True
                )
                .first()
            )

            if not product:
                clear_direct_buy_checkout(request)
                clear_checkout_selection(request)

                messages.error(
                    request,
                    "This product is no longer available."
                )

                return redirect("storefront:shop")

            if product.stock <= 0 or quantity > product.stock:
                available_stock = product.stock

                clear_direct_buy_checkout(request)
                clear_checkout_selection(request)

                messages.warning(
                    request,
                    f"Only {available_stock} units of "
                    f"{product.name} are currently available."
                )

                return redirect(
                    "storefront:product_detail",
                    slug=product.slug
                )

            delivery_address = Address.objects.filter(
                id=selected_address_id,
                user=request.user
            ).first()

            if not delivery_address:
                messages.warning(
                    request,
                    "Please select a delivery address again."
                )

                return redirect("checkout:address")

            original_total = product.original_price * quantity
            product_total = product.selling_price * quantity

            discount_total = (
                max(
                    product.original_price - product.selling_price,
                    Decimal("0.00")
                )
                * quantity
            )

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
                return redirect("checkout:payment")

            grand_total = (
                product_total
                - coupon_discount
                + shipping_charge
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

                coupon=coupon,
                coupon_code=coupon.code if coupon else "",
                coupon_discount=coupon_discount,

                payment_method=Order.PaymentMethod.CASH_ON_DELIVERY,
                payment_status=Order.PaymentStatus.PENDING,
                status=Order.OrderStatus.PENDING,
            )

            stock_before = product.stock
            stock_after = stock_before - quantity

            order_item = OrderItem.objects.create(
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

                original_price=product.original_price,
                selling_price=product.selling_price,
                quantity=quantity,
            )

            product.stock = stock_after
            product.save(
                update_fields=["stock", "updated_at"]
            )

            InventoryTransaction.objects.create(
                product=product,
                order=order,
                order_item=order_item,

                transaction_type=(
                    InventoryTransaction
                    .TransactionType
                    .ORDER_PLACED
                ),

                quantity=quantity,
                stock_before=stock_before,
                stock_after=stock_after,

                note=(
                    f"Stock deducted for direct Buy Now "
                    f"order {order.order_id}"
                ),

                created_by=request.user,
            )

            increase_coupon_usage(coupon)

    except Exception:
        logger.exception(
            "Unexpected error while placing a direct Shristi order"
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
# RAZORPAY HELPERS
# ---------------------------------------------------------

def get_razorpay_client():
    """Create a Razorpay client using server-side credentials."""

    key_id = getattr(settings, "RAZORPAY_KEY_ID", "")
    key_secret = getattr(settings, "RAZORPAY_KEY_SECRET", "")

    if not key_id or not key_secret:
        raise RuntimeError(
            "Razorpay API credentials are not configured."
        )

    return razorpay.Client(
        auth=(key_id, key_secret)
    )


def razorpay_checkout_context(order):
    """Return the public data required by Razorpay Checkout.js."""

    amount_paise = int(
        (order.grand_total * Decimal("100")).quantize(Decimal("1"))
    )

    return {
        "razorpay_key_id": settings.RAZORPAY_KEY_ID,
        "razorpay_order_id": order.razorpay_order_id,
        # Pass this to Checkout.js as well as the Order API. The
        # Checkout.js value also covers an existing pending order
        # that this application reuses on a retry.
     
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
    }


def create_or_get_razorpay_order(
    request,
    checkout_data,
    delivery_address
):
    """
    Create a local pending order and its Razorpay gateway order.

    Stock, cart rows and coupon usage are not changed here.
    They are changed only after successful payment verification.
    """

    pending_id = request.session.get(
        "razorpay_pending_order_id"
    )

    order = None

    if pending_id:
        order = Order.objects.filter(
            id=pending_id,
            user=request.user,
            payment_method=Order.PaymentMethod.RAZORPAY,
            payment_status=Order.PaymentStatus.PENDING,
        ).first()

    if order is None:
        is_direct_buy = bool(
            request.session.get("direct_buy_checkout")
        )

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

                product = products.get(
                    item["product"].id
                )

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

                original_total += (
                    product.original_price * quantity
                )

                product_total += (
                    product.selling_price * quantity
                )

                discount_total += (
                    max(
                        product.original_price
                        - product.selling_price,
                        Decimal("0.00")
                    )
                    * quantity
                )

                order_items_data.append(
                    (product, quantity)
                )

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

                coupon=coupon,
                coupon_code=coupon.code if coupon else "",
                coupon_discount=coupon_discount,

                payment_method=Order.PaymentMethod.RAZORPAY,
                payment_status=Order.PaymentStatus.PENDING,
                status=Order.OrderStatus.PENDING,
            )

            for product, quantity in order_items_data:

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

                    original_price=product.original_price,
                    selling_price=product.selling_price,
                    quantity=quantity,
                )

        request.session["razorpay_pending_order_id"] = order.id

        request.session["razorpay_pending_source"] = (
            "buy_now" if is_direct_buy else "cart"
        )

    # Reuse the existing Razorpay order when the customer retries.

    if not order.razorpay_order_id:

        amount_paise = int(
            (order.grand_total * Decimal("100")).quantize(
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

        # Apply the custom payment-method configuration to new Razorpay
        # orders. The same ID is also passed to Checkout.js below so that
        # it applies when an existing pending order is reused.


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
    """
    Verify Razorpay signature and payment details.
    Capture authorised payments when required.
    Process the order only once after successful capture.
    """

    try:
        # -------------------------------------------------
        # 1. SAFELY READ THE REQUEST
        # -------------------------------------------------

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

        # -------------------------------------------------
        # 2. FIND THE PENDING ORDER
        # -------------------------------------------------

        pending_id = request.session.get(
            "razorpay_pending_order_id"
        )

        order = Order.objects.filter(
            id=pending_id,
            user=request.user,
            payment_method=Order.PaymentMethod.RAZORPAY,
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

        # -------------------------------------------------
        # 3. IDEMPOTENCY CHECK
        # -------------------------------------------------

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

        # -------------------------------------------------
        # 4. VERIFY RAZORPAY SIGNATURE
        # -------------------------------------------------

        client = get_razorpay_client()

        client.utility.verify_payment_signature({
            "razorpay_order_id": order.razorpay_order_id,
            "razorpay_payment_id": payment_id,
            "razorpay_signature": signature,
        })

        # -------------------------------------------------
        # 5. FETCH PAYMENT FROM RAZORPAY
        # -------------------------------------------------

        payment = client.payment.fetch(payment_id)

        expected_amount = int(
            (
                order.grand_total * Decimal("100")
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
                        "Payment details do not match your order. "
                        "Please contact support."
                    ),
                },
                status=400
            )

        payment_status = payment.get("status")

        # -------------------------------------------------
        # 6. CAPTURE AUTHORISED PAYMENT IF REQUIRED
        # -------------------------------------------------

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

            # Fetch again because the capture request might have
            # succeeded even if its response was lost.

            payment = client.payment.fetch(payment_id)
            payment_status = payment.get("status")

        # -------------------------------------------------
        # 7. ONLY CONTINUE AFTER CAPTURE
        # -------------------------------------------------

        if payment_status != "captured":
            return JsonResponse(
                {
                    "success": False,
                    "message": (
                        "Your payment has not been captured yet. "
                        "Please wait and retry. If money was deducted, "
                        "check your payment status before trying again."
                    ),
                },
                status=409
            )

        # Verify the captured payment again.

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

        # -------------------------------------------------
        # 8. PROCESS ORDER INSIDE DATABASE TRANSACTION
        # -------------------------------------------------

        stock_issue = False

        with transaction.atomic():

            locked_order = (
                Order.objects
                .select_for_update()
                .get(
                    id=order.id,
                    user=request.user,
                )
            )

            # Another request may have processed this order
            # while this request was verifying the payment.

            if (
                locked_order.payment_status
                != Order.PaymentStatus.PAID
            ):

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

                # Check every product before deducting any stock.

                for order_item in order_items:

                    product = locked_products.get(
                        order_item.product_id
                    )

                    if (
                        not product
                        or product.stock < order_item.quantity
                    ):
                        stock_issue = True
                        break

                # Payment is already captured.
                # Save its details even if stock is unavailable.

                locked_order.razorpay_payment_id = payment_id
                locked_order.razorpay_signature = signature

                locked_order.payment_status = (
                    Order.PaymentStatus.PAID
                )

                if not stock_issue:

                    # Deduct stock only after all products
                    # pass the availability check.

                    for order_item in order_items:

                        product = locked_products[
                            order_item.product_id
                        ]

                        stock_before = product.stock

                        stock_after = (
                            stock_before - order_item.quantity
                        )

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
                                "Stock deducted after captured "
                                f"Razorpay payment for order "
                                f"{locked_order.order_id}"
                            ),

                            created_by=request.user,
                        )

                    locked_order.status = (
                        Order.OrderStatus.CONFIRMED
                    )

                    increase_coupon_usage(
                        locked_order.coupon
                    )

                    # Remove only the products purchased
                    # from the selected cart checkout.

                    if (
                        request.session.get(
                            "razorpay_pending_source"
                        ) == "cart"
                    ):
                        CartItem.objects.filter(
                            user=request.user,
                            product_id__in=product_ids,
                        ).delete()

                else:
                    # Payment was captured, but stock is unavailable.
                    # Do not deduct partial stock or increase coupon usage.
                    # This order requires manual resolution/refund.

                    logger.critical(
                        "Captured Razorpay payment %s for order %s "
                        "but stock is insufficient. Manual resolution "
                        "or refund is required.",
                        payment_id,
                        locked_order.order_id,
                    )

                locked_order.save(
                    update_fields=[
                        "razorpay_payment_id",
                        "razorpay_signature",
                        "payment_status",
                        "status",
                        "updated_at",
                    ]
                )

        # -------------------------------------------------
        # 9. CLEAR CHECKOUT SESSION
        # -------------------------------------------------

        if (
            request.session.get(
                "razorpay_pending_source"
            ) == "buy_now"
        ):
            clear_direct_buy_checkout(request)

        clear_checkout_selection(request)

        if stock_issue:
            logger.critical(
                "Customer must be contacted for captured payment "
                "with unavailable stock. Order: %s",
                order.order_id,
            )

        # -------------------------------------------------
        # 10. RETURN SUCCESS RESPONSE
        # -------------------------------------------------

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
# CONFIRM ORDER
# ---------------------------------------------------------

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
    }

    if payment_method not in allowed_methods:
        messages.warning(
            request,
            "Please select a payment method to continue."
        )

        return redirect("checkout:payment")

    context = {
        "selected_address": selected_address,
        "payment_method": payment_method,
        "payment_method_label": (
            "Online Payment (Razorpay)"
            if payment_method == Order.PaymentMethod.RAZORPAY
            else "Cash on Delivery"
        ),
        **checkout_data,
    }

    # -----------------------------------------------------
    # GET REQUEST
    # -----------------------------------------------------

    if request.method == "GET":

        pending_id = request.session.get(
            "razorpay_pending_order_id"
        )

        if (
            payment_method == Order.PaymentMethod.RAZORPAY
            and pending_id
        ):

            pending_order = Order.objects.filter(
                id=pending_id,
                user=request.user,
                payment_status=Order.PaymentStatus.PENDING,
                payment_method=Order.PaymentMethod.RAZORPAY,
            ).first()

            if (
                pending_order
                and pending_order.razorpay_order_id
            ):
                context.update(
                    razorpay_checkout_context(pending_order)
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
        # RAZORPAY ONLINE PAYMENT
        # ---------------------------------------------

        if payment_method == Order.PaymentMethod.RAZORPAY:

            try:
                order = create_or_get_razorpay_order(
                    request,
                    checkout_data,
                    selected_address,
                )

                context.update(
                    razorpay_checkout_context(order)
                )

                context["razorpay_order"] = order
                context["grand_total"] = order.grand_total
                context["order"] = order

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

            except Exception:
                logger.exception(
                    "Could not create Razorpay order for Shristi"
                )

                messages.error(
                    request,
                    "We couldn't start your online payment. "
                    "Please try again."
                )

                return redirect("checkout:confirm")

        # ---------------------------------------------
        # DIRECT BUY NOW — CASH ON DELIVERY
        # ---------------------------------------------

        if request.session.get("direct_buy_checkout"):
            return place_direct_buy_order(request)

        # ---------------------------------------------
        # NORMAL CART CHECKOUT — CASH ON DELIVERY
        # ---------------------------------------------

        selected_product_ids = get_selected_cart_product_ids(
            request
        )

        if not selected_product_ids:
            messages.warning(
                request,
                "Please select at least one product from your cart."
            )

            return redirect("cart:cart_detail")

        try:
            with transaction.atomic():

                locked_products = {
                    product.id: product
                    for product in (
                        Product.objects
                        .select_for_update()
                        .select_related("category")
                        .filter(
                            id__in=selected_product_ids
                        )
                        .order_by("id")
                    )
                }

                if len(locked_products) != len(selected_product_ids):
                    messages.warning(
                        request,
                        "Some selected products are no longer "
                        "available. Please review your cart."
                    )

                    return redirect("cart:cart_detail")

                cart_items = list(
                    CartItem.objects
                    .select_for_update()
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

                if len(cart_items) != len(selected_product_ids):
                    messages.warning(
                        request,
                        "Some selected products are no longer "
                        "in your cart. Please select them again."
                    )

                    return redirect("cart:cart_detail")

                purchasable_items = []

                for cart_item in cart_items:

                    product = locked_products.get(
                        cart_item.product_id
                    )

                    if (
                        not product
                        or not product.is_active
                        or not product.category.is_active
                        or product.stock < cart_item.quantity
                    ):
                        messages.warning(
                            request,
                            f"{cart_item.product.name} is unavailable "
                            "in the requested quantity."
                        )

                        return redirect("cart:cart_detail")

                    purchasable_items.append(
                        (cart_item, product)
                    )

                # -------------------------------------
                # CALCULATE TOTALS
                # -------------------------------------

                original_total = Decimal("0.00")
                discount_total = Decimal("0.00")
                product_total = Decimal("0.00")

                for cart_item, product in purchasable_items:

                    quantity = cart_item.quantity

                    original_total += (
                        product.original_price * quantity
                    )

                    product_total += (
                        product.selling_price * quantity
                    )

                    discount_total += (
                        max(
                            product.original_price
                            - product.selling_price,
                            Decimal("0.00")
                        )
                        * quantity
                    )

                shipping_charge = (
                    Decimal("0.00")
                    if product_total >= FREE_SHIPPING_THRESHOLD
                    else SHIPPING_CHARGE
                )

                # -------------------------------------
                # VALIDATE COUPON
                # -------------------------------------

                coupon, coupon_discount, coupon_valid = (
                    get_coupon_for_order(
                        request,
                        product_total
                    )
                )

                if not coupon_valid:
                    return redirect("checkout:payment")

                grand_total = (
                    product_total
                    - coupon_discount
                    + shipping_charge
                )

                # -------------------------------------
                # VALIDATE DELIVERY ADDRESS
                # -------------------------------------

                delivery_address = Address.objects.filter(
                    id=selected_address_id,
                    user=request.user
                ).first()

                if not delivery_address:
                    messages.warning(
                        request,
                        "Please select your delivery address again."
                    )

                    return redirect("checkout:address")

                # -------------------------------------
                # CREATE ORDER
                # -------------------------------------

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

                    coupon=coupon,
                    coupon_code=coupon.code if coupon else "",
                    coupon_discount=coupon_discount,

                    payment_method=(
                        Order.PaymentMethod.CASH_ON_DELIVERY
                    ),

                    payment_status=(
                        Order.PaymentStatus.PENDING
                    ),

                    status=Order.OrderStatus.PENDING,
                )

                # -------------------------------------
                # CREATE ORDER ITEMS AND DEDUCT STOCK
                # -------------------------------------

                for cart_item, product in purchasable_items:

                    quantity = cart_item.quantity

                    stock_before = product.stock
                    stock_after = stock_before - quantity

                    order_item = OrderItem.objects.create(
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

                        original_price=product.original_price,
                        selling_price=product.selling_price,
                        quantity=quantity,
                    )

                    product.stock = stock_after

                    product.save(
                        update_fields=[
                            "stock",
                            "updated_at"
                        ]
                    )

                    InventoryTransaction.objects.create(
                        product=product,
                        order=order,
                        order_item=order_item,

                        transaction_type=(
                            InventoryTransaction
                            .TransactionType
                            .ORDER_PLACED
                        ),

                        quantity=quantity,
                        stock_before=stock_before,
                        stock_after=stock_after,

                        note=(
                            f"Stock deducted for order "
                            f"{order.order_id}"
                        ),

                        created_by=request.user,
                    )

                # -------------------------------------
                # INCREASE COUPON USAGE ONCE
                # -------------------------------------

                increase_coupon_usage(coupon)

                # -------------------------------------
                # REMOVE ONLY PURCHASED CART ITEMS
                # -------------------------------------

                purchased_cart_item_ids = [
                    cart_item.id
                    for cart_item, product in purchasable_items
                ]

                CartItem.objects.filter(
                    user=request.user,
                    id__in=purchased_cart_item_ids
                ).delete()

        except Exception:
            logger.exception(
                "Unexpected error while placing a Shristi COD order"
            )

            messages.error(
                request,
                "We couldn't place your order. Please try again."
            )

            return redirect("checkout:confirm")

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