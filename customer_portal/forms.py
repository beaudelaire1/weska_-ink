import hashlib

from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.forms import PasswordChangeForm, PasswordResetForm, SetPasswordForm
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.mail import EmailMultiAlternatives
from django.template.loader import render_to_string

from core.form_rendering import StorefrontFormMixin
from core.mail import account_mail_connection
from core.turnstile import TurnstileFormMixin
from orders.models import Customer, CustomerAddress, DeliveryZone


class CustomerSignupForm(TurnstileFormMixin, StorefrontFormMixin, forms.Form):
    turnstile_action = "signup"

    full_name = forms.CharField(label="Nom complet", max_length=160, widget=forms.TextInput(attrs={"autocomplete": "name"}))
    email = forms.EmailField(label="Adresse e-mail", max_length=254, widget=forms.EmailInput(attrs={"autocomplete": "email"}))
    phone = forms.CharField(label="Téléphone", max_length=40, required=False, widget=forms.TextInput(attrs={"autocomplete": "tel", "inputmode": "tel"}))
    password1 = forms.CharField(label="Mot de passe", widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}), strip=False)
    password2 = forms.CharField(label="Confirmer le mot de passe", widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}), strip=False)

    def clean_email(self):
        email = self.cleaned_data["email"].strip().lower()
        user_model = get_user_model()
        if user_model.objects.filter(email__iexact=email).exists():
            raise ValidationError("Un compte utilise déjà cette adresse. Connecte-toi ou redemande un lien de vérification.")
        return email

    def clean(self):
        cleaned = super().clean()
        password = cleaned.get("password1")
        confirm = cleaned.get("password2")
        if password and confirm and password != confirm:
            self.add_error("password2", "Les deux mots de passe ne correspondent pas.")
        if password and cleaned.get("email"):
            user_model = get_user_model()
            user = user_model(email=cleaned["email"], username=self.username_for(cleaned["email"]))
            try:
                validate_password(password, user)
            except ValidationError as error:
                self.add_error("password1", error)
        return cleaned

    @staticmethod
    def username_for(email):
        digest = hashlib.sha256(email.casefold().encode("utf-8")).hexdigest()[:32]
        return f"client-{digest}"


class EmailForm(TurnstileFormMixin, StorefrontFormMixin, forms.Form):
    """Resend the verification e-mail."""

    turnstile_action = "resend_verification"
    email = forms.EmailField(label="Adresse e-mail", widget=forms.EmailInput(attrs={"autocomplete": "email"}))


class CustomerLoginForm(TurnstileFormMixin, StorefrontFormMixin, forms.Form):
    turnstile_action = "login"
    email = forms.EmailField(label="Adresse e-mail", widget=forms.EmailInput(attrs={"autocomplete": "email"}))
    password = forms.CharField(label="Mot de passe", widget=forms.PasswordInput(attrs={"autocomplete": "current-password"}), strip=False)


class CustomerPasswordResetForm(TurnstileFormMixin, StorefrontFormMixin, PasswordResetForm):
    turnstile_action = "password_reset"

    def get_users(self, email):
        user_model = get_user_model()
        users = user_model.objects.filter(
            email__iexact=email,
            is_active=True,
            is_staff=False,
            is_superuser=False,
            customer_profiles__isnull=False,
        ).distinct()
        return (user for user in users if user.has_usable_password())

    def send_mail(self, subject_template_name, email_template_name, context, from_email, to_email, html_email_template_name=None):
        """Same message as Django's, recorded for the worker instead of sent during the request."""
        subject = "".join(render_to_string(subject_template_name, context).splitlines())
        message = EmailMultiAlternatives(subject, render_to_string(email_template_name, context), from_email, [to_email], connection=account_mail_connection())
        if html_email_template_name:
            message.attach_alternative(render_to_string(html_email_template_name, context), "text/html")
        message.send()


class CustomerSetPasswordForm(StorefrontFormMixin, SetPasswordForm):
    pass


