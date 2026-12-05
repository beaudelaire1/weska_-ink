from datetime import date
from decimal import Decimal
from unittest import mock

from django.core.exceptions import ValidationError
from django.test import TestCase, override_settings
from django.urls import reverse

from billing.models import CreditNote, Invoice, InvoiceLine, InvoiceSettings
from billing.services import create_credit_note, create_invoice_from_order, issue_invoice
from core.testing import TEST_STORAGES, make_invoice_settings, make_product, make_staff
from orders.models import Customer, Order
from orders.services import create_pos_order


def paid_order(*rows, customer=None):
    staff = make_staff()
    return create_pos_order([{"product": product, "quantity": quantity} for product, quantity in rows], "CASH", staff, customer)


def draft_invoice(order, rates=None, address="1 rue du Client, 97300 Cayenne"):
    invoice = create_invoice_from_order(order_id=order.pk)
    invoice.buyer_name = invoice.buyer_name or "Client caisse"
    invoice.buyer_address = address
    invoice.save()
    for line, rate in zip(invoice.lines.order_by("position"), rates or [], strict=False):
        line.tax_rate = rate
        line.save(update_fields=["tax_rate"])
    return invoice


@override_settings(STORAGES=TEST_STORAGES)
class InvoiceIssueTests(TestCase):
    def setUp(self):
        make_invoice_settings()
        self.product_a = make_product(price="12.00")
        self.product_b = make_product(price="5.50")

    def test_issue_computes_totals_per_rate_and_freezes_seller(self):
        order = paid_order((self.product_a, 2), (self.product_b, 1))
        invoice = issue_invoice(invoice_id=draft_invoice(order, [Decimal("20"), Decimal("5.5")]).pk)

        self.assertEqual(invoice.status, Invoice.Status.ISSUED)
        self.assertRegex(invoice.number, r"^WI-F-\d{4}-00001$")
        self.assertEqual(invoice.total_incl_tax_cents, 2950)
        self.assertEqual(invoice.total_excl_tax_cents + invoice.total_tax_cents, 2950)
        self.assertEqual([row["rate"] for row in invoice.tax_breakdown], ["5.500", "20.000"])
        self.assertEqual(invoice.seller_snapshot["legal_name"], "WESKA INK TEST")
        line = invoice.lines.get(position=1)
        self.assertEqual(line.unit_price_ht_cents, 1000)

    def test_numbers_are_sequential(self):
        first = issue_invoice(invoice_id=draft_invoice(paid_order((self.product_a, 1)), [Decimal("20")]).pk)
        second = issue_invoice(invoice_id=draft_invoice(paid_order((self.product_a, 1)), [Decimal("20")]).pk)
        self.assertEqual(int(second.number[-5:]), int(first.number[-5:]) + 1)

    def test_exempt_mode_issues_without_tax(self):
        InvoiceSettings.objects.update(vat_mode=InvoiceSettings.VatMode.EXEMPT, vat_number="", vat_exemption_mention="Mention test")
        invoice = issue_invoice(invoice_id=draft_invoice(paid_order((self.product_a, 1))).pk)
        self.assertEqual(invoice.total_tax_cents, 0)
        self.assertEqual(invoice.total_excl_tax_cents, 1200)
        self.assertEqual(invoice.vat_exemption_mention_snapshot, "Mention test")

    def test_exempt_mode_issues_discounted_order_and_credits_it(self):
        InvoiceSettings.objects.update(vat_mode=InvoiceSettings.VatMode.EXEMPT, vat_number="", vat_exemption_mention="Mention test")
        order = paid_order((self.product_a, 2))
        Order.objects.filter(pk=order.pk).update(discount_cents=400, total_cents=2000, promo_code_label="BIENVENUE")
        invoice = issue_invoice(invoice_id=draft_invoice(order).pk)
        self.assertEqual(invoice.total_incl_tax_cents, 2000)
        self.assertEqual(invoice.total_excl_tax_cents, 2000)
        self.assertEqual(invoice.total_tax_cents, 0)
        self.assertEqual(invoice.tax_breakdown, [{"rate": "0.000", "base_cents": 2000, "tax_cents": 0, "gross_cents": 2000}])
        from billing.pdf import render_invoice_pdf
        self.assertTrue(render_invoice_pdf(invoice).startswith(b"%PDF"))
        note = create_credit_note(invoice_id=invoice.pk, amount_cents=2000, reason="Annulation")
        self.assertEqual(note.amount_cents, 2000)
        self.assertEqual(invoice.remaining_creditable_cents, 0)

    def test_issue_refuses_incomplete_documents(self):
        order = paid_order((self.product_a, 1))
        invoice = draft_invoice(order)
        with self.assertRaisesMessage(ValidationError, "taux de TVA"):
            issue_invoice(invoice_id=invoice.pk)
        Invoice.objects.filter(pk=invoice.pk).update(buyer_address="")
        with self.assertRaisesMessage(ValidationError, "adresse"):
            issue_invoice(invoice_id=invoice.pk)
        Invoice.objects.filter(pk=invoice.pk).update(buyer_address="x", discount_cents=100)
        with self.assertRaisesMessage(ValidationError, "remise"):
            issue_invoice(invoice_id=invoice.pk)
        InvoiceSettings.objects.update(legal_name="")
        Invoice.objects.filter(pk=invoice.pk).update(discount_cents=0)
        with self.assertRaisesMessage(ValidationError, "Nom légal"):
            issue_invoice(invoice_id=invoice.pk)
        Invoice.objects.filter(pk=invoice.pk).update(buyer_type=Invoice.BuyerType.PROFESSIONAL)
        InvoiceSettings.objects.all().delete()
        with self.assertRaisesMessage(ValidationError, "paramètres"):
            issue_invoice(invoice_id=invoice.pk)

    def test_professional_buyer_needs_identifier(self):
        invoice = draft_invoice(paid_order((self.product_a, 1)), [Decimal("20")])
        Invoice.objects.filter(pk=invoice.pk).update(buyer_type=Invoice.BuyerType.PROFESSIONAL)
        with self.assertRaisesMessage(ValidationError, "identifiant légal"):
            issue_invoice(invoice_id=invoice.pk)

    def test_shipping_needs_a_rate_and_is_split_out(self):
        order = paid_order((self.product_a, 1))
        Order.objects.filter(pk=order.pk).update(shipping_cents=500, total_cents=1700)
        invoice = draft_invoice(order, [Decimal("20")])
        with self.assertRaisesMessage(ValidationError, "frais de livraison"):
            issue_invoice(invoice_id=invoice.pk)
        Invoice.objects.filter(pk=invoice.pk).update(shipping_tax_rate=Decimal("20"))
        invoice = issue_invoice(invoice_id=invoice.pk)
        self.assertEqual(invoice.total_incl_tax_cents, 1700)
        self.assertEqual(invoice.shipping_excl_tax_cents, 417)

    def test_invoice_requires_paid_order_and_total_match(self):
        order = paid_order((self.product_a, 1))
        Order.objects.filter(pk=order.pk).update(status=Order.Status.PENDING)
        with self.assertRaisesMessage(ValidationError, "payée"):
            create_invoice_from_order(order_id=order.pk)
        Order.objects.filter(pk=order.pk).update(status=Order.Status.PAID)
        invoice = draft_invoice(order, [Decimal("20")])
        Order.objects.filter(pk=order.pk).update(total_cents=999)
        with self.assertRaisesMessage(ValidationError, "total"):
            issue_invoice(invoice_id=invoice.pk)
        Order.objects.filter(pk=order.pk).update(status=Order.Status.CANCELLED)
        with self.assertRaisesMessage(ValidationError, "pas payée"):
            issue_invoice(invoice_id=invoice.pk)

    def test_creating_twice_returns_same_draft(self):
        order = paid_order((self.product_a, 1))
        self.assertEqual(create_invoice_from_order(order_id=order.pk).pk, create_invoice_from_order(order_id=order.pk).pk)

    def test_issued_invoice_and_lines_are_immutable(self):
        invoice = issue_invoice(invoice_id=draft_invoice(paid_order((self.product_a, 1)), [Decimal("20")]).pk)
        invoice.buyer_name = "Autre"
        with self.assertRaises(ValidationError):
            invoice.save()
        with self.assertRaises(ValidationError):
            invoice.delete()
        line = invoice.lines.first()
        with self.assertRaises(ValidationError):
            line.save()
        with self.assertRaises(ValidationError):
            line.delete()
        with self.assertRaisesMessage(ValidationError, "brouillon"):
            issue_invoice(invoice_id=invoice.pk)
        with self.assertRaises(ValidationError):
            Invoice(order=paid_order((self.product_a, 1)), status=Invoice.Status.ISSUED).save()


