
from decimal import Decimal
import logging

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.shortcuts import render, redirect, get_object_or_404
from django.urls import reverse
from django.views.decorators.http import require_POST

from accounts.models import Address
from accounts.forms import AddressForm
from cart.models import CartItem
from products.models import Product, InventoryTransaction
from orders.models import Order, OrderItem


FREE_SHIPPING_THRESHOLD = Decimal("499.00")
SHIPPING_CHARGE = Decimal("49.00")

logger = logging.getLogger(__name__)


# ---------------------------------------------------------
# CHECKOUT SESSION HELPERS
# ---------------------------------------------------------

def clear_checkout_selection(request):
    """Clear selected address and payment method."""

    request.session.pop(
        "checkout_address_id",
        None
    )

    request.session.pop(
        "checkout_payment_method",
        None
    )


def clear_direct_buy_checkout(request):
    """Clear the separate Buy Now checkout session."""

    request.session.pop(
        "direct_buy_checkout",
        None
    )


def get_direct_buy_product(request):
    """Return the product stored in the Buy Now session."""

    direct_buy = request.session.get(
        "direct_buy_checkout"
    )

    if not direct_buy:
        return None

    try:
        product_id = int(
            direct_buy.get("product_id")
        )

    except (TypeError, ValueError, AttributeError):
        return None

    return Product.objects.filter(
        id=product_id
    ).first()


def direct_buy_return_url(request):
    """Return the product page for direct checkout."""

    product = get_direct_buy_product(request)

    if product:
        return reverse(
            "storefront:product_detail",
            kwargs={
                "slug": product.slug
            }
        )

    return reverse(
        "storefront:shop"
    )


# ---------------------------------------------------------
# BUY NOW
# ---------------------------------------------------------

@require_POST
def buy_now(request, product_id):
    """
    Start a direct checkout for one product.

    The customer's existing cart is not modified.
    """

    product = get_object_or_404(
        Product,
        id=product_id,
        is_active=True,
        category__is_active=True
    )

    try:
        quantity = int(
            request.POST.get("quantity", 1)
        )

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

    # Start a fresh checkout selection.
    clear_checkout_selection(request)

    # Store Buy Now separately from the cart.
    request.session["direct_buy_checkout"] = {
        "product_id": product.id,
        "quantity": quantity,
    }

    # Guest checkout.
    if not request.user.is_authenticated:

        messages.info(
            request,
            "Please log in to continue with your purchase."
        )

        login_url = reverse(
            "accounts:customer_login"
        )

        next_url = reverse(
            "checkout:address"
        )

        return redirect(
            f"{login_url}?next={next_url}"
        )

    return redirect(
        "checkout:address"
    )


# ---------------------------------------------------------
# DIRECT BUY CHECKOUT DATA
# ---------------------------------------------------------

def get_direct_buy_data(request):
    """
    Prepare checkout data for one directly purchased product.

    Does not read or modify the customer's cart.
    """

    direct_buy = request.session.get(
        "direct_buy_checkout"
    )

    if not direct_buy:
        return None

    try:
        product_id = int(
            direct_buy.get("product_id")
        )

        quantity = int(
            direct_buy.get("quantity")
        )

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

    product = Product.objects.filter(
        id=product_id,
        is_active=True,
        category__is_active=True
    ).select_related(
        "category"
    ).first()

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

    total_price = (
        unit_price * quantity
    )

    discount_per_item = max(
        product.original_price
        - product.selling_price,
        Decimal("0.00")
    )

    discount_total = (
        discount_per_item * quantity
    )

    original_total = (
        product.original_price * quantity
    )

    product_total = total_price

    shipping_charge = (
        Decimal("0.00")
        if product_total >= FREE_SHIPPING_THRESHOLD
        else SHIPPING_CHARGE
    )

    grand_total = (
        product_total + shipping_charge
    )

    cart_items = [
        {
            "product": product,
            "quantity": quantity,
            "unit_price": unit_price,
            "total_price": total_price,
            "is_out_of_stock": False,
        }
    ]

    return {
        "cart_items": cart_items,
        "original_total": original_total,
        "product_total": product_total,
        "discount_total": discount_total,
        "shipping_charge": shipping_charge,
        "free_shipping_threshold": FREE_SHIPPING_THRESHOLD,
        "grand_total": grand_total,

        # Identifies direct checkout in templates.
        "is_direct_buy": True,
        "direct_buy_product": product,
    }


# ---------------------------------------------------------
# NORMAL CART CHECKOUT DATA
# ---------------------------------------------------------

