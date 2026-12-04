"""Product catalogue as an Excel workbook: export, blank template, and import.

The same columns are used everywhere, so a file exported from the back office can be edited
in Excel and imported again. A row is matched to an existing product by its reference (SKU):
a known reference updates the product, a new one creates it. Import happens in two steps:
``read_workbook`` checks every row without writing anything, ``apply_rows`` then saves the
rows the person confirmed, in one transaction.
"""
from dataclasses import asdict, dataclass, field
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from io import BytesIO

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils.text import slugify
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

from inventory.models import StockItem, StockMovement
from inventory.services import adjust_stock

from .models import Collection, Product

MAX_ROWS = 2000
MAX_FILE_BYTES = 5 * 1024 * 1024
SHEET_TITLE = "Produits"


@dataclass(frozen=True)
class Column:
    header: str
    key: str
    width: int
    help: str
    required: bool = False


COLUMNS = [
    Column("Référence", "sku", 16, "Référence unique (SKU). Une référence existante met le produit à jour, une nouvelle le crée.", True),
    Column("Nom", "name", 28, "Nom affiché sur le site.", True),
    Column("Statut", "status", 14, "Publié (visible sur le site), Non publié, Indisponible ou Archivé. Vide : Non publié."),
    Column("Collection", "collection", 18, "Nom de la collection. Une collection inconnue est créée, masquée sur le site jusqu'à ce que tu l'affiches."),
    Column("Prix TTC (€)", "price", 12, "Prix de vente, par exemple 18 ou 18,50.", True),
    Column("Coût d'achat (€)", "cost", 14, "Facultatif, sert au calcul de la marge."),
    Column("Stock", "stock", 9, "Quantité physique en stock. Un écart avec le stock actuel est enregistré comme ajustement."),
    Column("Seuil d'alerte", "alert_threshold", 12, "Alerte quand le stock disponible atteint ce nombre. Vide : 3 pour un nouveau produit."),
    Column("Mis en avant", "is_featured", 12, "Oui ou Non."),
    Column("Résumé", "short_description", 30, "240 caractères au plus."),
    Column("Description", "description", 40, "Texte complet de la fiche."),
    Column("Dimensions", "dimensions", 14, "Par exemple 5 × 7 cm."),
    Column("Durée de tenue", "wear_duration", 14, "Par exemple 3 à 5 jours."),
    Column("Conseils d'application", "application_instructions", 34, ""),
    Column("Précautions", "precautions", 34, ""),
]
TEXT_FIELDS = ("short_description", "description", "dimensions", "wear_duration", "application_instructions", "precautions")
MULTILINE_FIELDS = {"description", "application_instructions", "precautions"}
TEXT_LIMITS = {"sku": 60, "name": 160, "short_description": 240, "dimensions": 100, "wear_duration": 100}
STATUS_BY_LABEL = {label.casefold(): value for value, label in Product.Status.choices}
YES = {"oui", "o", "yes", "y", "1", "vrai", "x"}
NO = {"non", "n", "no", "0", "faux", ""}

HEADER_FILL = PatternFill("solid", fgColor="171312")
HEADER_FONT = Font(bold=True, color="F6F0E8")


# --------------------------------------------------------------------------- export

def _sheet(workbook):
    sheet = workbook.active
    sheet.title = SHEET_TITLE
    sheet.append([column.header for column in COLUMNS])
    for index, column in enumerate(COLUMNS, start=1):
        cell = sheet.cell(row=1, column=index)
        cell.fill, cell.font = HEADER_FILL, HEADER_FONT
        cell.alignment = Alignment(vertical="center")
        sheet.column_dimensions[get_column_letter(index)].width = column.width
    sheet.freeze_panes = "C2"
    sheet.row_dimensions[1].height = 22

    statuses = DataValidation(type="list", formula1='"' + ",".join(label for _, label in Product.Status.choices) + '"', allow_blank=True)
    yes_no = DataValidation(type="list", formula1='"Oui,Non"', allow_blank=True)
    for validation, key in ((statuses, "status"), (yes_no, "is_featured")):
        letter = get_column_letter(next(i for i, c in enumerate(COLUMNS, start=1) if c.key == key))
        validation.add(f"{letter}2:{letter}{MAX_ROWS + 1}")
        sheet.add_data_validation(validation)
    return sheet


