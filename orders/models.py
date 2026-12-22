from django.conf import settings
from django.db import models
from django.utils import timezone
import uuid


class Order(models.Model):

    class OrderStatus(models.TextChoices):
        PENDING = "pending", "Pending"
        CONFIRMED = "confirmed", "Confirmed"
        PROCESSING = "processing", "Processing"
        SHIPPED = "shipped", "Shipped"
        OUT_FOR_DELIVERY = "out_for_delivery", "Out for Delivery"
        DELIVERED = "delivered", "Delivered"
        CANCELLED = "cancelled", "Cancelled"
        RETURNED = "returned", "Returned"

    class PaymentMethod(models.TextChoices):
        CASH_ON_DELIVERY = "cash_on_delivery", "Cash on Delivery"
        RAZORPAY = "razorpay", "Razorpay"
        WALLET = "wallet", "Wallet"
        WALLET_RAZORPAY = "wallet_razorpay", "Wallet + Razorpay"

    class PaymentStatus(models.TextChoices):
        PENDING = "pending", "Pending"
        PAID = "paid", "Paid"
        FAILED = "failed", "Failed"
        REFUND_PENDING = "refund_pending", "Refund Pending"
        REFUNDED = "refunded", "Refunded"

    razorpay_order_id = models.CharField(
        max_length=100,
        blank=True,
        null=True,
        unique=True
    )

    razorpay_payment_id = models.CharField(
        max_length=100,
        blank=True,
        null=True
    )

    razorpay_signature = models.CharField(
        max_length=255,
        blank=True,
        null=True
    )

    order_id = models.CharField(
        max_length=20,
        unique=True,
        editable=False
    )

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="orders"
    )

    order_date = models.DateTimeField(default=timezone.now)

    full_name = models.CharField(max_length=150)
    phone_number = models.CharField(max_length=15)
    address_line = models.TextField()
    landmark = models.CharField(max_length=150, blank=True)
    city = models.CharField(max_length=100)
    state = models.CharField(max_length=100)
    pincode = models.CharField(max_length=10)

    original_total = models.DecimalField(
        max_digits=10,
        decimal_places=2
    )

    discount_total = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=0
    )

    coupon = models.ForeignKey(
        "coupons.Coupon",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="orders"
    )

    coupon_code = models.CharField(
        max_length=50,
        blank=True
    )

    coupon_discount = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=0
    )

    product_total = models.DecimalField(
        max_digits=10,
        decimal_places=2
    )

    shipping_charge = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=0
    )

    grand_total = models.DecimalField(
        max_digits=10,
        decimal_places=2
    )

    wallet_amount_used = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0.00
    )

    payment_method = models.CharField(
        max_length=30,
        choices=PaymentMethod.choices,
        default=PaymentMethod.CASH_ON_DELIVERY
    )

    payment_status = models.CharField(
        max_length=20,
        choices=PaymentStatus.choices,
        default=PaymentStatus.PENDING
    )

    status = models.CharField(
        max_length=20,
        choices=OrderStatus.choices,
        default=OrderStatus.PENDING
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def save(self, *args, **kwargs):

        if not self.order_id:
            self.order_id = (
                f"SHR-{uuid.uuid4().hex[:10].upper()}"
            )

        super().save(*args, **kwargs)

    def __str__(self):
        return self.order_id



class OrderItem(models.Model):

    # Individual product delivery status.
    class ItemStatus(models.TextChoices):
        PENDING = "pending", "Pending"
        CONFIRMED = "confirmed", "Confirmed"
        PROCESSING = "processing", "Processing"
        SHIPPED = "shipped", "Shipped"
        OUT_FOR_DELIVERY = "out_for_delivery", "Out for Delivery"
        DELIVERED = "delivered", "Delivered"
        CANCELLED = "cancelled", "Cancelled"
        RETURNED = "returned", "Returned"

    order = models.ForeignKey(
        Order,
        on_delete=models.CASCADE,
        related_name="items"
    )

    product = models.ForeignKey(
        "products.Product",
        on_delete=models.PROTECT,
        related_name="order_items"
    )

    product_name = models.CharField(max_length=200)
    product_sku = models.CharField(max_length=50)
    product_description = models.TextField(blank=True)
    product_image = models.CharField(max_length=255, blank=True)

    original_price = models.DecimalField(
        max_digits=10,
        decimal_places=2
    )

    selling_price = models.DecimalField(
        max_digits=10,
        decimal_places=2
    )

    offer_name = models.CharField(max_length=120, blank=True)
    offer_type = models.CharField(max_length=20, blank=True)

    offer_id = models.PositiveIntegerField(
        null=True,
        blank=True
    )

    offer_discount = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=0
    )

    quantity = models.PositiveIntegerField()

    # Independent delivery status for this product.
    status = models.CharField(
        max_length=20,
        choices=ItemStatus.choices,
        default=ItemStatus.PENDING
    )

    # Individual shipment information.
    tracking_number = models.CharField(
        max_length=100,
        blank=True
    )

    shipping_carrier = models.CharField(
        max_length=100,
        blank=True
    )

    estimated_delivery_date = models.DateField(
        null=True,
        blank=True
    )

    shipped_at = models.DateTimeField(
        null=True,
        blank=True
    )

    delivered_at = models.DateTimeField(
        null=True,
        blank=True
    )

    # Individual cancellation and return quantities.
    cancelled_quantity = models.PositiveIntegerField(default=0)
    returned_quantity = models.PositiveIntegerField(default=0)

    created_at = models.DateTimeField(auto_now_add=True)

    @property
    def subtotal(self):
        return self.selling_price * self.quantity

    @property
    def original_subtotal(self):
        return self.original_price * self.quantity

    @property
    def discount_amount(self):
        discount_per_item = max(
            self.original_price - self.selling_price,
            0
        )
        return discount_per_item * self.quantity

    @property
    def remaining_quantity(self):
        return max(
            0,
            self.quantity
            - self.cancelled_quantity
            - self.returned_quantity
        )

    @property
    def is_fully_processed(self):
        return self.remaining_quantity == 0

    def __str__(self):
        return f"{self.product_name} - {self.order.order_id}"

    class Meta:
        ordering = ["id"]


