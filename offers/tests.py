from datetime import timedelta
from decimal import Decimal
from django.test import TestCase
from django.utils import timezone

from accounts.models import User
from products.models import Category, Product
from .models import ProductOffer, CategoryOffer, ReferralProgram, Referral
from .services import get_product_pricing
from .referrals import create_referral_relationship


class OfferPricingTests(TestCase):
    def setUp(self):
        self.category = Category.objects.create(name="Test Decor", slug="test-decor")
        self.product = Product.objects.create(
            category=self.category, name="Test Product", slug="test-product",
            sku="TEST-001", description="Test", base_price=Decimal("1000.00"), stock=10,
        )
        self.start = timezone.now() - timedelta(hours=1)
        self.end = timezone.now() + timedelta(days=1)

    def test_largest_actual_discount_wins_without_stacking(self):
        ProductOffer.objects.create(
            name="Product 20 percent", product=self.product,
            discount_type="percentage", discount_value=20,
            starts_at=self.start, ends_at=self.end,
        )
        CategoryOffer.objects.create(
            name="Category fixed 250", category=self.category,
            discount_type="fixed", discount_value=250,
            starts_at=self.start, ends_at=self.end,
        )
        pricing = get_product_pricing(self.product)
        self.assertEqual(pricing.discount_amount, Decimal("250.00"))
        self.assertEqual(pricing.selling_price, Decimal("750.00"))
        self.assertEqual(pricing.offer_type, "category")


class ReferralRulesTests(TestCase):
    def setUp(self):
        self.referrer = User.objects.create_user(email="referrer@example.com", password="test-password")
        self.referred = User.objects.create_user(email="referred@example.com", password="test-password")
        ReferralProgram.objects.create(
            name="Test program", referrer_reward=Decimal("100.00"),
            referee_reward=Decimal("50.00"), minimum_order_amount=Decimal("100.00"),
            is_active=True,
        )

    def test_customer_can_only_be_referred_once(self):
        first = create_referral_relationship(self.referrer, self.referred)
        second = create_referral_relationship(self.referrer, self.referred)
        self.assertIsNotNone(first)
        self.assertIsNone(second)
        self.assertEqual(Referral.objects.filter(referred_user=self.referred).count(), 1)
