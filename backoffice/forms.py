import re
from decimal import Decimal

from django import forms
from django.contrib.auth import get_user_model, password_validation
from django.contrib.auth.forms import AuthenticationForm
from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError

from catalog.models import Collection, Product, ProductImage
from core.form_rendering import BackofficeFormMixin
from core.models import FaqEntry, SiteContent
from core.turnstile import TurnstileFormMixin
from orders.models import Customer, DeliveryZone, Order, PromoCode

User = get_user_model()


class StaffAuthenticationForm(TurnstileFormMixin, BackofficeFormMixin, AuthenticationForm):
    """Limit the management sign-in to staff accounts with a business role."""

    turnstile_action = "staff_login"

    def confirm_login_allowed(self, user):
        super().confirm_login_allowed(user)
        permissions = (
            "catalog.view_product", "catalog.view_collection", "inventory.view_stockitem",
            "orders.view_order", "orders.view_customer", "orders.view_deliveryzone",
            "billing.view_invoice",
        )
        if not user.is_staff or not (user.is_superuser or any(user.has_perm(permission) for permission in permissions)):
            raise ValidationError(
                "Ce compte n'a pas accès à l'espace de gestion.",
                code="staff_required",
            )


class CustomerForm(BackofficeFormMixin, forms.ModelForm):
    class Meta:
        model = Customer
        fields = ("full_name", "email", "phone")
        labels = {"full_name": "Nom complet", "email": "Adresse e-mail", "phone": "Téléphone"}
        widgets = {"full_name": forms.TextInput(), "email": forms.EmailInput(), "phone": forms.TextInput()}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk and self.instance.user_id:
            self.fields["email"].disabled = True
            self.fields["email"].help_text = "Adresse de connexion liée au compte client."

    def clean_email(self):
        return (self.cleaned_data.get("email") or "").strip().lower()


class OrderRefundForm(BackofficeFormMixin, forms.Form):
    reason = forms.CharField(
        label="Motif de l'annulation",
        max_length=200,
        widget=forms.TextInput(attrs={"placeholder": "Ex. Demande du client avant retrait"}),
    )
    restock = forms.BooleanField(
        label="Remettre les articles en stock",
        required=False,
        initial=True,
        help_text="Décoche si les articles ne sont plus vendables.",
    )
    confirm = forms.BooleanField(
        label="Je confirme l'annulation et le remboursement intégral",
        help_text="Un paiement par carte est remboursé via Stripe ; une vente caisse se rembourse au comptoir. Un avoir est créé si la facture est émise.",
    )