def get_checkout_data(request):
    """
    Prepare checkout data.

    Supports:
    1. Normal cart checkout
    2. Direct Buy Now checkout
    """

    # Direct Buy Now takes priority.
    if request.session.get(
        "direct_buy_checkout"
    ):
        return get_direct_buy_data(request)

    cart_rows = CartItem.objects.filter(
        user=request.user
    ).select_related(
        "product",
        "product__category"
    )

    # Remove inactive products/categories.
    for cart_item in cart_rows:

        if (
            not cart_item.product.is_active
            or not cart_item.product.category.is_active
        ):
            cart_item.delete()

    # Get available cart products.
    available_items = CartItem.objects.filter(
        user=request.user,
        product__is_active=True,
        product__category__is_active=True,
        product__stock__gt=0
    ).select_related(
        "product",
        "product__category"
    )

    if not available_items.exists():

        messages.warning(
            request,
            "No available products in your cart. "
            "Please add available products to continue."
        )

        return None

    cart_items = []

    for item in available_items:

        if item.quantity > item.product.stock:

            messages.warning(
                request,
                f"Only {item.product.stock} units of "
                f"{item.product.name} are currently available. "
                "Please update your cart."
            )

            return None

        cart_items.append(
            {
                "product": item.product,
                "quantity": item.quantity,
                "unit_price": item.product.selling_price,
                "total_price": (
                    item.product.selling_price
                    * item.quantity
                ),
                "is_out_of_stock": False,
            }
        )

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

    original_total = (
        product_total + discount_total
    )

    shipping_charge = (
        Decimal("0.00")
        if product_total >= FREE_SHIPPING_THRESHOLD
        else SHIPPING_CHARGE
    )

    grand_total = (
        product_total + shipping_charge
    )

    return {
        "cart_items": cart_items,
        "original_total": original_total,
        "product_total": product_total,
        "discount_total": discount_total,
        "shipping_charge": shipping_charge,
        "free_shipping_threshold": FREE_SHIPPING_THRESHOLD,
        "grand_total": grand_total,
        "is_direct_buy": False,
    }


# ---------------------------------------------------------
# CHECKOUT VALIDATION
# ---------------------------------------------------------

def redirect_if_cart_invalid(request):
    checkout_data = get_checkout_data(request)

    if checkout_data is None:

        # Direct checkout should return to its product page,
        # not the customer's cart.
        if request.session.get(
            "direct_buy_checkout"
        ):
            return redirect(
                direct_buy_return_url(request)
            )

        return redirect(
            "cart:cart_detail"
        )

    return checkout_data


# ---------------------------------------------------------
# ADDRESS SELECTION
# ---------------------------------------------------------

@login_required(
    login_url="accounts:customer_login"
)
def address_selection(request):

    checkout_data = redirect_if_cart_invalid(
        request
    )

    if not isinstance(
        checkout_data,
        dict
    ):
        return checkout_data

    addresses = Address.objects.filter(
        user=request.user
    ).order_by(
        "-is_default",
        "-created_at"
    )

    if request.method == "POST":

        address_id = request.POST.get(
            "address_id"
        )

        selected_address = addresses.filter(
            id=address_id
        ).first()

        if not selected_address:

            messages.error(
                request,
                "Please select a valid delivery address."
            )

            return redirect(
                "checkout:address"
            )

        request.session[
            "checkout_address_id"
        ] = selected_address.id

        # Reset payment when address changes.
        request.session.pop(
            "checkout_payment_method",
            None
        )

        return redirect(
            "checkout:payment"
        )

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

        request.session[
            "checkout_address_id"
        ] = selected_address.id

    else:

        request.session.pop(
            "checkout_address_id",
            None
        )

        request.session.pop(
            "checkout_payment_method",
            None
        )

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

@login_required(
    login_url="accounts:customer_login"
)
def payment_selection(request):

    checkout_data = redirect_if_cart_invalid(
        request
    )

    if not isinstance(
        checkout_data,
        dict
    ):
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

        return redirect(
            "checkout:address"
        )

    if request.method == "POST":

        payment_method = request.POST.get(
            "payment_method"
        )

        # COD is the only supported payment method.
        if payment_method != "cash_on_delivery":

            messages.error(
                request,
                "Please select Cash on Delivery to continue."
            )

            return redirect(
                "checkout:payment"
            )

        request.session[
            "checkout_payment_method"
        ] = payment_method

        return redirect(
            "checkout:confirm"
        )

    return render(
        request,
        "checkout/payment.html",
        {
            "selected_address": selected_address,
            "selected_payment_method": (
                request.session.get(
                    "checkout_payment_method"
                )
            ),
            **checkout_data,
        }
    )