def _help_sheet(workbook):
    sheet = workbook.create_sheet("Aide")
    sheet.append(["Colonne", "Obligatoire", "Contenu"])
    for cell in sheet[1]:
        cell.fill, cell.font = HEADER_FILL, HEADER_FONT
    for column in COLUMNS:
        sheet.append([column.header, "Oui" if column.required else "", column.help])
    sheet.append([])
    sheet.append(["Photos", "", "Les photos s'ajoutent ensuite dans la fiche du produit, dans la gestion."])
    sheet.append(["Visibilité", "", "Seuls les produits « Publié » sont visibles sur le site. Les autres restent dans la base."])
    sheet.append(["Cellule vide", "", "Pour un produit déjà dans la base, une cellule vide garde la valeur actuelle."])
    sheet.column_dimensions["A"].width = 24
    sheet.column_dimensions["B"].width = 12
    sheet.column_dimensions["C"].width = 100


def _save(workbook):
    buffer = BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def export_workbook(products):
    workbook = Workbook()
    sheet = _sheet(workbook)
    for product in products.select_related("collection", "stock"):
        stock = getattr(product, "stock", None)
        sheet.append([
            product.sku, product.name, product.get_status_display(),
            product.collection.name if product.collection else "",
            product.price, product.cost, stock.quantity_on_hand if stock else 0,
            stock.alert_threshold if stock else None, "Oui" if product.is_featured else "Non",
            product.short_description, product.description, product.dimensions, product.wear_duration,
            product.application_instructions, product.precautions,
        ])
    for row in sheet.iter_rows(min_row=2, min_col=5, max_col=6):
        for cell in row:
            cell.number_format = "#,##0.00"
    _help_sheet(workbook)
    return _save(workbook)


def template_workbook():
    workbook = Workbook()
    sheet = _sheet(workbook)
    sheet.append([
        "WI-BOT-001", "Rose sauvage", "Non publié", "Botanique", 18, 4.2, 25, 3, "Non",
        "Une rose aux traits fins.", "", "5 × 7 cm", "3 à 5 jours", "", "",
    ])
    _help_sheet(workbook)
    return _save(workbook)


# --------------------------------------------------------------------------- import

@dataclass
class ImportRow:
    line: int
    sku: str
    name: str
    action: str = "create"  # "create" or "update"
    values: dict = field(default_factory=dict)
    stock: int | None = None
    alert_threshold: int | None = None
    new_collection: str = ""
    changes: list = field(default_factory=list)
    errors: list = field(default_factory=list)

    @property
    def ok(self):
        return not self.errors

    @property
    def status_label(self):
        status = self.values.get("status")
        return Product.Status(status).label if status else ""

    def to_session(self):
        data = asdict(self)
        data["values"] = {key: str(value) if isinstance(value, Decimal) else value for key, value in self.values.items()}
        return data

    @classmethod
    def from_session(cls, data):
        row = cls(**data)
        for key in ("price", "cost"):
            if row.values.get(key) is not None:
                row.values[key] = Decimal(row.values[key])
        return row


class WorkbookError(Exception):
    """The file itself cannot be read: wrong format, missing columns, too many rows."""


def _text(value, multiline=False):
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    text = str(value).replace("\r\n", "\n").strip()
    return text if multiline else " ".join(text.split())


def _money(value, label, errors, required=False):
    if value in (None, ""):
        if required:
            errors.append(f"{label} manquant.")
        return None
    try:
        amount = Decimal(str(value).replace("€", "").replace(" ", "").replace(" ", "").replace(",", "."))
    except InvalidOperation:
        errors.append(f"{label} illisible : « {value} ».")
        return None
    amount = amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    if amount < 0 or (required and amount == 0):
        errors.append(f"{label} doit être positif.")
        return None
    return amount


