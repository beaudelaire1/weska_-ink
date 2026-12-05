import unicodedata

from django import forms

from core.form_rendering import BackofficeFormMixin, StorefrontFormMixin
from core.turnstile import TurnstileFormMixin

from .models import DeliveryZone, Order


def normalize_commune(value):
    """Compare commune names without case or accents ("Rémire" == "remire")."""
    return "".join(char for char in unicodedata.normalize("NFKD", value.casefold()) if not unicodedata.combining(char)).strip()


class CheckoutForm(TurnstileFormMixin, StorefrontFormMixin, forms.Form):
    turnstile_action = "checkout"
    full_name = forms.CharField(label="Nom complet", max_length=160, widget=forms.TextInput(attrs={"autocomplete": "name"}))
    email = forms.EmailField(label="Adresse e-mail", widget=forms.EmailInput(attrs={"autocomplete": "email"}))
    phone = forms.CharField(label="Téléphone", max_length=40, required=False, widget=forms.TextInput(attrs={"autocomplete": "tel", "inputmode": "tel"}))
    fulfillment = forms.ChoiceField(label="Mode de remise", choices=Order.Fulfillment.choices, widget=forms.RadioSelect, initial=Order.Fulfillment.PICKUP)
    delivery_zone = forms.ModelChoiceField(label="Zone de livraison", queryset=DeliveryZone.objects.none(), required=False, empty_label="Choisir une zone")
    shipping_address = forms.CharField(label="Adresse", max_length=200, required=False, widget=forms.TextInput(attrs={"autocomplete": "street-address"}))
    shipping_postal_code = forms.CharField(label="Code postal", max_length=20, required=False, widget=forms.TextInput(attrs={"autocomplete": "postal-code", "inputmode": "numeric"}))
    shipping_city = forms.CharField(label="Commune", max_length=100, required=False, widget=forms.TextInput(attrs={"autocomplete": "address-level2"}))
    promo_code = forms.CharField(label="Code promo", max_length=32, required=False, widget=forms.TextInput(attrs={"autocomplete": "off", "autocapitalize": "characters", "spellcheck": "false"}))

    def __init__(self, *args, subtotal_cents=0, **kwargs):
        super().__init__(*args, **kwargs)
        self.subtotal_cents = subtotal_cents
        self.promo = None
        self.fields["delivery_zone"].queryset = DeliveryZone.objects.filter(is_active=True)
        for name in ("delivery_zone", "shipping_address", "shipping_postal_code", "shipping_city"):
            self.fields[name].conditionally_required = True  # required for delivery: not labelled "facultatif" (forms/field.html)
        if not self.fields["delivery_zone"].queryset.exists():
            self.fields["fulfillment"].choices = [(Order.Fulfillment.PICKUP, "Retrait")]

    def clean_promo_code(self):
        from django.core.exceptions import ValidationError

        from .services import find_promo_code

        code = self.cleaned_data.get("promo_code", "").strip().upper()
        if not code:
            return ""
        promo = find_promo_code(code)
        if promo is None:
            raise ValidationError("Ce code promo n'existe pas. Vérifie l'orthographe.")
        promo.check_usable(self.subtotal_cents)
        self.promo = promo
        return code

    def clean(self):
        data = super().clean()
        if data.get("fulfillment") == Order.Fulfillment.DELIVERY:
            if not data.get("delivery_zone"):
                self.add_error("delivery_zone", "Aucune zone disponible ou aucune zone sélectionnée.")
            for field in ("shipping_address", "shipping_postal_code", "shipping_city"):
                if not data.get(field):
                    self.add_error(field, "Ce champ est requis pour une livraison.")
            zone, city = data.get("delivery_zone"), data.get("shipping_city", "")
            if zone and city:
                covered = {normalize_commune(commune) for commune in zone.communes.split(",") if commune.strip()}
                if normalize_commune(city) not in covered:
                    self.add_error("shipping_city", "Cette commune ne figure pas dans la zone sélectionnée.")
        return data


class POSCustomerForm(BackofficeFormMixin, forms.Form):
    full_name = forms.CharField(label="Nom du client", max_length=160, required=False)
    email = forms.EmailField(label="E-mail", required=False, help_text="Le client reçoit la confirmation d'achat par e-mail.")
    phone = forms.CharField(label="Téléphone", max_length=40, required=False)
    payment_method = forms.ChoiceField(label="Moyen de paiement", choices=[])

    def __init__(self, *args, choices=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["payment_method"].choices = choices or []