class OrderStatusForm(BackofficeFormMixin, forms.Form):
    status = forms.ChoiceField(label="Nouveau statut")
    note = forms.CharField(
        label="Note d'historique",
        required=False,
        max_length=240,
        widget=forms.TextInput(attrs={"placeholder": "Ex. Préparée pour le retrait"}),
    )

    def __init__(self, *args, choices=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["status"].choices = choices or Order.Status.choices
        if self.data.get("status") == Order.Status.CANCELLED:
            self.fields["note"].required = True
            self.fields["note"].label = "Motif d'annulation"
            self.fields["note"].help_text = "Ce motif sera communiqué dans les notifications de commande."
            self.fields["note"].widget.attrs["placeholder"] = "Ex. Annulation demandée par le client"


class OrderOperationsForm(BackofficeFormMixin, forms.ModelForm):
    class Meta:
        model = Order
        fields = ("tracking_reference", "notes")
        labels = {"tracking_reference": "Référence de suivi", "notes": "Notes internes"}
        help_texts = {
            "tracking_reference": "Numéro ou lien fourni par le transporteur, le cas échéant.",
            "notes": "Visible uniquement par l'équipe.",
        }
        widgets = {
            "tracking_reference": forms.TextInput(attrs={"placeholder": "Ex. numéro du colis"}),
            "notes": forms.Textarea(attrs={"rows": 4}),
        }


class ProductForm(BackofficeFormMixin, forms.ModelForm):
    price = forms.DecimalField(
        label="Prix de vente TTC (€)",
        min_value=Decimal("0.01"),
        max_digits=9,
        decimal_places=2,
        widget=forms.NumberInput(attrs={"step": "0.01", "placeholder": "18.00"}),
    )
    cost = forms.DecimalField(
        label="Coût d'achat (€)",
        required=False,
        min_value=Decimal("0"),
        max_digits=9,
        decimal_places=2,
        widget=forms.NumberInput(attrs={"step": "0.01", "placeholder": "Facultatif"}),
    )
    initial_stock = forms.IntegerField(
        label="Stock de départ",
        required=False,
        min_value=0,
        initial=0,
        help_text="Le stock initial sera enregistré dans l'historique des mouvements.",
        widget=forms.NumberInput(attrs={"min": "0", "step": "1"}),
    )
    alert_threshold = forms.IntegerField(
        label="Alerte de stock à partir de",
        min_value=0,
        initial=3,
        help_text="Tu seras alerté quand le stock disponible atteindra ce nombre.",
        widget=forms.NumberInput(attrs={"min": "0", "step": "1"}),
    )

    class Meta:
        model = Product
        fields = (
            "name", "sku", "collection", "short_description", "description", "price", "cost",
            "image", "status", "is_featured", "dimensions", "wear_duration",
            "application_instructions", "precautions",
        )
        labels = {
            "name": "Nom du produit",
            "sku": "Référence interne (SKU)",
            "collection": "Collection",
            "short_description": "Résumé pour la boutique",
            "description": "Description complète",
            "image": "Visuel principal",
            "status": "Visibilité dans la boutique",
            "is_featured": "Mettre en avant sur la boutique",
            "dimensions": "Dimensions",
            "wear_duration": "Durée de tenue",
            "application_instructions": "Conseils d'application",
            "precautions": "Précautions",
        }
        help_texts = {
            "sku": "Une référence courte et unique, par exemple WI-BOT-001.",
            "collection": "Facultatif : le produit peut rester sans collection.",
            "status": "Seuls les produits « Publié » sont visibles sur le site.",
            "image": "Image carrée ou portrait, idéalement au moins 1200 px.",
        }
        widgets = {
            "short_description": forms.TextInput(attrs={"maxlength": 240}),
            "description": forms.Textarea(attrs={"rows": 5}),
            "application_instructions": forms.Textarea(attrs={"rows": 3}),
            "precautions": forms.Textarea(attrs={"rows": 3}),
            "is_featured": forms.CheckboxInput(),
        }


class CollectionForm(BackofficeFormMixin, forms.ModelForm):
    class Meta:
        model = Collection
        fields = ("name", "description", "cover", "display_order", "is_active")
        labels = {
            "name": "Nom de la collection",
            "description": "Description",
            "cover": "Visuel de couverture",
            "display_order": "Ordre d'affichage",
            "is_active": "Visible dans la boutique",
        }
        widgets = {"description": forms.Textarea(attrs={"rows": 3})}


class DeliveryZoneForm(BackofficeFormMixin, forms.ModelForm):
    fee_euros = forms.DecimalField(
        label="Frais de livraison (€)",
        min_value=Decimal("0"),
        max_digits=8,
        decimal_places=2,
        widget=forms.NumberInput(attrs={"step": "0.01", "placeholder": "5.00"}),
    )

    class Meta:
        model = DeliveryZone
        fields = ("name", "communes", "is_active", "display_order")
        labels = {
            "name": "Nom de la zone",
            "communes": "Communes desservies",
            "is_active": "Proposée lors du paiement",
            "display_order": "Ordre d'affichage",
        }
        help_texts = {"communes": "Sépare les communes par des virgules."}
        widgets = {"communes": forms.TextInput(attrs={"placeholder": "Cayenne, Matoury, Rémire-Montjoly"})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance and self.instance.pk:
            self.fields["fee_euros"].initial = Decimal(self.instance.fee_cents) / Decimal("100")


class ProductImageForm(BackofficeFormMixin, forms.ModelForm):
    class Meta:
        model = ProductImage
        fields = ("image", "alt_text", "display_order")
        labels = {"image": "Photo", "alt_text": "Description de la photo", "display_order": "Ordre"}
        help_texts = {"alt_text": "Lue par les lecteurs d'écran. Ex. Rose sauvage posée sur l'avant-bras."}


ProductImageFormSet = forms.inlineformset_factory(
    Product, ProductImage, form=ProductImageForm, extra=0, can_delete=True, max_num=12, validate_max=True,
)


class MultipleImageInput(forms.ClearableFileInput):
    allow_multiple_selected = True


class MultipleImageField(forms.ImageField):
    """Several images in one input; each one is validated as an image (pattern from the Django docs)."""

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("widget", MultipleImageInput(attrs={"multiple": True, "accept": "image/jpeg,image/png,image/webp"}))
        super().__init__(*args, **kwargs)

    def clean(self, data, initial=None):
        single_clean = super().clean
        if isinstance(data, (list, tuple)):
            return [single_clean(item, initial) for item in data]
        return [single_clean(data, initial)] if data else []


class GalleryUploadForm(BackofficeFormMixin, forms.Form):
    """Several photos at once; each becomes a ``ProductImage`` after the existing ones."""

    photos = MultipleImageField(
        label="Ajouter des photos",
        required=False,
        help_text="JPEG, PNG ou WebP. Tu peux en choisir plusieurs d'un coup.",
    )


class PromoCodeForm(BackofficeFormMixin, forms.ModelForm):
    """Promo code edited in euros or percent; amounts are stored in cents."""

    amount = forms.DecimalField(
        label="Valeur de la réduction",
        min_value=Decimal("0.01"),
        max_digits=8,
        decimal_places=2,
        help_text="Un pourcentage (ex. 10) ou un montant en euros (ex. 5,00) selon le type choisi.",
        widget=forms.NumberInput(attrs={"step": "0.01"}),
    )
    minimum_euros = forms.DecimalField(
        label="Montant minimum d'articles (€)",
        required=False,
        min_value=Decimal("0"),
        max_digits=8,
        decimal_places=2,
        help_text="Laisse vide pour accepter le code dès le premier article.",
        widget=forms.NumberInput(attrs={"step": "0.01"}),
    )

    class Meta:
        model = PromoCode
        fields = ("code", "kind", "description", "starts_at", "ends_at", "max_uses", "is_active")
        labels = {
            "code": "Code à saisir par le client",
            "kind": "Type de réduction",
            "description": "Note interne",
            "starts_at": "Valable à partir du",
            "ends_at": "Valable jusqu'au",
            "max_uses": "Nombre d'utilisations maximum",
            "is_active": "Code actif",
        }
        help_texts = {
            "description": "Visible uniquement par l'équipe. Ex. Offre fête des mères.",
            "max_uses": "Laisse vide pour ne pas limiter.",
            "starts_at": "Laisse vide pour un code valable tout de suite.",
            "ends_at": "Laisse vide pour un code sans date de fin.",
        }
        widgets = {
            "code": forms.TextInput(attrs={"autocapitalize": "characters", "spellcheck": "false", "placeholder": "BIENVENUE10"}),
            "starts_at": forms.DateTimeInput(attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M"),
            "ends_at": forms.DateTimeInput(attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M"),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        promo = self.instance
        if promo.pk:
            self.fields["amount"].initial = promo.value if promo.kind == PromoCode.Kind.PERCENT else Decimal(promo.value) / 100
            self.fields["minimum_euros"].initial = Decimal(promo.minimum_subtotal_cents) / 100 if promo.minimum_subtotal_cents else None

    def clean_code(self):
        code = self.cleaned_data["code"].strip().upper()
        if not re.fullmatch(r"[A-Z0-9_-]{3,32}", code):
            raise ValidationError("Utilise de 3 à 32 lettres sans accent, chiffres, tirets ou soulignés, sans espace.")
        if PromoCode.objects.filter(code=code).exclude(pk=self.instance.pk).exists():
            raise ValidationError("Ce code existe déjà.")
        return code

    def clean(self):
        cleaned = super().clean()
        kind, amount = cleaned.get("kind"), cleaned.get("amount")
        if kind == PromoCode.Kind.PERCENT and amount is not None and (amount != amount.to_integral_value() or not 1 <= amount <= 100):
            self.add_error("amount", "Indique un pourcentage entier entre 1 et 100.")
        starts, ends = cleaned.get("starts_at"), cleaned.get("ends_at")
        if starts and ends and ends <= starts:
            self.add_error("ends_at", "La fin doit être après le début.")
        return cleaned

    def save(self, commit=True):
        promo = super().save(commit=False)
        amount = self.cleaned_data["amount"]
        promo.value = int(amount) if promo.kind == PromoCode.Kind.PERCENT else int(amount * 100)
        promo.minimum_subtotal_cents = int((self.cleaned_data.get("minimum_euros") or 0) * 100)
        if commit:
            promo.save()
        return promo


class SiteContentForm(BackofficeFormMixin, forms.ModelForm):
    class Meta:
        model = SiteContent
        fields = ("announcement_left", "announcement_right")
        labels = {"announcement_left": "Bandeau, texte de gauche", "announcement_right": "Bandeau, texte de droite"}
        help_texts = {
            "announcement_left": "Affiché tout en haut de chaque page de la boutique.",
            "announcement_right": "Masqué sur téléphone. Laisse vide pour ne rien afficher.",
        }


class FaqEntryForm(BackofficeFormMixin, forms.ModelForm):
    class Meta:
        model = FaqEntry
        fields = ("question", "answer", "display_order", "is_published")
        labels = {"question": "Question", "answer": "Réponse", "display_order": "Ordre d'affichage", "is_published": "Publiée sur la FAQ"}
        widgets = {"answer": forms.Textarea(attrs={"rows": 6})}


def staff_roles():
    """Business roles created by ``manage.py setup_roles``, in their natural order."""
    order = {"Administrateurs": 0, "Gestionnaires": 1, "Opérateurs de vente": 2}
    return sorted(Group.objects.filter(name__in=order), key=lambda group: order[group.name])


class TeamMemberForm(BackofficeFormMixin, forms.ModelForm):
    """Staff account with exactly one business role. The password is only asked on creation or reset."""

    role = forms.ModelChoiceField(
        label="Rôle",
        queryset=Group.objects.none(),
        empty_label=None,
        help_text="Administrateurs : tout. Gestionnaires : boutique, stocks, ventes et factures. Opérateurs de vente : caisse et consultation.",
    )
    password1 = forms.CharField(label="Mot de passe", required=False, strip=False, widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}))
    password2 = forms.CharField(label="Confirmation du mot de passe", required=False, strip=False, widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}))

    class Meta:
        model = User
        fields = ("first_name", "last_name", "username", "email", "is_active")
        labels = {
            "first_name": "Prénom",
            "last_name": "Nom",
            "username": "Identifiant de connexion",
            "email": "Adresse e-mail",
            "is_active": "Accès autorisé",
        }
        help_texts = {
            "username": "Lettres, chiffres et @ . + - _ uniquement.",
            "is_active": "Décoche pour retirer l'accès sans supprimer l'historique de la personne.",
        }

    def __init__(self, *args, editor=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.editor = editor
        self.fields["role"].queryset = Group.objects.filter(pk__in=[group.pk for group in staff_roles()])
        self.fields["email"].required = True
        is_new = not self.instance.pk
        self.fields["password1"].required = is_new
        self.fields["password2"].required = is_new
        if not is_new:
            self.fields["role"].initial = self.instance.groups.filter(pk__in=self.fields["role"].queryset).first()
            self.fields["password1"].label = "Nouveau mot de passe"
            self.fields["password1"].help_text = "Laisse vide pour garder le mot de passe actuel."
        else:
            self.fields["password1"].help_text = "Communique-le en main propre : la personne pourra le changer ensuite."
        if editor is not None and self.instance.pk == editor.pk:
            self.fields["is_active"].disabled = True
            self.fields["role"].disabled = True
            self.fields["role"].help_text = "Tu ne peux pas modifier ton propre rôle ni retirer ton propre accès."

    def clean_email(self):
        email = self.cleaned_data["email"].strip().lower()
        if User.objects.filter(email__iexact=email).exclude(pk=self.instance.pk).exists():
            raise ValidationError("Un autre compte utilise déjà cette adresse.")
        return email

    def clean(self):
        cleaned = super().clean()
        password1, password2 = cleaned.get("password1"), cleaned.get("password2")
        if password1 or password2:
            if password1 != password2:
                self.add_error("password2", "Les deux mots de passe ne correspondent pas.")
            else:
                try:
                    password_validation.validate_password(password1, self.instance)
                except ValidationError as error:
                    self.add_error("password1", error)
        role = cleaned.get("role")
        removing_admin = self.instance.pk and self.instance.groups.filter(name="Administrateurs").exists() and (
            (role and role.name != "Administrateurs") or not cleaned.get("is_active", True)
        )
        if removing_admin:
            remaining = User.objects.filter(is_active=True, groups__name="Administrateurs").exclude(pk=self.instance.pk)
            if not remaining.exists() and not User.objects.filter(is_active=True, is_superuser=True).exclude(pk=self.instance.pk).exists():
                raise ValidationError("Il doit rester au moins un administrateur actif.")
        return cleaned

    def save(self, commit=True):
        user = super().save(commit=False)
        user.is_staff = True
        if self.cleaned_data.get("password1"):
            user.set_password(self.cleaned_data["password1"])
        if commit:
            user.save()
            roles = self.fields["role"].queryset
            user.groups.remove(*roles)
            user.groups.add(self.cleaned_data["role"])
        return user


class ProductImportForm(BackofficeFormMixin, forms.Form):
    """The Excel workbook to import; its rows are checked and shown before anything is saved."""

    workbook = forms.FileField(
        label="Fichier Excel",
        help_text="Un classeur .xlsx avec les colonnes du modèle. 2 000 produits et 5 Mo au plus.",
        widget=forms.FileInput(attrs={
            "accept": ".xlsx,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            "choose_label": "Choisir un fichier",
            "choose_icon": "file-text",
        }),
    )

    def clean_workbook(self):
        workbook = self.cleaned_data["workbook"]
        if not workbook.name.lower().endswith(".xlsx"):
            raise ValidationError("Enregistre le fichier au format Excel (.xlsx) puis réessaie.")
        return workbook