# ---------------------------------------------------------
# DIRECT BUY ORDER PLACEMENT
# ---------------------------------------------------------

def place_direct_buy_order(request):
    """
    Place an order for the product stored in Buy Now session.

    The customer's cart is never modified.
    """

    direct_buy = request.session.get(
        "direct_buy_checkout"
    )

    if not direct_buy:

        messages.warning(
            request,
            "Your direct checkout session has expired."
        )

        return redirect(
            "cart:cart_detail"
        )

    try:
        product_id = int(
            direct_buy.get("product_id")
        )

        quantity = int(
            direct_buy.get("quantity")
        )

        if quantity < 1:
            raise ValueError

    except (
        ValueError,
        TypeError,
        AttributeError
    ):

        clear_direct_buy_checkout(request)
        clear_checkout_selection(request)

        messages.error(
            request,
            "Your direct checkout session is invalid."
        )

        return redirect(
            "storefront:shop"
        )

    selected_address_id = request.session.get(
        "checkout_address_id"
    )

    # Validate payment method again.
    if (
        request.session.get(
            "checkout_payment_method"
        )
        != Order.PaymentMethod.CASH_ON_DELIVERY
    ):

        messages.warning(
            request,
            "Please select Cash on Delivery to continue."
        )

        return redirect(
            "checkout:payment"
        )

    try:

        with transaction.atomic():

            # Lock product row before checking stock.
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

                return redirect(
                    "storefront:shop"
                )

            # Final stock validation.
            if (
                product.stock <= 0
                or quantity > product.stock
            ):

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

            # Verify address belongs to customer.
            delivery_address = Address.objects.filter(
                id=selected_address_id,
                user=request.user
            ).first()

            if not delivery_address:

                messages.warning(
                    request,
                    "Please select a delivery address again."
                )

                return redirect(
                    "checkout:address"
                )

            # Calculate order totals.
            original_total = (
                product.original_price * quantity
            )

            product_total = (
                product.selling_price * quantity
            )

            discount_total = (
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

            grand_total = (
                product_total + shipping_charge
            )

            # Create order.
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

                payment_method=(
                    Order.PaymentMethod.CASH_ON_DELIVERY
                ),

                payment_status=(
                    Order.PaymentStatus.PENDING
                ),

                status=Order.OrderStatus.PENDING,
            )

            # Capture stock before deduction.
            stock_before = product.stock

            stock_after = (
                stock_before - quantity
            )

            # Create order item snapshot.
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

            # Deduct stock.
            product.stock = stock_after

            product.save(
                update_fields=[
                    "stock",
                    "updated_at"
                ]
            )

            # Record inventory transaction.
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

    except Exception:

        logger.exception(
            "Unexpected error while placing a direct Shristi order"
        )

        messages.error(
            request,
            "We couldn't place your order. Please try again."
        )

        return redirect(
            "checkout:confirm"
        )

    # Clear direct checkout after successful order.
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
# CONFIRM ORDER
# ---------------------------------------------------------

