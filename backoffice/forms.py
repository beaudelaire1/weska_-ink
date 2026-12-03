from decimal import Decimal

from django import forms
from django.contrib.auth.forms import AuthenticationForm
from django.core.exceptions import ValidationError

from catalog.models import Collection, Product
from core.form_rendering import StorefrontFormMixin
from orders.models import Customer, DeliveryZone, Order


class StaffAuthenticationForm(StorefrontFormMixin, AuthenticationForm):
    """Limit the management sign-in to staff accounts with a business role."""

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


class CustomerForm(forms.ModelForm):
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


class OrderRefundForm(forms.Form):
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


class OrderStatusForm(forms.Form):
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


class OrderOperationsForm(forms.ModelForm):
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


class ProductForm(forms.ModelForm):
    price = forms.DecimalField(
        label="Prix de vente TTC (€)",
        min_value="0.01",
        max_digits=9,
        decimal_places=2,
        widget=forms.NumberInput(attrs={"step": "0.01", "placeholder": "18.00"}),
    )
    cost = forms.DecimalField(
        label="Coût d'achat (€)",
        required=False,
        min_value="0",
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
            "status": "Un brouillon reste invisible aux clients.",
            "image": "Image carrée ou portrait, idéalement au moins 1200 px.",
        }
        widgets = {
            "short_description": forms.TextInput(attrs={"maxlength": 240}),
            "description": forms.Textarea(attrs={"rows": 5}),
            "application_instructions": forms.Textarea(attrs={"rows": 3}),
            "precautions": forms.Textarea(attrs={"rows": 3}),
            "is_featured": forms.CheckboxInput(),
        }


class CollectionForm(forms.ModelForm):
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


class DeliveryZoneForm(forms.ModelForm):
    fee_euros = forms.DecimalField(
        label="Frais de livraison (€)",
        min_value="0",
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
