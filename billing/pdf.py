from decimal import ROUND_HALF_UP, Decimal
from io import BytesIO
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import LongTable, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

INK = colors.HexColor("#293329")
MUTED = colors.HexColor("#6d7168")
GREEN = colors.HexColor("#53664b")
PALE = colors.HexColor("#f2f3ed")
RULE = colors.HexColor("#dedfd7")


def _register_font():
    if "WeskaSans" in pdfmetrics.getRegisteredFontNames():
        return "WeskaSans"
    try:
        from pathlib import Path

        import reportlab

        font = Path(reportlab.__file__).parent / "fonts" / "Vera.ttf"
        pdfmetrics.registerFont(TTFont("WeskaSans", str(font)))
        return "WeskaSans"
    except (ImportError, OSError):
        return "Helvetica"


def _money(cents):
    value = Decimal(cents or 0) / Decimal("100")
    return f"{value:,.2f} €".replace(",", " ").replace(".", ",")


def _text(value):
    return escape(str(value or "")).replace("\n", "<br/>")


def _styles(font):
    base = getSampleStyleSheet()
    return {
        "body": ParagraphStyle("WeskaBody", parent=base["BodyText"], fontName=font, fontSize=8.6, leading=12, textColor=INK, spaceAfter=2),
        "small": ParagraphStyle("WeskaSmall", parent=base["BodyText"], fontName=font, fontSize=7.6, leading=10, textColor=MUTED),
        "title": ParagraphStyle("WeskaTitle", parent=base["Title"], fontName=font, fontSize=22, leading=26, textColor=INK, alignment=TA_RIGHT),
        "brand": ParagraphStyle("WeskaBrand", parent=base["Heading2"], fontName=font, fontSize=18, leading=22, textColor=GREEN),
        "section": ParagraphStyle("WeskaSection", parent=base["Heading3"], fontName=font, fontSize=9.5, leading=12, textColor=GREEN, spaceBefore=7, spaceAfter=5),
        "table_head": ParagraphStyle("WeskaTableHead", parent=base["BodyText"], fontName=font, fontSize=7.3, leading=9, textColor=colors.white),
        "table": ParagraphStyle("WeskaTable", parent=base["BodyText"], fontName=font, fontSize=7.7, leading=10, textColor=INK),
        "right": ParagraphStyle("WeskaRight", parent=base["BodyText"], fontName=font, fontSize=8.6, leading=12, textColor=INK, alignment=TA_RIGHT),
        "total": ParagraphStyle("WeskaTotal", parent=base["BodyText"], fontName=font, fontSize=12, leading=15, textColor=INK, alignment=TA_RIGHT),
    }


def _paragraph(text, style):
    return Paragraph(_text(text), style)


def _markup_paragraph(markup, style):
    return Paragraph(markup, style)


def _header(styles, title, number):
    return Table(
        [[_paragraph("WESKA INK", styles["brand"]), [_paragraph(title, styles["title"]), _paragraph(number, styles["right"])] ]],
        colWidths=[88 * mm, 88 * mm],
        style=TableStyle([
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("ALIGN", (1, 0), (1, 0), "RIGHT"),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
            ("LINEBELOW", (0, 0), (-1, -1), .8, GREEN),
        ]),
    )


def _parties_table(seller, buyer, styles):
    seller_rows = [seller.get("legal_name", ""), seller.get("trade_name", "")]
    if seller.get("legal_form"):
        seller_rows.append(f"Forme juridique : {seller['legal_form']}")
    if seller.get("company_identifier"):
        seller_rows.append(f"Identifiant : {seller['company_identifier']}")
    seller_rows.extend([seller.get("address", ""), seller.get("email", ""), seller.get("phone", "")])
    if seller.get("registry_city"):
        seller_rows.append(f"Registre : {seller['registry_city']}")
    if seller.get("share_capital"):
        seller_rows.append(f"Capital : {seller['share_capital']}")
    seller_rows = [row for row in seller_rows if row]
    buyer_rows = [buyer.get("name", ""), buyer.get("address", "")]
    if buyer.get("identifier"):
        buyer_rows.append(f"Identifiant client : {buyer['identifier']}")
    buyer_rows = [row for row in buyer_rows if row]
    left = [_markup_paragraph("<b>VENDEUR</b>", styles["small"])] + [_paragraph(row, styles["body"]) for row in seller_rows]
    right = [_markup_paragraph("<b>CLIENT</b>", styles["small"])] + [_paragraph(row, styles["body"]) for row in buyer_rows]
    rows = [[left, right]]
    return Table(rows, colWidths=[88 * mm, 88 * mm], style=TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), PALE),
        ("BOX", (0, 0), (-1, -1), .4, RULE),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 9),
        ("RIGHTPADDING", (0, 0), (-1, -1), 9),
        ("TOPPADDING", (0, 0), (-1, -1), 8),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
    ]))