def _whole(value, label, errors):
    if value in (None, ""):
        return None
    try:
        number = Decimal(str(value).replace(",", "."))
    except InvalidOperation:
        errors.append(f"{label} illisible : « {value} ».")
        return None
    if number != number.to_integral_value() or number < 0:
        errors.append(f"{label} doit être un nombre entier positif.")
        return None
    return int(number)


def read_workbook(uploaded_file):
    """Check every row of the uploaded workbook. Nothing is written to the database."""
    if uploaded_file.size > MAX_FILE_BYTES:
        raise WorkbookError("Le fichier dépasse 5 Mo.")
    try:
        workbook = load_workbook(uploaded_file, read_only=True, data_only=True)
    except Exception as error:  # openpyxl raises several unrelated types for unreadable files
        raise WorkbookError("Ce fichier n'est pas un classeur Excel (.xlsx) lisible.") from error
    sheet = workbook[SHEET_TITLE] if SHEET_TITLE in workbook.sheetnames else workbook.worksheets[0]
    rows = sheet.iter_rows(values_only=True)
    headers = [_text(value).casefold() for value in next(rows, ())]
    positions = {}
    for column in COLUMNS:
        if column.header.casefold() in headers:
            positions[column.key] = headers.index(column.header.casefold())
        elif column.required:
            raise WorkbookError(f"La colonne « {column.header} » est introuvable sur la première ligne. Pars du modèle à télécharger.")

    products = {product.sku.casefold(): product for product in Product.objects.select_related("collection", "stock")}
    collections = {collection.name.casefold(): collection for collection in Collection.objects.all()}
    seen = {}
    result = []
    for line, raw in enumerate(rows, start=2):
        cells = {key: raw[index] if index < len(raw) else None for key, index in positions.items()}
        if all(value in (None, "") for value in cells.values()):
            continue
        if len(result) >= MAX_ROWS:
            raise WorkbookError(f"Le fichier contient plus de {MAX_ROWS} produits. Découpe-le en plusieurs fichiers.")
        result.append(_check_row(line, cells, products, collections, seen))
    workbook.close()
    if not result:
        raise WorkbookError("Le fichier ne contient aucun produit sous la ligne des titres.")
    return result


def _check_row(line, cells, products, collections, seen):
    errors = []
    sku = _text(cells.get("sku"))
    name = _text(cells.get("name"))
    row = ImportRow(line=line, sku=sku, name=name, errors=errors)
    if not sku:
        errors.append("Référence manquante.")
    elif sku.casefold() in seen:
        errors.append(f"Référence déjà utilisée ligne {seen[sku.casefold()]}.")
    else:
        seen[sku.casefold()] = line
    existing = products.get(sku.casefold()) if sku else None
    row.action = "update" if existing else "create"
    if not name and not existing:
        errors.append("Nom manquant.")

    def given(key):
        # For a product already in the base, an empty cell keeps the current value.
        return key in cells and (not existing or _text(cells[key]) != "")

    values = {}
    if name:
        values["name"] = name
    for key in TEXT_FIELDS:
        if given(key):
            values[key] = _text(cells[key], multiline=key in MULTILINE_FIELDS)
    for key, limit in TEXT_LIMITS.items():
        text = sku if key == "sku" else values.get(key, "")
        if len(text) > limit:
            errors.append(f"{next(c.header for c in COLUMNS if c.key == key)} : {limit} caractères au plus.")

    price = _money(cells.get("price"), "Prix", errors, required=not existing)
    if price is not None:
        values["price"] = price
    if given("cost"):
        values["cost"] = _money(cells.get("cost"), "Coût d'achat", errors)

    if "status" in cells:
        label = _text(cells.get("status")).casefold()
        if label in STATUS_BY_LABEL:
            values["status"] = STATUS_BY_LABEL[label]
        elif label:
            errors.append(f"Statut inconnu : « {cells['status']} ». Choisis Publié, Non publié, Indisponible ou Archivé.")
        elif not existing:
            values["status"] = Product.Status.DRAFT
    if given("is_featured"):
        answer = _text(cells.get("is_featured")).casefold()
        if answer in YES:
            values["is_featured"] = True
        elif answer in NO:
            values["is_featured"] = False
        else:
            errors.append(f"Mis en avant : réponds Oui ou Non (« {cells['is_featured']} »).")
    if given("collection"):
        collection_name = _text(cells.get("collection"))
        if not collection_name:
            values["collection_id"] = None
        elif collection_name.casefold() in collections:
            values["collection_id"] = collections[collection_name.casefold()].pk
        elif len(collection_name) > 100:
            errors.append("Collection : 100 caractères au plus.")
        else:
            row.new_collection = collection_name

    row.stock = _whole(cells.get("stock"), "Stock", errors)
    row.alert_threshold = _whole(cells.get("alert_threshold"), "Seuil d'alerte", errors)
    if existing and row.stock is not None:
        stock = getattr(existing, "stock", None)
        if stock and row.stock < stock.quantity_reserved:
            errors.append(f"Stock : {stock.quantity_reserved} pièce(s) sont réservées par des commandes en cours, le stock ne peut pas descendre en dessous.")

    row.values = values
    row.changes = _changes(existing, row) if existing else []
    return row


