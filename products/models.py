from django.db import models
from django.utils.text import slugify
from django.conf import settings

# Create your models here.

class Category(models.Model):

    name = models.CharField(max_length=100, unique=True)

    slug = models.SlugField(max_length=120, unique=True)

    description = models.TextField(blank=True)

    image = models.ImageField(
        upload_to="categories/",
        blank=True,
        null=True
    )

    is_active = models.BooleanField(default=True)

    created_at = models.DateTimeField(auto_now_add=True)

    updated_at = models.DateTimeField(auto_now=True)

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = slugify(self.name)

        super().save(*args, **kwargs)

    def __str__(self):
        return self.name



class Product(models.Model):

    category = models.ForeignKey(
        Category,
        on_delete=models.PROTECT,
        related_name="products"
    )

    name = models.CharField(max_length=200)

    slug = models.SlugField(
        max_length=220,
        unique=True
    )

    sku = models.CharField(
        max_length=50,
        unique=True
    )

    description = models.TextField()

    # The single catalog price. Discounts are managed by the offers app.
    base_price = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=0,
    )

    # Retained as legacy storage during migration/backward compatibility.
    # New product forms and pricing logic do not use these values.
    legacy_original_price = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=0,
        editable=False,
    )

    legacy_selling_price = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=0,
        editable=False,
    )

    stock = models.PositiveIntegerField(default=0)

    main_image = models.ImageField(
        upload_to="products/",
        blank=True,
        null=True
    )

    is_active = models.BooleanField(default=True)

    created_at = models.DateTimeField(auto_now_add=True)

    updated_at = models.DateTimeField(auto_now=True)

    def save(self, *args, **kwargs):

        if not self.slug:
            self.slug = slugify(self.name)

        super().save(*args, **kwargs)

    @property
    def original_price(self):
        """Compatibility alias: the catalog/base price."""
        return self.base_price

    @property
    def pricing(self):
        from offers.services import get_product_pricing
        return get_product_pricing(self)

    @property
    def selling_price(self):
        """Current effective price after the best applicable offer."""
        return self.pricing.selling_price

    @property
    def applied_offer(self):
        return self.pricing.offer

    @property
    def discount_percentage(self):
        if not self.base_price:
            return 0
        discount = self.base_price - self.selling_price
        if discount <= 0:
            return 0
        return round((discount / self.base_price) * 100)

    def __str__(self):
        return self.name


class ProductImage(models.Model):

    product = models.ForeignKey(
        Product,
        on_delete=models.CASCADE,
        related_name="gallery_images"
    )

    image = models.ImageField(
        upload_to="products/gallery/"
    )

    alt_text = models.CharField(
        max_length=200,
        blank=True
    )

    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.product.name} - Gallery Image"


class InventoryTransaction(models.Model):

    class TransactionType(models.TextChoices):
        ORDER_PLACED = "order_placed", "Order Placed"
        CANCELLATION_RESTOCK = "cancellation_restock", "Cancellation Restock"
        RETURN_RESTOCK = "return_restock", "Return Restock"
        MANUAL_ADJUSTMENT = "manual_adjustment", "Manual Adjustment"

    product = models.ForeignKey(
        Product,
        on_delete=models.PROTECT,
        related_name="inventory_transactions"
    )

    order = models.ForeignKey(
        "orders.Order",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="inventory_transactions"
    )

    order_item = models.ForeignKey(
        "orders.OrderItem",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="inventory_transactions"
    )

    order_request = models.ForeignKey(
        "orders.OrderRequest",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="inventory_transactions"
    )

    transaction_type = models.CharField(
        max_length=30,
        choices=TransactionType.choices
    )

    quantity = models.PositiveIntegerField()

    stock_before = models.PositiveIntegerField()

    stock_after = models.PositiveIntegerField()

    note = models.CharField(
        max_length=255,
        blank=True
    )

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="inventory_transactions"
    )

    created_at = models.DateTimeField(
        auto_now_add=True
    )

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return (
            f"{self.product.name} - "
            f"{self.get_transaction_type_display()} "
            f"({self.quantity})"
        )
