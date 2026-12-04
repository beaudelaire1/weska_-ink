from django import forms

from .form_rendering import StorefrontFormMixin
from .turnstile import TurnstileFormMixin


class ContactForm(TurnstileFormMixin, StorefrontFormMixin, forms.Form):
    turnstile_action = "contact"
    full_name = forms.CharField(
        label="Nom",
        max_length=160,
        widget=forms.TextInput(attrs={"autocomplete": "name", "placeholder": "Ton nom"}),
    )
    email = forms.EmailField(
        label="Adresse e-mail",
        max_length=254,
        widget=forms.EmailInput(attrs={"autocomplete": "email", "placeholder": "toi@exemple.fr"}),
    )
    phone = forms.CharField(
        label="Téléphone",
        max_length=40,
        required=False,
        widget=forms.TelInput(attrs={"autocomplete": "tel", "placeholder": "+594 …"}),
    )
    subject = forms.CharField(
        label="Sujet",
        max_length=140,
        widget=forms.TextInput(attrs={"placeholder": "Commande, produit, autre…"}),
    )
    message = forms.CharField(
        label="Ton message",
        max_length=5000,
        widget=forms.Textarea(attrs={"rows": 6, "placeholder": "Comment pouvons-nous t'aider ?"}),
    )
    website = forms.CharField(required=False, widget=forms.HiddenInput())

    def clean_subject(self):
        return " ".join(self.cleaned_data["subject"].split())

