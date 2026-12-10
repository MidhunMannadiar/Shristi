from dataclasses import dataclass
from decimal import Decimal
from django.db.models import Q, F
from django.utils import timezone

from .models import ProductOffer, CategoryOffer


@dataclass(frozen=True)
class ProductPricing:
    base_price: Decimal
    selling_price: Decimal
    discount_amount: Decimal
    discount_percentage: int
    offer: object | None
    offer_type: str | None


def get_product_pricing(product, at=None):
    """Choose the single offer with the greatest actual rupee discount."""
    at = at or timezone.now()
    base = Decimal(product.base_price or 0).quantize(Decimal("0.01"))
    candidates = []
    product_offers = ProductOffer.objects.filter(product_id=product.pk, is_active=True, starts_at__lte=at, ends_at__gte=at).filter(Q(usage_limit__isnull=True) | Q(usage_count__lt=F("usage_limit")))
    category_offers = CategoryOffer.objects.filter(category_id=product.category_id, is_active=True, starts_at__lte=at, ends_at__gte=at).filter(Q(usage_limit__isnull=True) | Q(usage_count__lt=F("usage_limit")))
    for offer, kind in [(o, "product") for o in product_offers] + [(o, "category") for o in category_offers]:
        amount = offer.calculate_discount(base)
        if amount > 0:
            candidates.append((amount, offer, kind))
    if candidates:
        discount, selected, kind = max(candidates, key=lambda row: (row[0], row[1].pk))
    else:
        discount, selected, kind = Decimal("0.00"), None, None
    price = max(base - discount, Decimal("0.00")).quantize(Decimal("0.01"))
    pct = int((discount * 100 / base).quantize(Decimal("1"))) if base else 0
    return ProductPricing(base, price, discount, pct, selected, kind)


def get_pricing_for_products(products):
    return {p.pk: get_product_pricing(p) for p in products}