def _changes(product, row):
    """Human-readable list of what an update will change, for the preview."""
    labels = {column.key: column.header for column in COLUMNS}
    changes = []
    for key, value in row.values.items():
        if key == "collection_id":
            current = product.collection_id
            if value != current:
                changes.append(labels["collection"])
        elif getattr(product, key) != value:
            changes.append(labels[key])
    if row.new_collection:
        changes.append(labels["collection"])
    stock = getattr(product, "stock", None)
    if row.stock is not None and stock and row.stock != stock.quantity_on_hand:
        changes.append(labels["stock"])
    if row.alert_threshold is not None and stock and row.alert_threshold != stock.alert_threshold:
        changes.append(labels["alert_threshold"])
    return changes


def _unique_slug(model, text, fallback, max_length):
    base = (slugify(text) or fallback)[: max_length - 6]
    candidate, suffix = base, 2
    while model.objects.filter(slug=candidate).exists():
        candidate, suffix = f"{base}-{suffix}", suffix + 1
    return candidate


@transaction.atomic
def apply_rows(rows, actor):
    """Create or update the products of rows without errors. Returns (created, updated)."""
    created = updated = 0
    new_collections = {}
    for row in rows:
        if not row.ok or (row.action == "update" and not row.changes):
            continue
        values = dict(row.values)
        if row.new_collection:
            key = row.new_collection.casefold()
            if key not in new_collections:
                new_collections[key] = Collection.objects.filter(name__iexact=row.new_collection).first() or Collection.objects.create(
                    name=row.new_collection, slug=_unique_slug(Collection, row.new_collection, "collection", 110), is_active=False,
                )
            values["collection_id"] = new_collections[key].pk
        product = Product.objects.filter(sku__iexact=row.sku).first()
        if product is None:
            product = Product(sku=row.sku, slug=_unique_slug(Product, values.get("name", row.sku), "produit", 180))
            created += 1
        else:
            updated += 1
        for key, value in values.items():
            setattr(product, key, value)
        try:
            product.full_clean(exclude=["image"])
            product.save()
            _apply_stock(product, row, actor)
        except ValidationError as error:
            # The whole import is rolled back; say which line stopped it.
            raise ValidationError(f"Ligne {row.line} ({row.sku}) : {' '.join(error.messages)}") from error
    return created, updated


def _apply_stock(product, row, actor):
    stock, _ = StockItem.objects.get_or_create(product=product)
    if row.alert_threshold is not None and row.alert_threshold != stock.alert_threshold:
        stock.alert_threshold = row.alert_threshold
        stock.save(update_fields=["alert_threshold", "updated_at"])
    if row.stock is not None and row.stock != stock.quantity_on_hand:
        delta = row.stock - stock.quantity_on_hand
        movement = StockMovement.Type.RECEIPT if stock.quantity_on_hand == 0 and delta > 0 else StockMovement.Type.ADJUSTMENT
        adjust_stock(product, delta, movement, "Import Excel du catalogue", actor)
