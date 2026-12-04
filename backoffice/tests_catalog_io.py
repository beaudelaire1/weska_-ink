"""Excel catalogue: export, template, two-step import, and the « Non publié » visibility."""
import io
from decimal import Decimal

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse
from openpyxl import Workbook, load_workbook

from catalog.models import Collection, Product
from catalog.spreadsheet import COLUMNS, MAX_ROWS, WorkbookError, apply_rows, read_workbook
from core.testing import make_product, make_staff
from inventory.models import StockItem, StockMovement

HEADERS = [column.header for column in COLUMNS]
XLSX_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def workbook_file(*rows, headers=HEADERS, name="catalogue.xlsx"):
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Produits"
    sheet.append(headers)
    for row in rows:
        sheet.append([row.get(header) for header in headers])
    buffer = io.BytesIO()
    workbook.save(buffer)
    return SimpleUploadedFile(name, buffer.getvalue(), content_type=XLSX_TYPE)


class ReadWorkbookTests(TestCase):
    def test_new_product_without_status_is_not_published(self):
        [row] = read_workbook(workbook_file({"Référence": "WI-NEW-1", "Nom": "Lys", "Prix TTC (€)": "18,50", "Stock": 12}))
        self.assertTrue(row.ok)
        self.assertEqual(row.action, "create")
        self.assertEqual(row.values["status"], Product.Status.DRAFT)
        self.assertEqual(row.values["price"], Decimal("18.50"))
        self.assertEqual(row.status_label, "Non publié")

    def test_reports_each_problem_with_its_line(self):
        rows = read_workbook(workbook_file(
            {"Référence": "WI-A", "Nom": "A", "Prix TTC (€)": 10},
            {"Référence": "WI-A", "Nom": "Doublon", "Prix TTC (€)": 10},
            {"Référence": "WI-B", "Prix TTC (€)": "dix"},
            {"Référence": "WI-C", "Nom": "C", "Prix TTC (€)": 5, "Statut": "Caché", "Stock": -2, "Mis en avant": "peut-être"},
        ))
        self.assertTrue(rows[0].ok)
        self.assertIn("Référence déjà utilisée ligne 2.", rows[1].errors)
        self.assertEqual(rows[2].line, 4)
        self.assertIn("Nom manquant.", rows[2].errors)
        self.assertIn("Prix illisible : « dix ».", rows[2].errors)
        self.assertEqual(len(rows[3].errors), 3)

    def test_known_reference_is_an_update_listing_only_what_changes(self):
        product = make_product(name="Rose sauvage", price="12.50", on_hand=10)
        [row] = read_workbook(workbook_file({"Référence": product.sku.lower(), "Nom": "Rose sauvage", "Prix TTC (€)": 14, "Stock": 10}))
        self.assertEqual(row.action, "update")
        self.assertEqual(row.changes, ["Prix TTC (€)"])  # empty cells keep the current values

    def test_empty_cell_keeps_existing_values(self):
        product = make_product(name="Rose")
        product.short_description = "Fine."
        product.is_featured = True
        product.save()
        [row] = read_workbook(workbook_file({"Référence": product.sku, "Prix TTC (€)": "", "Résumé": "", "Mis en avant": ""}))
        self.assertTrue(row.ok)
        self.assertEqual(row.changes, [])

    def test_stock_cannot_go_below_reserved_quantity(self):
        product = make_product(on_hand=10, reserved=4)
        [row] = read_workbook(workbook_file({"Référence": product.sku, "Nom": product.name, "Prix TTC (€)": 12.5, "Stock": 3}))
        self.assertFalse(row.ok)

    def test_rejects_unusable_files(self):
        with self.assertRaisesMessage(WorkbookError, "« Prix TTC (€) »"):
            read_workbook(workbook_file({"Référence": "X", "Nom": "Y"}, headers=["Référence", "Nom"]))
        with self.assertRaisesMessage(WorkbookError, "pas un classeur Excel"):
            read_workbook(SimpleUploadedFile("faux.xlsx", b"pas du tout un zip"))
        with self.assertRaisesMessage(WorkbookError, "aucun produit"):
            read_workbook(workbook_file())
        many = [{"Référence": f"R{i}", "Nom": "N", "Prix TTC (€)": 1} for i in range(MAX_ROWS + 1)]
        with self.assertRaisesMessage(WorkbookError, "plus de 2000"):
            read_workbook(workbook_file(*many))


