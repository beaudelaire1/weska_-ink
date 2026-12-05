from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction

from inventory.models import StockItem
from inventory.services import reserve_order

from .models import Customer, Order, OrderItem, OrderStatusHistory, PromoCode

ALLOWED_TRANSITIONS = {
    # Pending checkout sessions are canceled by Stripe's expiry event or the cleanup command.
    Order.Status.PENDING: set(),
    Order.Status.PAID: {Order.Status.PROCESSING, Order.Status.READY, Order.Status.COMPLETED},
    Order.Status.PROCESSING: {Order.Status.READY, Order.Status.COMPLETED},
    Order.Status.READY: {Order.Status.COMPLETED},
    # Paid orders are cancelled through cancel_and_refund_order (refund, restock, credit note).
    Order.Status.COMPLETED: set(),
    Order.Status.CANCELLED: set(),
    Order.Status.REFUNDED: set(),
}


def normalize_email(email):
    return (email or "").strip().lower()


def get_or_create_guest_customer(email, full_name="", phone=""):
    """Return the single guest profile for ``email``, creating it if needed.

    Guest profiles are unique per case-insensitive address (database constraint), so a
    concurrent creation is resolved by re-reading the row created by the other request.
    """
    email = normalize_email(email)
    if not email:
        raise ValueError("A guest profile requires an e-mail address.")
    existing = Customer.objects.filter(email__iexact=email, user__isnull=True).order_by("pk").first()
    if existing:
        return existing, False
    try:
        with transaction.atomic():
            return Customer.objects.create(full_name=full_name or "Client", email=email, phone=phone or ""), True
    except IntegrityError:
        return Customer.objects.filter(email__iexact=email, user__isnull=True).order_by("pk").get(), False


def resolve_pos_customer(email="", full_name="", phone=""):
    """Find or create the customer profile for a till sale.

    An address may legitimately sit on two profiles: a guest profile and the provisional
    profile of an account that has not been verified yet. The till attaches the sale to the
    verified account when there is one, otherwise to the guest profile, which is merged into
    the account when its owner verifies the address.
    """
    email = normalize_email(email)
    full_name = (full_name or "").strip()
    phone = (phone or "").strip()
    if not email:
        if not (full_name or phone):
            return None
        return Customer.objects.create(full_name=full_name or "Client caisse", email="", phone=phone)
    customer = (
        Customer.objects.filter(email__iexact=email, user__isnull=False, user__is_active=True)
        .order_by("pk")
        .first()
    )
    if customer is None:
        customer, _ = get_or_create_guest_customer(email, full_name or "Client caisse", phone)
    updates = []
    if phone and not customer.phone:
        customer.phone = phone
        updates.append("phone")
    if full_name and customer.full_name in {"", "Client", "Client caisse"}:
        customer.full_name = full_name
        updates.append("full_name")
    if updates:
        customer.save(update_fields=updates)
    return customer


def find_promo_code(code):
    """Return the ``PromoCode`` matching what the customer typed (case and spaces ignored), or ``None``."""
    code = (code or "").strip().upper()
    return PromoCode.objects.filter(code=code).first() if code else None


@transaction.atomic
def create_web_order(customer, cart_rows, fulfillment, delivery_zone=None, address=None, postal_code="", city="", promo_code=None):
    if not cart_rows:
        raise ValidationError("Votre panier est vide.")
    subtotal = sum(row["product"].price_cents * row["quantity"] for row in cart_rows)
    shipping = delivery_zone.fee_cents if fulfillment == Order.Fulfillment.DELIVERY and delivery_zone else 0
    if fulfillment == Order.Fulfillment.DELIVERY and not delivery_zone:
        raise ValidationError("Choisissez une zone de livraison.")
    discount = 0
    if promo_code is not None:
        # Lock the code row so two simultaneous orders cannot exceed its usage limit.
        promo_code = PromoCode.objects.select_for_update().get(pk=promo_code.pk)
        promo_code.check_usable(subtotal)
        discount = promo_code.discount_for(subtotal)
    order = Order.objects.create(
        customer=customer, channel=Order.Channel.WEB, status=Order.Status.PENDING,
        fulfillment=fulfillment, delivery_zone=delivery_zone,
        delivery_zone_name=delivery_zone.name if delivery_zone else "",
        shipping_address=address or "", shipping_postal_code=postal_code or "", shipping_city=city or "",
        subtotal_cents=subtotal, shipping_cents=shipping, discount_cents=discount,
        total_cents=subtotal - discount + shipping,
        promo_code=promo_code, promo_code_label=promo_code.code if promo_code else "",
    )
    for row in cart_rows:
        product, quantity = row["product"], row["quantity"]
        OrderItem.objects.create(order=order, product=product, product_name=product.name, sku=product.sku, quantity=quantity, unit_price_cents=product.price_cents, unit_cost_cents=product.cost_cents)
    reserve_order(order)
    OrderStatusHistory.objects.create(order=order, old_status="", new_status=order.status, note="Commande créée et stock réservé.")
    from backoffice.notifications import notify_order_created
    notify_order_created(order)
    return order


