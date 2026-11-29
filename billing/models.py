from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone


class InvoiceSettings(models.Model):
    class VatMode(models.TextChoices):
        UNSET = "UNSET", "À configurer"
        TAXABLE = "TAXABLE", "TVA applicable"
        EXEMPT = "EXEMPT", "Exonération / TVA non applicable"

    legal_name = models.CharField("raison sociale / nom légal", max_length=255, blank=True)
    trade_name = models.CharField("nom commercial", max_length=255, blank=True)
    legal_form = models.CharField("forme juridique", max_length=100, blank=True)
    company_identifier = models.CharField("identifiant de l'entreprise", max_length=80, blank=True)
    registry_city = models.CharField("ville du registre", max_length=120, blank=True)
    share_capital = models.CharField("capital social", max_length=80, blank=True)
    address_line = models.CharField("adresse", max_length=255, blank=True)
    postal_code = models.CharField("code postal", max_length=20, blank=True)
    city = models.CharField("commune", max_length=120, blank=True)
    country = models.CharField("pays / territoire", max_length=120, blank=True, default="Guyane française")
    email = models.EmailField("e-mail professionnel", blank=True)
    phone = models.CharField("téléphone professionnel", max_length=40, blank=True)
    vat_mode = models.CharField("régime de TVA", max_length=12, choices=VatMode.choices, default=VatMode.UNSET)
    vat_number = models.CharField("numéro de TVA", max_length=32, blank=True)
    vat_exemption_mention = models.CharField("mention exacte d'exonération", max_length=255, blank=True)
    payment_terms = models.CharField("conditions de règlement", max_length=255, blank=True)
    early_discount_terms = models.CharField("escompte pour paiement anticipé", max_length=255, blank=True)
    sells_to_professionals = models.BooleanField("factures à des clients professionnels", default=False)
    late_penalty_rate = models.DecimalField("taux de pénalités de retard (%)", max_digits=7, decimal_places=3, null=True, blank=True)
    recovery_indemnity_euros = models.DecimalField("indemnité forfaitaire de recouvrement (€)", max_digits=8, decimal_places=2, null=True, blank=True)
    updated_at = models.DateTimeField("mis à jour le", auto_now=True)

    class Meta:
        verbose_name = "paramètres de facturation"
        verbose_name_plural = "paramètres de facturation"

    def __str__(self):
        return "Paramètres de facturation WESKA INK"

    def missing_for_issue(self):
        required = {
            "Nom légal": self.legal_name,
            "Forme juridique": self.legal_form,
            "Identifiant entreprise": self.company_identifier,
            "Adresse": self.address_line,
            "Code postal": self.postal_code,
            "Commune": self.city,
            "Pays / territoire": self.country,
            "E-mail professionnel": self.email,
            "Conditions de règlement": self.payment_terms,
            "Conditions d'escompte": self.early_discount_terms,
        }
        missing = [label for label, value in required.items() if not value]
        if self.vat_mode == self.VatMode.UNSET:
            missing.append("Régime de TVA")
        elif self.vat_mode == self.VatMode.TAXABLE and not self.vat_number:
            missing.append("Numéro de TVA")
        elif self.vat_mode == self.VatMode.EXEMPT and not self.vat_exemption_mention:
            missing.append("Mention d'exonération applicable")
        if self.sells_to_professionals:
            if self.late_penalty_rate is None:
                missing.append("Taux de pénalités de retard")
            if self.recovery_indemnity_euros is None:
                missing.append("Indemnité de recouvrement")
        return missing


class InvoiceSequence(models.Model):
    class Kind(models.TextChoices):
        INVOICE = "INVOICE", "Facture"
        CREDIT_NOTE = "CREDIT_NOTE", "Avoir"

    kind = models.CharField(max_length=12, choices=Kind.choices)
    year = models.PositiveSmallIntegerField()
    next_number = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["kind", "year"], name="billing_sequence_kind_year_uniq")]

    def __str__(self):
        return f"{self.get_kind_display()} · {self.year}"