class OrderRequest(models.Model):

    class RequestType(models.TextChoices):
        CANCEL = "cancel", "Cancellation"
        RETURN = "return", "Return"

    class RequestStatus(models.TextChoices):
        PENDING = "pending", "Pending Review"
        APPROVED = "approved", "Approved"
        REJECTED = "rejected", "Rejected"

    order = models.ForeignKey(
        Order,
        on_delete=models.CASCADE,
        related_name="customer_requests"
    )

    # Nullable so existing historical requests remain valid.
    order_item = models.ForeignKey(
        OrderItem,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="requests"
    )

    quantity = models.PositiveIntegerField(default=1)

    refund_amount = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=0
    )

    refunded_at = models.DateTimeField(
        null=True,
        blank=True
    )

    request_type = models.CharField(
        max_length=10,
        choices=RequestType.choices
    )

    reason = models.TextField()

    return_image = models.ImageField(
        upload_to="order_returns/%Y/%m/",
        blank=True,
        null=True
    )

    status = models.CharField(
        max_length=10,
        choices=RequestStatus.choices,
        default=RequestStatus.PENDING
    )

    admin_note = models.TextField(blank=True)

    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="reviewed_order_requests"
    )

    created_at = models.DateTimeField(auto_now_add=True)

    reviewed_at = models.DateTimeField(
        null=True,
        blank=True
    )

    def __str__(self):

        return (
            f"{self.get_request_type_display()} "
            f"request for {self.order.order_id}"
        )

    class Meta:
        ordering = ["-created_at"]