import json
import logging
from datetime import timedelta

import stripe
from django.conf import settings
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db.models import F
from django.shortcuts import get_object_or_404, redirect, render
from django.templatetags.static import static
from django.utils import timezone
from django.views.decorators.http import require_POST

from catalog.models import Product
from inventory.models import StockReservation

from .cart import MAX_LINE_QUANTITY, Cart
from .forms import CheckoutForm
from .models import Customer, DeliveryZone, Order
from .services import create_web_order, get_or_create_guest_customer

logger = logging.getLogger(__name__)


def _cart_context(cart):
    zones = list(DeliveryZone.objects.filter(is_active=True).order_by("fee_cents"))
    return {
        "cart": cart,
        "delivery_from_cents": zones[0].fee_cents if zones else None,
        "card_payment": bool(settings.STRIPE_SECRET_KEY),
    }


def _hx_trigger(name, **detail):
    return json.dumps({name: detail}, ensure_ascii=False)


def cart_detail(request):
    cart = Cart(request)
    context = _cart_context(cart)
    if not cart.items:
        # An empty cart still leads somewhere: a few real products to start from.
        context["suggestions"] = Product.objects.filter(status=Product.Status.PUBLISHED, stock__quantity_on_hand__gt=F("stock__quantity_reserved")).select_related("collection", "stock")[:4]
    for notice in cart.notices:
        messages.warning(request, notice)
    return render(request, "orders/cart.html", context)


def cart_add(request, product_id):
    product = get_object_or_404(Product.objects.select_related("stock", "collection"), pk=product_id, status=Product.Status.PUBLISHED)
    if request.method != "POST":
        return redirect("orders:cart")
    cart = Cart(request)
    try:
        quantity = int(request.POST.get("quantity", "1"))
    except ValueError:
        quantity = 1
    added = cart.add(product, max(1, min(quantity, MAX_LINE_QUANTITY)))
    if added:
        text = f"{product.name} ajouté au panier." if added == 1 else f"{added} × {product.name} ajoutés au panier."
        level = "success"
    else:
        text = f"Tu as déjà tout le stock disponible de « {product.name} » dans ton panier."
        level = "warning"
    if request.htmx:
        response = render(request, "orders/partials/cart_added.html", {"cart": cart, "line": cart.line_for(product.pk), "added": added})
        response["HX-Trigger"] = _hx_trigger("cartUpdated", added=added, message=text, level=level)
        return response
    (messages.success if added else messages.warning)(request, text)
    return redirect("orders:cart")


def _cart_contents_response(request, cart):
    response = render(request, "orders/partials/cart_contents.html", {**_cart_context(cart), "oob_indicator": True})
    if cart.notices:
        response["HX-Trigger"] = _hx_trigger("cartNotice", message=" ".join(cart.notices), level="warning")
    return response


@require_POST
def cart_update(request, product_id):
    try:
        quantity = int(request.POST.get("quantity", "1"))
    except ValueError:
        quantity = 1
    cart = Cart(request)
    cart.set_quantity(product_id, max(0, quantity))
    if request.htmx:
        return _cart_contents_response(request, cart)
    return redirect("orders:cart")


@require_POST
def cart_remove(request, product_id):
    cart = Cart(request)
    cart.remove(product_id)
    if request.htmx:
        return _cart_contents_response(request, cart)
    return redirect("orders:cart")


def checkout(request):
    cart = Cart(request)
    if not cart.items:
        messages.info(request, "Votre panier est vide.")
        return redirect("catalog:list")
    initial = {}
    if request.user.is_authenticated:
        saved_customer = Customer.objects.filter(user=request.user).first()
        if saved_customer:
            initial = {"full_name": saved_customer.full_name, "email": request.user.email or saved_customer.email, "phone": saved_customer.phone}
            if saved_customer.preferred_fulfillment:
                initial["fulfillment"] = saved_customer.preferred_fulfillment
            address = saved_customer.addresses.filter(is_default=True).first()
            if address:
                initial.update({
                    "shipping_address": address.address, "shipping_postal_code": address.postal_code, "shipping_city": address.city,
                    "delivery_zone": address.delivery_zone_id if address.delivery_zone and address.delivery_zone.is_active else None,
                })
    form = CheckoutForm(request.POST or None, initial=initial, subtotal_cents=sum(row["line_total_cents"] for row in cart.items))
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        email = data["email"].strip().lower()
        customer = Customer.objects.filter(user=request.user).first() if request.user.is_authenticated else None
        if customer is None:
            customer, _ = get_or_create_guest_customer(email, data["full_name"], data["phone"])
        customer.full_name, customer.phone = data["full_name"], data["phone"]
        customer.save(update_fields=["full_name", "phone"])
        try:
            order = create_web_order(customer, cart.items, data["fulfillment"], data.get("delivery_zone"), data.get("shipping_address"), data.get("shipping_postal_code"), data.get("shipping_city"), promo_code=form.promo)
        except ValidationError as error:
            form.add_error(None, error.message)
        else:
            # The order now holds the stock reservation; payment can be resumed from the
            # confirmation page, so the cart is emptied to avoid ordering the same items twice.
            cart.clear()
            return _start_payment(request, order)
    for notice in cart.notices:
        messages.warning(request, notice)
    from .models import PromoCode

    return render(request, "orders/checkout.html", {**_cart_context(cart), "form": form, "promo_codes_enabled": PromoCode.objects.filter(is_active=True).exists()})