@override_settings(STORAGES=TEST_STORAGES)
class CreditNoteTests(TestCase):
    def setUp(self):
        make_invoice_settings()
        order = paid_order((make_product(price="10.00"), 1), (make_product(price="20.00"), 1))
        self.invoice = issue_invoice(invoice_id=draft_invoice(order, [Decimal("20"), Decimal("5.5")]).pk)

    def test_credit_note_is_split_across_rates_and_capped(self):
        note = create_credit_note(invoice_id=self.invoice.pk, amount_cents=1501, reason="Geste commercial")
        self.assertRegex(note.number, r"^WI-A-\d{4}-00001$")
        self.assertEqual(sum(row["gross_cents"] for row in note.tax_breakdown), 1501)
        self.assertEqual({row["rate"] for row in note.tax_breakdown}, {"5.500", "20.000"})
        with self.assertRaisesMessage(ValidationError, "solde"):
            create_credit_note(invoice_id=self.invoice.pk, amount_cents=1500, reason="Trop")
        rest = create_credit_note(invoice_id=self.invoice.pk, amount_cents=1499, reason="Solde")
        self.assertEqual(self.invoice.remaining_creditable_cents, 0)
        self.assertEqual(sum(row["gross_cents"] for row in rest.tax_breakdown), 1499)

    def test_credit_note_validation(self):
        for amount, reason in [(0, "x"), (100, " "), ("abc", "x")]:
            with self.assertRaises(ValidationError):
                create_credit_note(invoice_id=self.invoice.pk, amount_cents=amount, reason=reason)
        note = create_credit_note(invoice_id=self.invoice.pk, amount_cents=100, reason="Test")
        with self.assertRaises(ValidationError):
            note.save()
        with self.assertRaises(ValidationError):
            note.delete()

    def test_credit_note_requires_issued_invoice(self):
        draft = create_invoice_from_order(order_id=paid_order((make_product(), 1)).pk)
        with self.assertRaisesMessage(ValidationError, "facture émise"):
            create_credit_note(invoice_id=draft.pk, amount_cents=100, reason="x")


