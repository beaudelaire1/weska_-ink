from decimal import Decimal

from django import forms

from core.form_rendering import BackofficeFormMixin

from .models import Invoice, InvoiceSettings


class InvoiceSettingsForm(BackofficeFormMixin, forms.ModelForm):
    class Meta:
        model = InvoiceSettings
        fields = (
            "legal_name", "trade_name", "legal_form", "company_identifier", "registry_city", "share_capital",
            "address_line", "postal_code", "city", "country", "email", "phone", "vat_mode", "vat_number",
            "vat_exemption_mention", "payment_terms", "early_discount_terms", "sells_to_professionals",
            "late_penalty_rate", "recovery_indemnity_euros",
        )
        labels = {
            "legal_name": "Nom légal / raison sociale",
            "trade_name": "Nom commercial",
            "legal_form": "Forme juridique",
            "company_identifier": "Identifiant entreprise (SIREN, SIRET ou équivalent)",
            "registry_city": "Ville du registre (si applicable)",
            "share_capital": "Capital social (si applicable)",
            "address_line": "Adresse du siège",
            "postal_code": "Code postal",
            "city": "Commune",
            "country": "Pays / territoire",
            "email": "E-mail professionnel",
            "phone": "Téléphone professionnel",
            "vat_mode": "Traitement TVA",
            "vat_number": "Numéro de TVA de l'entreprise",
            "vat_exemption_mention": "Mention exacte d'exonération à imprimer",
            "payment_terms": "Conditions de règlement à imprimer",
            "early_discount_terms": "Escompte pour paiement anticipé",
            "sells_to_professionals": "Je facture aussi des clients professionnels",
            "late_penalty_rate": "Taux de pénalités de retard (%)",
            "recovery_indemnity_euros": "Indemnité de recouvrement (€)",
        }
        widgets = {
            "address_line": forms.TextInput(attrs={"autocomplete": "street-address"}),
            "vat_exemption_mention": forms.TextInput(attrs={"placeholder": "Saisir la mention applicable à l'entreprise"}),
            "late_penalty_rate": forms.NumberInput(attrs={"step": "0.001", "min": "0"}),
            "recovery_indemnity_euros": forms.NumberInput(attrs={"step": "0.01", "min": "0"}),
            "sells_to_professionals": forms.CheckboxInput(),
        }

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("vat_mode") == InvoiceSettings.VatMode.TAXABLE and not cleaned.get("vat_number"):
            self.add_error("vat_number", "Renseigne le numéro de TVA si l'entreprise facture avec TVA.")
        if cleaned.get("vat_mode") == InvoiceSettings.VatMode.EXEMPT and not cleaned.get("vat_exemption_mention"):
            self.add_error("vat_exemption_mention", "Saisis la mention qui correspond au régime applicable.")
        if cleaned.get("sells_to_professionals"):
            if cleaned.get("late_penalty_rate") is None:
                self.add_error("late_penalty_rate", "Ce champ est requis pour les ventes aux professionnels.")
            if cleaned.get("recovery_indemnity_euros") is None:
                self.add_error("recovery_indemnity_euros", "Ce champ est requis pour les ventes aux professionnels.")
        return cleaned


class InvoiceDraftForm(BackofficeFormMixin, forms.ModelForm):
    class Meta:
        model = Invoice
        fields = ("buyer_type", "buyer_name", "buyer_address", "buyer_identifier", "shipping_tax_rate")
        labels = {
            "buyer_type": "Client",
            "buyer_name": "Nom / raison sociale du client",
            "buyer_address": "Adresse de facturation",
            "buyer_identifier": "Identifiant légal du client professionnel",
            "shipping_tax_rate": "Taux de TVA sur la livraison (%)",
        }
        widgets = {"buyer_address": forms.TextInput(attrs={"autocomplete": "street-address"}), "shipping_tax_rate": forms.NumberInput(attrs={"step": "0.001", "min": "0", "max": "100"})}

    def clean(self):
        cleaned = super().clean()
        if not (cleaned.get("buyer_name") or "").strip():
            self.add_error("buyer_name", "Renseigne le nom indiqué sur la facture.")
        if not (cleaned.get("buyer_address") or "").strip():
            self.add_error("buyer_address", "Renseigne l'adresse de facturation du client.")
        if cleaned.get("buyer_type") == Invoice.BuyerType.PROFESSIONAL and not (cleaned.get("buyer_identifier") or "").strip():
            self.add_error("buyer_identifier", "Renseigne l'identifiant de l'entreprise cliente.")
        rate = cleaned.get("shipping_tax_rate")
        if rate is not None and (rate < Decimal("0") or rate > Decimal("100")):
            self.add_error("shipping_tax_rate", "Le taux doit être compris entre 0 et 100 %.")
        return cleaned


class CreditNoteForm(BackofficeFormMixin, forms.Form):
    amount_euros = forms.DecimalField(label="Montant de l'avoir TTC (€)", min_value=Decimal("0.01"), max_digits=9, decimal_places=2, widget=forms.NumberInput(attrs={"step": "0.01"}))
    reason = forms.CharField(label="Motif", max_length=255, widget=forms.TextInput(attrs={"placeholder": "Ex. Retour partiel"}))