class ApplyRowsTests(TestCase):
    def setUp(self):
        self.staff = make_staff()

    def test_creates_products_hidden_collection_and_stock_receipt(self):
        rows = read_workbook(workbook_file(
            {"Référence": "WI-N1", "Nom": "Lys", "Prix TTC (€)": 18, "Stock": 12, "Collection": "Printemps", "Seuil d'alerte": 5},
            {"Référence": "WI-N2", "Nom": "Lys", "Prix TTC (€)": 9, "Collection": "printemps", "Statut": "Publié"},
            {"Référence": "", "Nom": "Erreur", "Prix TTC (€)": 9},
        ))
        self.assertEqual(apply_rows(rows, self.staff), (2, 0))
        first, second = Product.objects.get(sku="WI-N1"), Product.objects.get(sku="WI-N2")
        self.assertEqual(first.status, Product.Status.DRAFT)
        self.assertEqual(second.status, Product.Status.PUBLISHED)
        self.assertNotEqual(first.slug, second.slug)
        collection = Collection.objects.get(name="Printemps")
        self.assertFalse(collection.is_active)
        self.assertEqual({first.collection_id, second.collection_id}, {collection.pk})
        stock = StockItem.objects.get(product=first)
        self.assertEqual((stock.quantity_on_hand, stock.alert_threshold), (12, 5))
        self.assertEqual(stock.movements.get().movement_type, StockMovement.Type.RECEIPT)

    def test_update_records_an_adjustment_and_skips_unchanged_rows(self):
        changed = make_product(name="Rose", price="12.50", on_hand=10)
        same = make_product(name="Pivoine", price="9.00", on_hand=4)
        rows = read_workbook(workbook_file(
            {"Référence": changed.sku, "Nom": "Rose", "Prix TTC (€)": 12.5, "Stock": 7, "Statut": "Non publié"},
            {"Référence": same.sku, "Nom": "Pivoine", "Prix TTC (€)": 9, "Stock": 4},
        ))
        self.assertEqual(apply_rows(rows, self.staff), (0, 1))
        changed.refresh_from_db()
        self.assertEqual(changed.status, Product.Status.DRAFT)
        self.assertEqual(changed.stock.quantity_on_hand, 7)
        self.assertEqual(changed.stock.movements.get().quantity_delta, -3)
        self.assertFalse(same.stock.movements.exists())


class ImportScreenTests(TestCase):
    def setUp(self):
        self.staff = make_staff(None, "catalog.view_product", "catalog.add_product", "catalog.change_product")
        self.client.force_login(self.staff)

    def test_preview_then_confirm(self):
        upload = workbook_file(
            {"Référence": "WI-P1", "Nom": "Lys", "Prix TTC (€)": 18, "Collection": "Été"},
            {"Référence": "WI-P2", "Prix TTC (€)": 18},
        )
        response = self.client.post(reverse("backoffice:product_import"), {"workbook": upload})
        self.assertContains(response, "Aperçu ligne par ligne")
        self.assertContains(response, "Nouvelle collection : Été.")
        self.assertContains(response, "Nom manquant.")
        self.assertContains(response, "Importer 1 produit")
        self.assertFalse(Product.objects.exists())

        response = self.client.post(reverse("backoffice:product_import_confirm"), follow=True)
        self.assertContains(response, "1 produit créé, 0 mis à jour, 1 ligne ignorée car en erreur")
        self.assertEqual(Product.objects.get().status, Product.Status.DRAFT)
        # The checked rows are used once.
        response = self.client.post(reverse("backoffice:product_import_confirm"), follow=True)
        self.assertContains(response, "aperçu a expiré")

    def test_wrong_file_type_is_refused_on_the_form(self):
        response = self.client.post(reverse("backoffice:product_import"), {"workbook": SimpleUploadedFile("liste.csv", b"a;b")})
        self.assertContains(response, "format Excel (.xlsx)")

    def test_export_round_trips_through_the_import(self):
        make_product(name="Rose sauvage", status=Product.Status.DRAFT)
        response = self.client.get(reverse("backoffice:product_export"))
        self.assertEqual(response["Content-Type"], XLSX_TYPE)
        sheet = load_workbook(io.BytesIO(response.content))["Produits"]
        self.assertEqual([cell.value for cell in sheet[1]], HEADERS)
        self.assertEqual(sheet["C2"].value, "Non publié")
        [row] = read_workbook(SimpleUploadedFile("export.xlsx", response.content))
        self.assertTrue(row.ok)
        self.assertEqual(row.changes, [])

    def test_template_download_and_permissions(self):
        response = self.client.get(reverse("backoffice:product_import_template"))
        self.assertIn("modele-import.xlsx", response["Content-Disposition"])
        viewer = make_staff(None, "catalog.view_product")
        self.client.force_login(viewer)
        self.assertEqual(self.client.get(reverse("backoffice:product_import")).status_code, 302)
        self.assertEqual(self.client.get(reverse("backoffice:product_export")).status_code, 200)
        self.assertNotContains(self.client.get(reverse("backoffice:products")), "Importer (Excel)")


class NotPublishedVisibilityTests(TestCase):
    def test_not_published_products_stay_off_the_site(self):
        hidden = make_product(name="Fleur secrète", status=Product.Status.DRAFT)
        visible = make_product(name="Fleur publique")
        catalogue = self.client.get(reverse("catalog:list"))
        self.assertContains(catalogue, visible.name)
        self.assertNotContains(catalogue, hidden.name)
        self.assertEqual(self.client.get(hidden.get_absolute_url()).status_code, 404)
