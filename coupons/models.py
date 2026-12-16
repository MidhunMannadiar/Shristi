
from django.db import models
from django.utils import timezone


class Coupon(models.Model):

    class DiscountType(models.TextChoices):
        PERCENTAGE = "percentage", "Percentage"
        FIXED = "fixed", "Fixed Amount"

    code = models.CharField(
        max_length=50,
        unique=True
    )

    discount_type = models.CharField(
        max_length=20,
        choices=DiscountType.choices,
        default=DiscountType.PERCENTAGE
    )

    discount_value = models.DecimalField(
        max_digits=10,
        decimal_places=2
    )

    min_order_amount = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=0
    )

    max_discount = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True
    )

    valid_from = models.DateTimeField()

    valid_to = models.DateTimeField()

    usage_limit = models.PositiveIntegerField(
        null=True,
        blank=True
    )

    used_count = models.PositiveIntegerField(
        default=0
    )

    is_active = models.BooleanField(
        default=True
    )

    created_at = models.DateTimeField(
        auto_now_add=True
    )

    updated_at = models.DateTimeField(
        auto_now=True
    )

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.code

    @property
    def is_expired(self):
        return timezone.now() > self.valid_to

    @property
    def display_status(self):
        now = timezone.now()

        if now > self.valid_to:
            return "expired"

        if not self.is_active:
            return "inactive"

        if now < self.valid_from:
            return "scheduled"

        return "active"

    @property
    def can_toggle_status(self):
        now = timezone.now()

        return self.valid_from <= now <= self.valid_to

    def is_valid(self):
        now = timezone.now()

        return (
            self.is_active
            and self.valid_from <= now <= self.valid_to
            and (
                self.usage_limit is None
                or self.used_count < self.usage_limit
            )
        )

    def calculate_discount(self, subtotal):
        subtotal = max(subtotal, 0)

        if subtotal < self.min_order_amount:
            return 0

        if self.discount_type == self.DiscountType.PERCENTAGE:
            discount = subtotal * self.discount_value / 100

            if self.max_discount is not None:
                discount = min(
                    discount,
                    self.max_discount
                )

        else:
            discount = self.discount_value

        return min(discount, subtotal)
