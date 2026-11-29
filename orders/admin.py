
from django.contrib import admin
from django.utils.html import format_html
from django.urls import reverse

from .models import Order, OrderItem


class OrderItemInline(admin.TabularInline):
    model = OrderItem
    extra = 0

    readonly_fields = (
        "product_name",
        "product_sku",
        "original_price",
        "selling_price",
        "quantity",
        "subtotal",
        "discount_amount",
    )

    fields = (
        "product_name",
        "product_sku",
        "original_price",
        "selling_price",
        "quantity",
        "subtotal",
        "discount_amount",
    )

    def has_add_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Order)
class OrderAdmin(admin.ModelAdmin):

    list_display = (
        "order_id",
        "order_date",
        "user_details",
        "view_details",
    )

    list_display_links = None

    list_filter = (
        "status",
        "payment_status",
        "order_date",
    )

    search_fields = (
        "order_id",
        "full_name",
        "phone_number",
        "user__email",
    )

    ordering = ("-order_date",)

    inlines = [OrderItemInline]

    readonly_fields = (
        "order_id",
        "user",
        "order_date",
        "full_name",
        "phone_number",
        "address_line",
        "landmark",
        "city",
        "state",
        "pincode",
        "original_total",
        "discount_total",
        "product_total",
        "shipping_charge",
        "grand_total",
        "payment_method",
        "payment_status",
        "created_at",
        "updated_at",
    )

    fieldsets = (
        ("Order Information", {
            "fields": (
                "order_id",
                "user",
                "order_date",
                "status",
            )
        }),
        ("Delivery Address", {
            "fields": (
                "full_name",
                "phone_number",
                "address_line",
                "landmark",
                "city",
                "state",
                "pincode",
            )
        }),
        ("Payment Information", {
            "fields": (
                "payment_method",
                "payment_status",
            )
        }),
        ("Price Summary", {
            "fields": (
                "original_total",
                "discount_total",
                "product_total",
                "shipping_charge",
                "grand_total",
            )
        }),
        ("Timestamps", {
            "fields": (
                "created_at",
                "updated_at",
            )
        }),
    )

    def user_details(self, obj):
        return format_html(
            "{}<br><small>{}</small>",
            obj.full_name,
            obj.user.email,
        )

    user_details.short_description = "User Details"

    def view_details(self, obj):
        url = reverse(
            "admin:orders_order_change",
            args=[obj.pk],
        )

        return format_html(
            '<a class="button" href="{}">View Details</a>',
            url,
        )

    view_details.short_description = "Action"


@admin.register(OrderItem)
class OrderItemAdmin(admin.ModelAdmin):

    list_display = (
        "order",
        "product_name",
        "product_sku",
        "quantity",
        "selling_price",
        "subtotal",
    )

    search_fields = (
        "order__order_id",
        "product_name",
        "product_sku",
    )

    readonly_fields = (
        "order",
        "product",
        "product_name",
        "product_sku",
        "product_description",
        "product_image",
        "original_price",
        "selling_price",
        "quantity",
        "created_at",
    )

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