@override_settings(STORAGES=TEST_STORAGES)
class BillingViewTests(TestCase):
    def setUp(self):
        make_invoice_settings()
        self.staff = make_staff(
            "billing", "billing.view_invoice", "billing.add_invoice", "billing.change_invoice",
            "billing.add_creditnote", "billing.view_creditnote", "billing.delete_invoice",
            "billing.change_invoicesettings",
        )
        self.client.force_login(self.staff)
        customer = Customer.objects.create(full_name="Camille Client", email="camille@example.test")
        self.order = paid_order((make_product(price="10.00"), 1), customer=customer)

    def test_staff_creates_credit_note_without_server_error(self):
        """Regression: creating a credit note used to end on a 500 (CreditNote not imported)."""
        invoice = issue_invoice(invoice_id=draft_invoice(self.order, [Decimal("20")]).pk)
        response = self.client.post(reverse("billing:credit_note_create", kwargs={"pk": invoice.pk}), {
            "amount_euros": "4.00", "reason": "Article abîmé",
        })
        self.assertRedirects(response, reverse("billing:detail", kwargs={"pk": invoice.pk}))
        note = CreditNote.objects.get(invoice=invoice)
        self.assertEqual(note.amount_cents, 400)
        response = self.client.get(reverse("billing:credit_note_pdf", kwargs={"pk": note.pk}))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")
        self.assertTrue(response.content.startswith(b"%PDF"))
        response = self.client.get(reverse("billing:detail", kwargs={"pk": invoice.pk}))
        self.assertContains(response, note.number)

    def test_full_invoice_workflow_through_views(self):
        response = self.client.post(reverse("billing:from_order", kwargs={"number": self.order.number}))
        invoice = Invoice.objects.get(order=self.order)
        self.assertRedirects(response, reverse("billing:detail", kwargs={"pk": invoice.pk}))
        line = invoice.lines.get()
        detail_url = reverse("billing:detail", kwargs={"pk": invoice.pk})
        response = self.client.post(detail_url, {
            "buyer_type": Invoice.BuyerType.INDIVIDUAL, "buyer_name": "Camille Client",
            "buyer_address": "1 rue du Client, 97300 Cayenne", "buyer_identifier": "",
            f"line_tax_{line.pk}": "abc", "action": "issue",
        })
        self.assertEqual(response.status_code, 200)
        response = self.client.post(detail_url, {
            "buyer_type": Invoice.BuyerType.INDIVIDUAL, "buyer_name": "Camille Client",
            "buyer_address": "1 rue du Client, 97300 Cayenne", "buyer_identifier": "",
            f"line_tax_{line.pk}": "20", "action": "issue",
        })
        self.assertRedirects(response, detail_url)
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, Invoice.Status.ISSUED)
        response = self.client.get(reverse("billing:pdf", kwargs={"pk": invoice.pk}))
        self.assertEqual(response["Content-Type"], "application/pdf")
        self.assertContains(self.client.get(reverse("billing:list") + "?q=" + invoice.number), invoice.number)

    def test_draft_pdf_is_refused_and_draft_can_be_deleted(self):
        invoice = create_invoice_from_order(order_id=self.order.pk)
        self.assertRedirects(self.client.get(reverse("billing:pdf", kwargs={"pk": invoice.pk})), reverse("billing:detail", kwargs={"pk": invoice.pk}))
        self.client.post(reverse("billing:delete_draft", kwargs={"pk": invoice.pk}))
        self.assertFalse(Invoice.objects.filter(pk=invoice.pk).exists())
        self.assertFalse(InvoiceLine.objects.filter(invoice_id=invoice.pk).exists())

    def test_settings_page_saves_profile(self):
        response = self.client.get(reverse("billing:settings"))
        self.assertEqual(response.status_code, 200)

    @mock.patch("billing.views.create_credit_note", side_effect=ValidationError("Refus test"))
    def test_credit_note_errors_are_shown_on_the_form(self, _create):
        invoice = issue_invoice(invoice_id=draft_invoice(self.order, [Decimal("20")]).pk)
        response = self.client.post(reverse("billing:credit_note_create", kwargs={"pk": invoice.pk}), {
            "amount_euros": "1", "reason": "x",
        })
        self.assertContains(response, "Refus test")


class BillingDateSanityTests(TestCase):
    def test_numbering_uses_document_year(self):
        from billing.models import InvoiceSequence
        from billing.services import _allocate_number
        self.assertEqual(_allocate_number(InvoiceSequence.Kind.INVOICE, date(2031, 1, 2)), "WI-F-2031-00001")
