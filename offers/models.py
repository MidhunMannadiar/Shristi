import secrets
import string
from decimal import Decimal

from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models
from django.utils import timezone


class OfferBase(models.Model):
    class DiscountType(models.TextChoices):
        FIXED = "fixed", "Fixed amount"
        PERCENTAGE = "percentage", "Percentage"

    name = models.CharField(max_length=120)
    discount_type = models.CharField(max_length=20, choices=DiscountType.choices, default=DiscountType.FIXED)
    discount_value = models.DecimalField(max_digits=10, decimal_places=2, validators=[MinValueValidator(Decimal("0.01"))])
    starts_at = models.DateTimeField()
    ends_at = models.DateTimeField()
    is_active = models.BooleanField(default=True)
    usage_limit = models.PositiveIntegerField(null=True, blank=True)
    usage_count = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True

    def is_available(self, at=None):
        at = at or timezone.now()
        return bool(
            self.is_active and self.starts_at <= at <= self.ends_at
            and (self.usage_limit is None or self.usage_count < self.usage_limit)
        )

    def clean(self):
        from django.core.exceptions import ValidationError
        if self.discount_type == self.DiscountType.PERCENTAGE and self.discount_value > 100:
            raise ValidationError({"discount_value": "Percentage discount cannot exceed 100%."})
        if self.starts_at and self.ends_at and self.ends_at <= self.starts_at:
            raise ValidationError({"ends_at": "End date must be after the start date."})

    def calculate_discount(self, base_price):
        base_price = Decimal(base_price or 0)
        if self.discount_type == self.DiscountType.PERCENTAGE:
            amount = base_price * self.discount_value / Decimal("100")
        else:
            amount = self.discount_value
        return min(max(amount, Decimal("0.00")), base_price).quantize(Decimal("0.01"))


class ProductOffer(OfferBase):
    product = models.ForeignKey("products.Product", on_delete=models.CASCADE, related_name="offers")

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["product", "is_active"], name="offers_prod_product_4f8b7a_idx")]

    def __str__(self):
        return f"{self.name} — {self.product.name}"


class CategoryOffer(OfferBase):
    category = models.ForeignKey("products.Category", on_delete=models.CASCADE, related_name="offers")

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["category", "is_active"], name="offers_cate_categor_1fbc7a_idx")]

    def __str__(self):
        return f"{self.name} — {self.category.name}"


class ReferralProgram(models.Model):
    name = models.CharField(max_length=120, default="Shristi Referral Program")
    referrer_reward = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("100.00"), validators=[MinValueValidator(Decimal("0.00"))])
    referee_reward = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("50.00"), validators=[MinValueValidator(Decimal("0.00"))])
    minimum_order_amount = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("0.00"), validators=[MinValueValidator(Decimal("0.00"))])
    is_active = models.BooleanField(default=True)
    allow_coupon_stacking = models.BooleanField(default=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Referral program settings"
        verbose_name_plural = "Referral program settings"

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        # Keep one global referral-program configuration record.
        self.pk = 1
        super().save(*args, **kwargs)

    @classmethod
    def current(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj


class Referral(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending first delivered order"
        QUALIFIED = "qualified", "Qualified"
        REWARDED = "rewarded", "Rewards credited"
        CANCELLED = "cancelled", "Cancelled"

    referrer = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="referrals_made")
    referred_user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="referral_received")
    referral_code = models.CharField(max_length=24, unique=True)
    qualifying_order = models.ForeignKey("orders.Order", on_delete=models.SET_NULL, null=True, blank=True, related_name="qualified_referrals")
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    referrer_reward = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    referee_reward = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    rewarded_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [models.CheckConstraint(condition=~models.Q(referrer=models.F("referred_user")), name="referral_not_self")]

    def __str__(self):
        return f"{self.referral_code}: {self.referrer} → {self.referred_user}"

    @staticmethod
    def generate_code():
        alphabet = string.ascii_uppercase + string.digits
        return "SHR" + "".join(secrets.choice(alphabet) for _ in range(8))


class ReferralCode(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="shristi_referral_code")
    code = models.CharField(max_length=24, unique=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def save(self, *args, **kwargs):
        if not self.code:
            self.code = Referral.generate_code()
            while ReferralCode.objects.filter(code=self.code).exclude(pk=self.pk).exists():
                self.code = Referral.generate_code()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.user} — {self.code}"