class Invoice(models.Model):
    class Status(models.TextChoices):
        DRAFT = "DRAFT", "Brouillon"
        ISSUED = "ISSUED", "Émise"

    class BuyerType(models.TextChoices):
        INDIVIDUAL = "INDIVIDUAL", "Particulier"
        PROFESSIONAL = "PROFESSIONAL", "Professionnel"

    order = models.OneToOneField("orders.Order", verbose_name="commande source", on_delete=models.PROTECT, related_name="invoice")
    number = models.CharField("numéro de facture", max_length=40, blank=True)
    status = models.CharField("statut", max_length=8, choices=Status.choices, default=Status.DRAFT, db_index=True)
    buyer_type = models.CharField("type de client", max_length=12, choices=BuyerType.choices, default=BuyerType.INDIVIDUAL)
    buyer_name = models.CharField("nom / raison sociale du client", max_length=255, blank=True)
    buyer_address = models.CharField("adresse de facturation du client", max_length=500, blank=True)
    buyer_identifier = models.CharField("identifiant professionnel du client", max_length=80, blank=True)
    shipping_cents = models.PositiveIntegerField(default=0)
    shipping_excl_tax_cents = models.PositiveIntegerField(default=0)
    discount_cents = models.PositiveIntegerField(default=0)
    shipping_tax_rate = models.DecimalField("TVA sur les frais de livraison (%)", max_digits=6, decimal_places=3, null=True, blank=True)
    seller_snapshot = models.JSONField(default=dict, blank=True)
    vat_mode_snapshot = models.CharField(max_length=12, blank=True)
    vat_number_snapshot = models.CharField(max_length=32, blank=True)
    vat_exemption_mention_snapshot = models.CharField(max_length=255, blank=True)
    payment_terms_snapshot = models.CharField(max_length=255, blank=True)
    early_discount_terms_snapshot = models.CharField(max_length=255, blank=True)
    late_penalty_rate_snapshot = models.DecimalField(max_digits=7, decimal_places=3, null=True, blank=True)
    recovery_indemnity_euros_snapshot = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True)
    issue_date = models.DateField("date d'émission", null=True, blank=True)
    transaction_date = models.DateField("date de la vente", null=True, blank=True)
    total_excl_tax_cents = models.PositiveIntegerField(default=0)
    total_tax_cents = models.PositiveIntegerField(default=0)
    total_incl_tax_cents = models.PositiveIntegerField(default=0)
    tax_breakdown = models.JSONField(default=list, blank=True)
    issued_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField("créée le", auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "facture"
        verbose_name_plural = "factures"
        constraints = [models.UniqueConstraint(fields=["number"], condition=~models.Q(number=""), name="billing_invoice_number_uniq")]

    def __str__(self):
        return self.number or f"Brouillon · {self.order.number}"

    def save(self, *args, **kwargs):
        if self._state.adding and self.status != self.Status.DRAFT:
            raise ValidationError("Une facture doit être créée en brouillon puis émise depuis le service de facturation.")
        if not self._state.adding:
            previous = type(self).objects.only("status").get(pk=self.pk)
            if previous.status == self.Status.ISSUED:
                raise ValidationError("Une facture émise est figée. Corrige-la avec un avoir.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if self.status == self.Status.ISSUED:
            raise ValidationError("Une facture émise ne peut pas être supprimée. Corrige-la avec un avoir.")
        return super().delete(*args, **kwargs)

    @property
    def is_paid(self):
        return self.order.status in {"PAID", "PROCESSING", "READY", "COMPLETED"}

    @property
    def credited_cents(self):
        return sum(note.amount_cents for note in self.credit_notes.all())

    @property
    def remaining_creditable_cents(self):
        return max(0, self.total_incl_tax_cents - self.credited_cents)


class InvoiceLine(models.Model):
    invoice = models.ForeignKey(Invoice, verbose_name="facture", on_delete=models.CASCADE, related_name="lines")
    position = models.PositiveSmallIntegerField("position")
    description = models.CharField("désignation", max_length=255)
    sku = models.CharField("référence", max_length=60, blank=True)
    quantity = models.PositiveIntegerField("quantité")
    unit_price_ttc_cents = models.PositiveIntegerField("prix unitaire TTC (centimes)")
    tax_rate = models.DecimalField("taux de TVA (%)", max_digits=6, decimal_places=3, null=True, blank=True)
    unit_price_ht_cents = models.PositiveIntegerField(null=True, blank=True)
    line_total_ht_cents = models.PositiveIntegerField(null=True, blank=True)

    class Meta:
        ordering = ["position", "id"]
        constraints = [models.UniqueConstraint(fields=["invoice", "position"], name="billing_invoice_line_position_uniq")]
        verbose_name = "ligne de facture"
        verbose_name_plural = "lignes de facture"

    def __str__(self):
        return f"{self.quantity} × {self.description}"

    def save(self, *args, **kwargs):
        if Invoice.objects.filter(pk=self.invoice_id, status=Invoice.Status.ISSUED).exists():
            raise ValidationError("Les lignes d'une facture émise sont figées.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if Invoice.objects.filter(pk=self.invoice_id, status=Invoice.Status.ISSUED).exists():
            raise ValidationError("Les lignes d'une facture émise sont figées.")
        return super().delete(*args, **kwargs)

    @property
    def line_total_ttc_cents(self):
        return self.unit_price_ttc_cents * self.quantity


class CreditNote(models.Model):
    invoice = models.ForeignKey(Invoice, verbose_name="facture d'origine", on_delete=models.PROTECT, related_name="credit_notes")
    number = models.CharField("numéro d'avoir", max_length=40, unique=True)
    amount_cents = models.PositiveIntegerField("montant TTC crédité (centimes)")
    tax_breakdown = models.JSONField(default=list, blank=True)
    reason = models.CharField("motif", max_length=255)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, verbose_name="créé par", null=True, blank=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField("créé le", auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [models.CheckConstraint(condition=models.Q(amount_cents__gt=0), name="billing_credit_note_positive")]
        verbose_name = "avoir"
        verbose_name_plural = "avoirs"

    def __str__(self):
        return self.number

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValidationError("Un avoir émis est figé.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Un avoir émis ne peut pas être supprimé.")
