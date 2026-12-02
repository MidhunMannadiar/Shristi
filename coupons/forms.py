
from django import forms
from .models import Coupon


class CouponForm(forms.ModelForm):

    class Meta:
        model = Coupon

        fields = [
            "code",
            "discount_type",
            "discount_value",
            "min_order_amount",
            "max_discount",
            "valid_from",
            "valid_to",
            "usage_limit",
            "is_active",
        ]

        widgets = {
            "code": forms.TextInput(
                attrs={
                    "placeholder": "Example: WELCOME10",
                }
            ),

            "discount_value": forms.NumberInput(
                attrs={
                    "min": "0.01",
                    "step": "0.01",
                }
            ),

            "min_order_amount": forms.NumberInput(
                attrs={
                    "min": "0",
                    "step": "0.01",
                }
            ),

            "max_discount": forms.NumberInput(
                attrs={
                    "min": "0.01",
                    "step": "0.01",
                }
            ),

            "valid_from": forms.DateTimeInput(
                attrs={
                    "type": "datetime-local",
                },
                format="%Y-%m-%dT%H:%M",
            ),

            "valid_to": forms.DateTimeInput(
                attrs={
                    "type": "datetime-local",
                },
                format="%Y-%m-%dT%H:%M",
            ),

            "usage_limit": forms.NumberInput(
                attrs={
                    "min": "1",
                }
            ),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        self.fields["valid_from"].input_formats = [
            "%Y-%m-%dT%H:%M"
        ]

        self.fields["valid_to"].input_formats = [
            "%Y-%m-%dT%H:%M"
        ]

        # Display existing datetime values in the form
        if self.instance and self.instance.pk:
            self.initial["valid_from"] = (
                self.instance.valid_from.strftime(
                    "%Y-%m-%dT%H:%M"
                )
            )

            self.initial["valid_to"] = (
                self.instance.valid_to.strftime(
                    "%Y-%m-%dT%H:%M"
                )
            )

    def clean_code(self):
        code = self.cleaned_data["code"]

        return code.strip().upper()

    def clean_discount_value(self):
        value = self.cleaned_data["discount_value"]
        discount_type = self.cleaned_data.get(
            "discount_type"
        )

        if value <= 0:
            raise forms.ValidationError(
                "Discount value must be greater than zero."
            )

        if (
            discount_type == Coupon.DiscountType.PERCENTAGE
            and value > 100
        ):
            raise forms.ValidationError(
                "Percentage discount cannot exceed 100%."
            )

        return value

    def clean_max_discount(self):
        value = self.cleaned_data.get("max_discount")

        if value is not None and value <= 0:
            raise forms.ValidationError(
                "Maximum discount must be greater than zero."
            )

        return value

    def clean_usage_limit(self):
        value = self.cleaned_data.get("usage_limit")

        if value is not None and value < 1:
            raise forms.ValidationError(
                "Usage limit must be at least 1."
            )

        return value

    def clean(self):
        cleaned_data = super().clean()

        valid_from = cleaned_data.get("valid_from")
        valid_to = cleaned_data.get("valid_to")

        min_order_amount = cleaned_data.get(
            "min_order_amount"
        )

        if (
            valid_from
            and valid_to
            and valid_to <= valid_from
        ):
            self.add_error(
                "valid_to",
                "Expiry date must be after the start date."
            )

        if (
            min_order_amount is not None
            and min_order_amount < 0
        ):
            self.add_error(
                "min_order_amount",
                "Minimum order amount cannot be negative."
            )

        return cleaned_data
