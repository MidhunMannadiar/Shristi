from django import forms
from .models import ProductOffer, CategoryOffer, ReferralProgram


class OfferFormBase(forms.ModelForm):
    class Meta:
        fields = ["name", "discount_type", "discount_value", "starts_at", "ends_at", "is_active", "usage_limit"]
        widgets = {
            "starts_at": forms.DateTimeInput(attrs={"type": "datetime-local", "class": "form-control"}, format="%Y-%m-%dT%H:%M"),
            "ends_at": forms.DateTimeInput(attrs={"type": "datetime-local", "class": "form-control"}, format="%Y-%m-%dT%H:%M"),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            if not isinstance(field.widget, forms.CheckboxInput):
                field.widget.attrs.setdefault("class", "form-control")
        for name in ("starts_at", "ends_at"):
            self.fields[name].input_formats = ["%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M:%S"]

    def clean(self):
        data = super().clean()
        start, end = data.get("starts_at"), data.get("ends_at")
        if start and end and end <= start:
            self.add_error("ends_at", "End date must be after the start date.")
        if data.get("discount_type") == "percentage" and data.get("discount_value") and data["discount_value"] > 100:
            self.add_error("discount_value", "Percentage discount cannot exceed 100%.")
        return data


class ProductOfferForm(OfferFormBase):
    class Meta(OfferFormBase.Meta):
        model = ProductOffer
        fields = OfferFormBase.Meta.fields + ["product"]


class CategoryOfferForm(OfferFormBase):
    class Meta(OfferFormBase.Meta):
        model = CategoryOffer
        fields = OfferFormBase.Meta.fields + ["category"]


class ReferralProgramForm(forms.ModelForm):
    class Meta:
        model = ReferralProgram
        fields = ["name", "referrer_reward", "referee_reward", "minimum_order_amount", "is_active", "allow_coupon_stacking"]
        widgets = {"name": forms.TextInput(attrs={"class": "form-control"})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            if not isinstance(field.widget, forms.CheckboxInput):
                field.widget.attrs.setdefault("class", "form-control")
