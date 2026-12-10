
from django import forms
from django.core.exceptions import ValidationError
from django.forms import modelformset_factory

from .models import Category, Product, ProductImage


class CategoryForm(forms.ModelForm):

    class Meta:
        model = Category

        fields = [
            "name",
            "description",
            "image",
            "is_active",
        ]

        widgets = {
            "name": forms.TextInput(attrs={
                "class": "form-control",
                "placeholder": "Enter category name",
            }),

            "description": forms.Textarea(attrs={
                "class": "form-control",
                "placeholder": "Enter category description",
                "rows": 4,
            }),

            "image": forms.ClearableFileInput(attrs={
                "class": "form-control",
                "data-crop-image": "true",
            }),

            "is_active": forms.CheckboxInput(attrs={
                "class": "form-check-input",
            }),
        }


class ProductForm(forms.ModelForm):

    class Meta:
        model = Product

        fields = [
            "name",
            "category",
            "sku",
            "description",
            "base_price",
            "stock",
            "main_image",
            "is_active",
        ]

        widgets = {
            "name": forms.TextInput(attrs={
                "class": "form-control",
                "placeholder": "Enter product name",
            }),

            "category": forms.Select(attrs={
                "class": "form-control",
            }),

            "sku": forms.TextInput(attrs={
                "class": "form-control",
                "placeholder": "Enter unique SKU",
            }),

            "description": forms.Textarea(attrs={
                "class": "form-control",
                "placeholder": "Describe your product",
                "rows": 5,
            }),

            "base_price": forms.NumberInput(attrs={
                "class": "form-control",
                "placeholder": "Enter base price",
                "min": "0.01",
                "step": "0.01",
            }),

            "stock": forms.NumberInput(attrs={
                "class": "form-control",
                "placeholder": "Enter available stock",
                "min": "0",
            }),

            "main_image": forms.ClearableFileInput(attrs={
                "class": "form-control",
                "data-crop-image": "true",
            }),

            "is_active": forms.CheckboxInput(attrs={
                "class": "form-check-input",
            }),
        }



    def clean_base_price(self):
        value = self.cleaned_data.get("base_price")
        if value is None or value <= 0:
            raise ValidationError("Base price must be greater than zero.")
        return value

class ProductImageForm(forms.ModelForm):

    class Meta:
        model = ProductImage

        fields = [
            "image",
            "alt_text",
        ]

        widgets = {
            "image": forms.ClearableFileInput(attrs={
                "class": "form-control",
                "data-crop-image": "true",
            }),

            "alt_text": forms.TextInput(attrs={
                "class": "form-control",
                "placeholder": "Describe the image",
            }),
        }


ProductImageFormSet = modelformset_factory(
    ProductImage,
    form=ProductImageForm,
    extra=4,
    can_delete=True
)
