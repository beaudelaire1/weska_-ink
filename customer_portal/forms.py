import hashlib

from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.forms import PasswordResetForm, SetPasswordForm
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError

from core.form_rendering import StorefrontFormMixin


class CustomerSignupForm(StorefrontFormMixin, forms.Form):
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


class EmailForm(StorefrontFormMixin, forms.Form):
    email = forms.EmailField(label="Adresse e-mail", widget=forms.EmailInput(attrs={"autocomplete": "email"}))


class CustomerLoginForm(StorefrontFormMixin, forms.Form):
    email = forms.EmailField(label="Adresse e-mail", widget=forms.EmailInput(attrs={"autocomplete": "email"}))
    password = forms.CharField(label="Mot de passe", widget=forms.PasswordInput(attrs={"autocomplete": "current-password"}), strip=False)


class CustomerPasswordResetForm(StorefrontFormMixin, PasswordResetForm):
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