@transaction.atomic
def create_pos_order(cart_rows, payment_method, actor, customer=None):
    if not cart_rows:
        raise ValidationError("Sélectionnez au moins un article.")
    subtotal = sum(row["product"].price_cents * row["quantity"] for row in cart_rows)
    order = Order.objects.create(customer=customer, channel=Order.Channel.POS, status=Order.Status.PAID, fulfillment=Order.Fulfillment.PICKUP, subtotal_cents=subtotal, total_cents=subtotal, payment_method=payment_method, created_by=actor)
    for row in cart_rows:
        product, quantity = row["product"], row["quantity"]
        OrderItem.objects.create(order=order, product=product, product_name=product.name, sku=product.sku, quantity=quantity, unit_price_cents=product.price_cents, unit_cost_cents=product.cost_cents)
    # A POS sale consumes stock in the same database transaction as the paid order.
    stocks = {stock.product_id: stock for stock in StockItem.objects.select_for_update().filter(product_id__in=[row["product"].pk for row in cart_rows]).order_by("product_id")}
    for row in cart_rows:
        stock = stocks.get(row["product"].pk)
        if not stock or stock.available < row["quantity"]:
            raise ValidationError(f"Stock insuffisant pour {row['product'].name}.")
    from inventory.models import StockMovement
    for row in cart_rows:
        product, quantity = row["product"], row["quantity"]
        stock = stocks[product.pk]
        available_before = stock.available
        stock.quantity_on_hand -= quantity
        stock.save(update_fields=["quantity_on_hand", "updated_at"])
        movement = StockMovement.objects.create(stock_item=stock, movement_type=StockMovement.Type.POS_SALE, quantity_delta=-quantity, reason=f"Commande {order.number}", order=order, actor=actor)
        if available_before > stock.alert_threshold and stock.available <= stock.alert_threshold:
            from backoffice.notifications import notify_low_stock
            notify_low_stock(stock, event_key=f"stock-movement:{movement.pk}", order=order, actor=actor, reason="Vente physique en caisse")
    OrderStatusHistory.objects.create(order=order, old_status="", new_status=order.status, note=f"Vente physique réglée par {payment_method}.", actor=actor)
    from backoffice.notifications import notify_order_created
    notify_order_created(order)
    return order


@transaction.atomic
def transition_order(order, new_status, actor=None, note=""):
    order = Order.objects.select_for_update().get(pk=order.pk)
    if new_status not in ALLOWED_TRANSITIONS.get(order.status, set()):
        raise ValidationError(f"Transition non autorisée : {order.get_status_display()} → {dict(Order.Status.choices).get(new_status, new_status)}.")
    note = (note or "").strip()
    if new_status == Order.Status.CANCELLED and not note:
        raise ValidationError("Indique le motif de l'annulation pour informer le client et l'équipe.")
    old = order.status
    order.status = new_status
    order.save(update_fields=["status", "updated_at"])
    history = OrderStatusHistory.objects.create(order=order, old_status=old, new_status=new_status, note=note, actor=actor)
    if new_status == Order.Status.CANCELLED:
        from inventory.services import release_order_reservations
        release_order_reservations(order)
    from backoffice.notifications import notify_order_status
    notify_order_status(order, history)
    return order


# Full cancellation and refund only while the order has not entered preparation (decision of 2026-12-03).
REFUNDABLE_STATUSES = {Order.Status.PAID}


def cancel_and_refund_order(order, actor, reason, restock=True):
    """Cancel a paid order whose preparation has not started, refund it in full and credit its invoice.

    Steps, in an order that keeps a crash recoverable:
    1. validate, then refund the card payment through Stripe (idempotent per order), so no
       database change happens if Stripe refuses;
    2. in one transaction: put the items back in stock (optional, e.g. not for damaged goods),
       issue a credit note for what remains of an issued invoice (or delete a draft), set the
       order to REFUNDED and notify the customer and the team.
    A till sale is refunded at the counter; the history records how.
    """
    from billing.models import Invoice
    from billing.services import create_credit_note
    from inventory.models import StockMovement
    from inventory.services import adjust_stock
    from payments.models import Payment
    from payments.services import refund_order_payment

    reason = (reason or "").strip()
    if not reason:
        raise ValidationError("Indique le motif de l'annulation.")
    order = Order.objects.get(pk=order.pk)
    if order.status == Order.Status.REFUNDED:
        return order
    if order.status not in REFUNDABLE_STATUSES:
        raise ValidationError(f"Une commande au statut « {order.get_status_display()} » ne peut pas être annulée et remboursée : la préparation a commencé ou la commande est close.")

    paid_by_stripe = order.payments.filter(provider="stripe", status__in=[Payment.Status.PAID, Payment.Status.REFUNDED]).exists()
    if paid_by_stripe:
        refund_id = refund_order_payment(order, reason)
        refund_label = f"remboursement par carte via Stripe ({refund_id}), visible sous 5 à 10 jours ouvrés."
    else:
        refund_label = f"remboursement au comptoir ({order.payment_method_label or 'moyen de paiement initial'})."

    with transaction.atomic():
        order = Order.objects.select_for_update().get(pk=order.pk)
        if order.status == Order.Status.REFUNDED:
            return order
        if order.status not in REFUNDABLE_STATUSES:
            raise ValidationError("Le statut de la commande a changé entre-temps ; recharge la page.")
        if restock:
            for item in order.items.select_related("product").order_by("product_id"):
                if item.product_id:
                    adjust_stock(item.product, item.quantity, StockMovement.Type.CANCELLATION, reason=f"Annulation de la commande {order.number}", actor=actor, order=order)
        invoice = Invoice.objects.select_for_update().filter(order=order).first()
        if invoice and invoice.status == Invoice.Status.ISSUED:
            remaining = invoice.remaining_creditable_cents
            if remaining:
                create_credit_note(invoice_id=invoice.pk, amount_cents=remaining, reason=f"Annulation de la commande {order.number} : {reason}"[:255], actor=actor)
        elif invoice:
            invoice.delete()
        old_status = order.status
        order.status = Order.Status.REFUNDED
        order.save(update_fields=["status", "updated_at"])
        note = f"Annulée et remboursée : {reason}"[:240]
        history = OrderStatusHistory.objects.create(order=order, old_status=old_status, new_status=order.status, note=note, actor=actor)
        from backoffice.notifications import notify_order_refunded
        notify_order_refunded(order, history, refund_label)
    return order
