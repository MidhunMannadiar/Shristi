
from decimal import Decimal
import logging

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.shortcuts import render, redirect, get_object_or_404

from accounts.models import Address
from accounts.forms import AddressForm
from cart.models import CartItem
from products.models import Product
from orders.models import Order, OrderItem


FREE_SHIPPING_THRESHOLD = Decimal("499.00")
SHIPPING_CHARGE = Decimal("49.00")

logger = logging.getLogger(__name__)


def get_checkout_data(request):
    """
    Prepare checkout data using only available products.
    Out-of-stock products are excluded from checkout.
    """

    cart_rows = CartItem.objects.filter(
        user=request.user
    ).select_related(
        "product",
        "product__category"
    )

    # Remove inactive products and inactive categories.
    for cart_item in cart_rows:
        if (
            not cart_item.product.is_active
            or not cart_item.product.category.is_active
        ):
            cart_item.delete()

    # Include only products that are active and currently in stock.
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

        # Prevent checkout if requested quantity exceeds stock.
        if item.quantity > item.product.stock:
            messages.warning(
                request,
                f"Only {item.product.stock} units of "
                f"{item.product.name} are currently available. "
                "Please update your cart."
            )
            return None

        cart_items.append({
            "product": item.product,
            "quantity": item.quantity,
            "unit_price": item.product.selling_price,
            "total_price": (
                item.product.selling_price * item.quantity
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
            ) * item["quantity"]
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

    return {
        "cart_items": cart_items,
        "original_total": original_total,
        "product_total": product_total,
        "discount_total": discount_total,
        "shipping_charge": shipping_charge,
        "free_shipping_threshold": FREE_SHIPPING_THRESHOLD,
        "grand_total": grand_total,
    }


def redirect_if_cart_invalid(request):
    checkout_data = get_checkout_data(request)

    if checkout_data is None:
        return redirect("cart:cart_detail")

    return checkout_data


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

        # Reset payment selection when address changes.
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

        payment_method = request.POST.get(
            "payment_method"
        )

        # COD is the only supported payment method.
        if payment_method != "cash_on_delivery":
            messages.error(
                request,
                "Please select Cash on Delivery to continue."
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
            "selected_payment_method": (
                request.session.get(
                    "checkout_payment_method"
                )
            ),
            **checkout_data,
        }
    )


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

    if payment_method != Order.PaymentMethod.CASH_ON_DELIVERY:
        messages.warning(
            request,
            "Please select Cash on Delivery to continue."
        )
        return redirect("checkout:payment")

    # GET request: show the confirmation page.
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

    # POST request: place the actual order.
    if request.method == "POST":

        try:

            with transaction.atomic():

                # Get the current cart product IDs.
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

                # Lock product rows to reduce overselling
                # when multiple customers order simultaneously.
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

                # Lock and reload cart items.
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

                    if not product or product.stock <= 0:
                        continue

                    # Check stock again before placing order.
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

                # Recalculate prices using current database values.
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
                        ) * quantity
                    )

                shipping_charge = (
                    Decimal("0.00")
                    if product_total >= FREE_SHIPPING_THRESHOLD
                    else SHIPPING_CHARGE
                )

                grand_total = (
                    product_total + shipping_charge
                )

                # Verify that the address still belongs
                # to the currently logged-in customer.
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

                # Create the order.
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

                order_items = []

                for cart_item, product in purchasable_items:

                    # Save product details as snapshots.
                    order_items.append(
                        OrderItem(
                            order=order,
                            product=product,

                            product_name=product.name,
                            product_sku=product.sku,
                            product_description=(
                                product.description
                            ),

                            product_image=(
                                product.main_image.name
                                if product.main_image
                                else ""
                            ),

                            original_price=(
                                product.original_price
                            ),

                            selling_price=(
                                product.selling_price
                            ),

                            quantity=cart_item.quantity,
                        )
                    )

                    # Reduce stock.
                    product.stock -= cart_item.quantity

                    product.save(
                        update_fields=[
                            "stock",
                            "updated_at"
                        ]
                    )

                # Create all order items.
                OrderItem.objects.bulk_create(
                    order_items
                )

                # Remove only purchased cart items.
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
        request.session.pop(
            "checkout_address_id",
            None
        )

        request.session.pop(
            "checkout_payment_method",
            None
        )

        messages.success(
            request,
            "Your order has been placed successfully!"
        )

        return redirect(
            "checkout:order_success",
            order_id=order.order_id
        )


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


@login_required(login_url="accounts:customer_login")
def cancel_checkout(request):

    # Clear checkout selections without deleting cart products.
    request.session.pop(
        "checkout_address_id",
        None
    )

    request.session.pop(
        "checkout_payment_method",
        None
    )

    messages.info(
        request,
        "Checkout cancelled. Your cart is saved."
    )

    return redirect(
        "cart:cart_detail"
    )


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

            request.session["checkout_address_id"] = (
                address.id
            )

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

            request.session["checkout_address_id"] = (
                address.id
            )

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