class AccountDeletionForm(StorefrontFormMixin, forms.Form):
    password = forms.CharField(label="Mot de passe actuel", strip=False, widget=forms.PasswordInput(attrs={"autocomplete": "current-password"}))
    confirm = forms.BooleanField(label="Je comprends que la suppression est définitive.")

    def __init__(self, user, *args, **kwargs):
        self.user = user
        super().__init__(*args, **kwargs)

    def clean_password(self):
        password = self.cleaned_data["password"]
        if not self.user.check_password(password):
            raise forms.ValidationError("Mot de passe incorrect.")
        return password


class ProfileForm(StorefrontFormMixin, forms.ModelForm):
    class Meta:
        model = Customer
        fields = ("full_name", "phone")
        labels = {"full_name": "Nom complet", "phone": "Téléphone"}
        widgets = {
            "full_name": forms.TextInput(attrs={"autocomplete": "name"}),
            "phone": forms.TextInput(attrs={"autocomplete": "tel", "inputmode": "tel"}),
        }
        help_texts = {"phone": "Utile pour te prévenir quand ta commande est prête."}


class EmailChangeForm(StorefrontFormMixin, forms.Form):
    email = forms.EmailField(label="Nouvelle adresse e-mail", max_length=254, widget=forms.EmailInput(attrs={"autocomplete": "email"}))
    password = forms.CharField(label="Mot de passe actuel", strip=False, widget=forms.PasswordInput(attrs={"autocomplete": "current-password"}))

    def __init__(self, user, *args, **kwargs):
        self.user = user
        super().__init__(*args, **kwargs)

    def clean_email(self):
        email = self.cleaned_data["email"].strip().lower()
        if email == (self.user.email or "").lower():
            raise ValidationError("C'est déjà ton adresse actuelle.")
        if get_user_model().objects.filter(email__iexact=email).exclude(pk=self.user.pk).exists():
            raise ValidationError("Cette adresse est déjà utilisée par un autre compte.")
        return email

    def clean_password(self):
        password = self.cleaned_data["password"]
        if not self.user.check_password(password):
            raise ValidationError("Mot de passe incorrect.")
        return password


class CustomerPasswordChangeForm(StorefrontFormMixin, PasswordChangeForm):
    pass


class AddressForm(StorefrontFormMixin, forms.ModelForm):
    class Meta:
        model = CustomerAddress
        fields = ("label", "recipient_name", "phone", "address", "postal_code", "city", "delivery_zone", "is_default")
        labels = {"is_default": "Utiliser cette adresse par défaut au paiement"}
        widgets = {
            "label": forms.TextInput(attrs={"placeholder": "Maison, Travail…"}),
            "recipient_name": forms.TextInput(attrs={"autocomplete": "name"}),
            "phone": forms.TextInput(attrs={"autocomplete": "tel", "inputmode": "tel"}),
            "address": forms.TextInput(attrs={"autocomplete": "street-address"}),
            "postal_code": forms.TextInput(attrs={"autocomplete": "postal-code", "inputmode": "numeric"}),
            "city": forms.TextInput(attrs={"autocomplete": "address-level2"}),
        }
        help_texts = {"label": ""}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        zones = DeliveryZone.objects.filter(is_active=True)
        self.fields["delivery_zone"].queryset = zones
        self.fields["delivery_zone"].empty_label = "Choisir la zone de livraison"
        self.fields["delivery_zone"].help_text = "La zone détermine les frais de livraison au paiement."
        if not zones.exists():
            del self.fields["delivery_zone"]


class PreferencesForm(StorefrontFormMixin, forms.ModelForm):
    class Meta:
        model = Customer
        fields = ("preferred_fulfillment", "marketing_opt_in")
        labels = {
            "preferred_fulfillment": "Mode de remise proposé en premier",
            "marketing_opt_in": "Recevoir les nouveaux motifs et les offres par e-mail",
        }
        help_texts = {"marketing_opt_in": "Au plus un e-mail par mois. Tu peux changer d'avis à tout moment ici."}
        widgets = {"preferred_fulfillment": forms.RadioSelect}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["preferred_fulfillment"].choices = [("", "Aucun, je choisis à chaque fois"), ("PICKUP", "Retrait en Guyane"), ("DELIVERY", "Livraison à domicile")]
        self.fields["preferred_fulfillment"].required = False