@login_required(
    login_url="accounts:customer_login"
)
def confirm_order(request):

    checkout_data = redirect_if_cart_invalid(
        request
    )

    if not isinstance(
        checkout_data,
        dict
    ):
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

        return redirect(
            "checkout:address"
        )

    if (
        payment_method
        != Order.PaymentMethod.CASH_ON_DELIVERY
    ):

        messages.warning(
            request,
            "Please select Cash on Delivery to continue."
        )

        return redirect(
            "checkout:payment"
        )

    # GET: show confirmation page.
    if request.method == "GET":

        return render(
            request,
            "checkout/confirm_order.html",
            {
                "selected_address": selected_address,
                "payment_method": payment_method,
                "payment_method_label": "Cash on Delivery",
                **checkout_data,
            }
        )

    # POST: place order.
    if request.method == "POST":

        # IMPORTANT:
        # Direct Buy Now must not place cart products.
        if request.session.get(
            "direct_buy_checkout"
        ):

            return place_direct_buy_order(
                request
            )

        # -------------------------------------------------
        # NORMAL CART ORDER
        # -------------------------------------------------

        try:

            with transaction.atomic():

                # Get current cart product IDs.
                cart_product_ids = list(
                    CartItem.objects.filter(
                        user=request.user,
                        product__is_active=True,
                        product__category__is_active=True,
                        product__stock__gt=0
                    ).values_list(
                        "product_id",
                        flat=True
                    )
                )

                # Lock product rows.
                locked_products = {
                    product.id: product
                    for product in (
                        Product.objects
                        .select_for_update()
                        .filter(
                            id__in=cart_product_ids
                        )
                        .order_by("id")
                    )
                }

                # Lock and reload cart rows.
                cart_items = list(
                    CartItem.objects
                    .select_for_update()
                    .filter(
                        user=request.user,
                        product_id__in=locked_products,
                        product__is_active=True,
                        product__category__is_active=True
                    )
                    .select_related(
                        "product",
                        "product__category"
                    )
                    .order_by("product_id")
                )

                purchasable_items = []

                for cart_item in cart_items:

                    product = locked_products.get(
                        cart_item.product_id
                    )

                    if (
                        not product
                        or product.stock <= 0
                    ):
                        continue

                    # Final stock validation.
                    if cart_item.quantity > product.stock:

                        messages.warning(
                            request,
                            f"Only {product.stock} units of "
                            f"{product.name} are available. "
                            "Please update your cart."
                        )

                        return redirect(
                            "cart:cart_detail"
                        )

                    purchasable_items.append(
                        (cart_item, product)
                    )

                if not purchasable_items:

                    messages.warning(
                        request,
                        "No available products in your cart."
                    )

                    return redirect(
                        "cart:cart_detail"
                    )

                # Recalculate totals from database prices.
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

                grand_total = (
                    product_total + shipping_charge
                )

                # Verify address ownership.
                delivery_address = Address.objects.filter(
                    id=selected_address_id,
                    user=request.user
                ).first()

                if not delivery_address:

                    messages.warning(
                        request,
                        "Your delivery address could not be found. "
                        "Please select it again."
                    )

                    return redirect(
                        "checkout:address"
                    )

                # Create order.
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

                    payment_method=(
                        Order.PaymentMethod.CASH_ON_DELIVERY
                    ),

                    payment_status=(
                        Order.PaymentStatus.PENDING
                    ),

                    status=Order.OrderStatus.PENDING,
                )

                # Create order items and deduct stock.
                for cart_item, product in purchasable_items:

                    quantity = cart_item.quantity

                    stock_before = product.stock

                    stock_after = (
                        stock_before - quantity
                    )

                    # Product snapshot.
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

                    # Deduct stock.
                    product.stock = stock_after

                    product.save(
                        update_fields=[
                            "stock",
                            "updated_at"
                        ]
                    )

                    # Inventory transaction.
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

                # Delete only the purchased cart rows.
                CartItem.objects.filter(
                    id__in=[
                        item.id
                        for item, product
                        in purchasable_items
                    ],
                    user=request.user
                ).delete()

        except Exception:

            logger.exception(
                "Unexpected error while placing a Shristi order"
            )

            messages.error(
                request,
                "We couldn't place your order. "
                "Please try again."
            )

            return redirect(
                "checkout:confirm"
            )

        # Clear checkout selections after success.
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

@login_required(
    login_url="accounts:customer_login"
)
def order_success(request, order_id):

    order = get_object_or_404(
        Order.objects.prefetch_related(
            "items"
        ),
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

@login_required(
    login_url="accounts:customer_login"
)
def cancel_checkout(request):

    is_direct_buy = bool(
        request.session.get(
            "direct_buy_checkout"
        )
    )

    # Remember product page before clearing session.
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

    return redirect(
        return_url
    )


# ---------------------------------------------------------
# ADD CHECKOUT ADDRESS
# ---------------------------------------------------------

@login_required(
    login_url="accounts:customer_login"
)
def add_checkout_address(request):

    if request.method == "POST":

        form = AddressForm(
            request.POST
        )

        if form.is_valid():

            with transaction.atomic():

                address = form.save(
                    commit=False
                )

                address.user = request.user

                has_existing_address = (
                    Address.objects.filter(
                        user=request.user
                    ).exists()
                )

                if (
                    address.is_default
                    or not has_existing_address
                ):

                    Address.objects.filter(
                        user=request.user,
                        is_default=True
                    ).update(
                        is_default=False
                    )

                    address.is_default = True

                address.save()

            request.session[
                "checkout_address_id"
            ] = address.id

            request.session.pop(
                "checkout_payment_method",
                None
            )

            messages.success(
                request,
                "Delivery address added successfully!"
            )

            return redirect(
                "checkout:address"
            )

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

@login_required(
    login_url="accounts:customer_login"
)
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

                updated_address = form.save(
                    commit=False
                )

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

            request.session[
                "checkout_address_id"
            ] = address.id

            request.session.pop(
                "checkout_payment_method",
                None
            )

            messages.success(
                request,
                "Delivery address updated successfully!"
            )

            return redirect(
                "checkout:address"
            )

    else:

        form = AddressForm(
            instance=address
        )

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
