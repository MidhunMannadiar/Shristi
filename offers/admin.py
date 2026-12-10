from django.contrib import admin
from .models import ProductOffer, CategoryOffer, ReferralProgram, Referral, ReferralCode


@admin.register(ProductOffer)
class ProductOfferAdmin(admin.ModelAdmin):
    list_display = ("name", "product", "discount_type", "discount_value", "starts_at", "ends_at", "is_active", "usage_count")
    list_filter = ("is_active", "discount_type")
    search_fields = ("name", "product__name")


@admin.register(CategoryOffer)
class CategoryOfferAdmin(admin.ModelAdmin):
    list_display = ("name", "category", "discount_type", "discount_value", "starts_at", "ends_at", "is_active", "usage_count")
    list_filter = ("is_active", "discount_type")
    search_fields = ("name", "category__name")


@admin.register(ReferralProgram)
class ReferralProgramAdmin(admin.ModelAdmin):
    list_display = ("name", "referrer_reward", "referee_reward", "minimum_order_amount", "is_active")


@admin.register(Referral)
class ReferralAdmin(admin.ModelAdmin):
    list_display = ("referrer", "referred_user", "status", "qualifying_order", "rewarded_at")
    list_filter = ("status",)
    search_fields = ("referrer__email", "referred_user__email", "referral_code")


@admin.register(ReferralCode)
class ReferralCodeAdmin(admin.ModelAdmin):
    list_display = ("user", "code", "created_at")
    search_fields = ("user__email", "code")