def _start_payment(request, order):
    """Open (or reuse) the Stripe Checkout Session, then show the WESKA INK payment page."""
    from payments.services import create_checkout_session

    try:
        client_secret = create_checkout_session(order, request)
    except ValidationError as error:
        messages.error(request, error.messages[0])
        return redirect("orders:confirmation", number=order.number)
    except stripe.StripeError:
        logger.exception("Stripe Checkout could not be created for order %s", order.number)
        messages.error(request, "Le paiement n’a pas pu s’ouvrir. Ton stock reste réservé : réessaie dans un instant avec le bouton « Payer ma commande ».")
        return redirect("orders:confirmation", number=order.number)
    if client_secret:
        return redirect("orders:payment", number=order.number)
    # Online payment not configured: the confirmation page itself explains the next step.
    return redirect("orders:confirmation", number=order.number)


def order_payment(request, number):
    """Payment page: Stripe's Payment Element inside the WESKA INK checkout.

    Read-only: it shows the session opened by ``_start_payment``. Without an open session (expired,
    paid, or never started) it hands over to the confirmation page, which offers the right action.
    """
    from payments.models import Payment

    order = get_object_or_404(Order.objects.prefetch_related("items__product"), number=number, channel=Order.Channel.WEB)
    now = timezone.now()
    payment = (
        order.payments.filter(provider="stripe", status=Payment.Status.CREATED, expires_at__gt=now + timedelta(minutes=2))
        .exclude(client_secret="")
        .order_by("-created_at")
        .first()
    )
    if order.status != Order.Status.PENDING or payment is None or not settings.STRIPE_PUBLISHABLE_KEY:
        return redirect("orders:confirmation", number=order.number)
    config = {
        "publishableKey": settings.STRIPE_PUBLISHABLE_KEY,
        "clientSecret": payment.client_secret,
        "fonts": [{"family": "Inter Variable", "src": f"url({request.build_absolute_uri(static('vendor/fonts/files/inter-latin-wght-normal.woff2'))})", "weight": "100 900"}],
    }
    response = render(request, "orders/payment.html", {
        "order": order,
        "payment_config": config,
        "expires_at": payment.expires_at,
    })
    # The page carries a payment secret: never cache it, never send it in a Referer.
    response["Cache-Control"] = "no-store"
    response["Referrer-Policy"] = "same-origin"
    return response


@require_POST
def pay_order(request, number):
    order = get_object_or_404(Order, number=number, channel=Order.Channel.WEB)
    if order.status != Order.Status.PENDING:
        messages.info(request, "Cette commande n’attend plus de paiement.")
        return redirect("orders:confirmation", number=order.number)
    return _start_payment(request, order)


def order_confirmation(request, number):
    order = get_object_or_404(Order.objects.prefetch_related("items"), number=number, channel=Order.Channel.WEB)
    payment_configured = bool(settings.STRIPE_SECRET_KEY)
    returning_from_stripe = bool(request.GET.get("session_id"))
    can_pay = (
        payment_configured
        and order.status == Order.Status.PENDING
        and not returning_from_stripe
        and order.reservations.filter(status=StockReservation.Status.ACTIVE).exists()
    )
    return render(request, "orders/confirmation.html", {
        "order": order,
        "payment_configured": payment_configured,
        "payment_started": order.payments.exists(),
        "returning_from_stripe": returning_from_stripe,
        "can_pay": can_pay,
    })