def _table_style():
    return TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), GREEN),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("GRID", (0, 0), (-1, -1), .35, RULE),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#fbfbf8")]),
        ("ALIGN", (1, 0), (-1, -1), "RIGHT"),
        ("LEFTPADDING", (0, 0), (-1, -1), 5),
        ("RIGHTPADDING", (0, 0), (-1, -1), 5),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
    ])


def _invoice_story(invoice, *, credit_note=None):
    font = _register_font()
    styles = _styles(font)
    title = "AVOIR" if credit_note else "FACTURE"
    number = credit_note.number if credit_note else invoice.number
    story = [
        _header(styles, title, number),
        Spacer(1, 7 * mm),
        _parties_table(invoice.seller_snapshot, {
            "name": invoice.buyer_name,
            "address": invoice.buyer_address,
            "identifier": invoice.buyer_identifier,
        }, styles),
        Spacer(1, 5 * mm),
    ]
    meta_rows = [
        [_paragraph("Date d'émission", styles["small"]), _paragraph("Date de vente", styles["small"]), _paragraph("Commande / paiement", styles["small"])],
        [_paragraph(invoice.issue_date.strftime("%d/%m/%Y") if invoice.issue_date else "—", styles["body"]), _paragraph(invoice.transaction_date.strftime("%d/%m/%Y") if invoice.transaction_date else "—", styles["body"]), _paragraph(f"{invoice.order.number} · {invoice.order.payment_method_label or '—'}", styles["body"])],
    ]
    story.append(Table(meta_rows, colWidths=[58 * mm, 58 * mm, 60 * mm], style=TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("BACKGROUND", (0, 0), (-1, 0), PALE),
        ("BOX", (0, 0), (-1, -1), .35, RULE),
        ("LEFTPADDING", (0, 0), (-1, -1), 7),
        ("RIGHTPADDING", (0, 0), (-1, -1), 7),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
    ])))
    if credit_note:
        story.extend([Spacer(1, 4 * mm), _paragraph(f"Avoir relatif à la facture {invoice.number} · Motif : {credit_note.reason}", styles["body"]), Spacer(1, 4 * mm)])
    else:
        story.append(Spacer(1, 5 * mm))

    headings = ["Désignation", "Qté", "Prix unitaire HT", "TVA", "Total HT"]
    rows = [[_paragraph(value, styles["table_head"]) for value in headings]]
    if credit_note:
        for tax in credit_note.tax_breakdown:
            base = int(tax["base_cents"])
            rate = tax.get("rate", "0")
            rows.append([
                _paragraph(f"Avoir partiel · taux de TVA {rate}%", styles["table"]),
                _paragraph("1", styles["table"]),
                _paragraph(_money(base), styles["table"]),
                _paragraph(f"{rate}%", styles["table"]),
                _paragraph(_money(base), styles["table"]),
            ])
    else:
        for line in invoice.lines.all():
            rate = line.tax_rate if line.tax_rate is not None else Decimal("0")
            description = _text(line.description)
            if line.sku:
                description += f"<br/><font color='#7b8075'>{_text(line.sku)}</font>"
            rows.append([
                _markup_paragraph(description, styles["table"]),
                _paragraph(str(line.quantity), styles["table"]),
                _paragraph(_money(line.unit_price_ht_cents or 0), styles["table"]),
                _paragraph(f"{rate}%", styles["table"]),
                _paragraph(_money(line.line_total_ht_cents or 0), styles["table"]),
            ])
        if invoice.shipping_cents:
            rate = invoice.shipping_tax_rate or Decimal("0")
            shipping_ht = int((Decimal(invoice.shipping_cents) * Decimal("100") / (Decimal("100") + rate)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
            rows.append([_paragraph("Frais de livraison", styles["table"]), _paragraph("1", styles["table"]), _paragraph(_money(shipping_ht), styles["table"]), _paragraph(f"{rate}%", styles["table"]), _paragraph(_money(shipping_ht), styles["table"])])
        if invoice.discount_cents:
            label = "Réduction"
            if invoice.order.promo_code_label:
                label += f" ({invoice.order.promo_code_label})"
            discount = _money(-invoice.discount_cents)
            rows.append([_paragraph(label, styles["table"]), _paragraph("1", styles["table"]), _paragraph(discount, styles["table"]), _paragraph("0%", styles["table"]), _paragraph(discount, styles["table"])])
    story.append(LongTable(rows, colWidths=[76 * mm, 15 * mm, 34 * mm, 20 * mm, 31 * mm], repeatRows=1, style=_table_style()))
    story.append(Spacer(1, 4 * mm))

    if credit_note:
        breakdown = credit_note.tax_breakdown
        base_total = sum(row["base_cents"] for row in breakdown)
        gross_total = credit_note.amount_cents
    else:
        base_total = invoice.total_excl_tax_cents
        gross_total = invoice.total_incl_tax_cents
        breakdown = invoice.tax_breakdown
    totals = [[_paragraph("Total HT", styles["body"]), _paragraph(_money(base_total), styles["right"])]]
    for tax in breakdown:
        rate = tax.get("rate", "0")
        amount = tax.get("tax_cents", 0)
        totals.append([_paragraph(f"TVA {rate} %", styles["body"]), _paragraph(_money(amount), styles["right"])])
    totals.append([_paragraph("Total TTC", styles["total"]), _paragraph(_money(gross_total), styles["total"])])
    story.append(Table(totals, colWidths=[52 * mm, 45 * mm], hAlign="RIGHT", style=TableStyle([
        ("LINEABOVE", (0, 0), (-1, 0), .6, RULE),
        ("LINEABOVE", (0, -1), (-1, -1), .9, GREEN),
        ("ALIGN", (1, 0), (1, -1), "RIGHT"),
        ("LEFTPADDING", (0, 0), (-1, -1), 4),
        ("RIGHTPADDING", (0, 0), (-1, -1), 4),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
    ])))
    story.append(Spacer(1, 6 * mm))
    if invoice.vat_mode_snapshot == "EXEMPT" and invoice.vat_exemption_mention_snapshot:
        story.append(_paragraph(invoice.vat_exemption_mention_snapshot, styles["body"]))
    elif invoice.vat_number_snapshot:
        story.append(_paragraph(f"TVA vendeur : {invoice.vat_number_snapshot}", styles["small"]))
    if credit_note is None:
        story.append(_paragraph(f"Conditions de règlement : {invoice.payment_terms_snapshot}", styles["small"]))
        story.append(_paragraph(f"Escompte : {invoice.early_discount_terms_snapshot}", styles["small"]))
        if invoice.late_penalty_rate_snapshot is not None:
            story.append(_paragraph(f"Pénalités de retard : {invoice.late_penalty_rate_snapshot}% · Indemnité forfaitaire : {_money(int(invoice.recovery_indemnity_euros_snapshot * 100))}", styles["small"]))
    else:
        story.append(_paragraph(f"Montant à créditer : {_money(credit_note.amount_cents)}", styles["body"]))

    def footer(canvas, doc):
        canvas.saveState()
        canvas.setStrokeColor(RULE)
        canvas.line(18 * mm, 15 * mm, A4[0] - 18 * mm, 15 * mm)
        canvas.setFont(font, 7)
        canvas.setFillColor(MUTED)
        canvas.drawString(18 * mm, 10 * mm, "WESKA INK · Document conservé dans l'espace de gestion")
        canvas.drawRightString(A4[0] - 18 * mm, 10 * mm, f"Page {doc.page}")
        canvas.restoreState()

    return story, footer


def _render(invoice, credit_note=None):
    buffer = BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=A4, rightMargin=17 * mm, leftMargin=17 * mm, topMargin=16 * mm, bottomMargin=21 * mm, title=(credit_note.number if credit_note else invoice.number))
    story, footer = _invoice_story(invoice, credit_note=credit_note)
    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return buffer.getvalue()


def render_invoice_pdf(invoice):
    if invoice.status != "ISSUED":
        raise ValueError("Le PDF ne peut être créé que depuis une facture émise.")
    return _render(invoice)


def render_credit_note_pdf(credit_note):
    if credit_note.invoice.status != "ISSUED":
        raise ValueError("L'avoir doit être rattaché à une facture émise.")
    return _render(credit_note.invoice, credit_note=credit_note)
