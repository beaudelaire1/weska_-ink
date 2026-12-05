from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import user_passes_test
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render

from backoffice import views as backoffice_views
from catalog.models import Product
from core.permissions import staff_with
from orders.forms import POSCustomerForm
from orders.models import Order
from orders.services import create_pos_order, resolve_pos_customer


def payment_choices():
    labels = {"CASH": "Espèces", "CARD": "Carte bancaire", "TRANSFER": "Virement", "OTHER": "Autre"}
    return [(method, labels.get(method, method.title())) for method in settings.POS_PAYMENT_METHODS]


@user_passes_test(staff_with("orders.add_order"))
def sale(request):
    products = Product.objects.filter(status=Product.Status.PUBLISHED).select_related("collection", "stock").order_by("name")
    form = POSCustomerForm(request.POST or None, choices=payment_choices())
    quantities = {}
    if request.method == "POST":
        rows = []
        for product in products:
            try:
                quantity = max(0, int(request.POST.get(f"qty_{product.pk}", "0")))
            except ValueError:
                quantity = 0
            if quantity:
                quantities[product.pk] = quantity
                rows.append({"product": product, "quantity": quantity})
        if not rows:
            form.add_error(None, "Sélectionnez au moins un article.")
        if form.is_valid() and rows:
            data = form.cleaned_data
            try:
                with transaction.atomic():
                    customer = resolve_pos_customer(data["email"], data["full_name"], data["phone"])
                    order = create_pos_order(rows, data["payment_method"], request.user, customer)
            except ValidationError as error:
                form.add_error(None, error.message)
            else:
                messages.success(request, f"Vente {order.number} enregistrée.")
                return redirect("pos:receipt", number=order.number)
    query = request.GET.get("q", "").strip()
    if query:
        products = products.filter(Q(name__icontains=query) | Q(sku__icontains=query))
    products = list(products)
    for product in products:
        # Keep the basket when the sale is refused (missing payment method, stock changed...).
        product.basket_quantity = quantities.get(product.pk, 0)
    return render(request, "pos/sale.html", {"products": products, "form": form, "query": query})


@user_passes_test(staff_with("orders.view_order"))
def dashboard(request):
    return redirect("backoffice:dashboard")


@user_passes_test(staff_with("orders.view_order"))
def order_list(request):
    return redirect("backoffice:orders")


# Status changes live in the back-office; this route is kept for links already printed.
update_order = backoffice_views.order_update


@user_passes_test(staff_with("orders.view_order"))
def receipt(request, number):
    from billing.models import InvoiceSettings

    order = get_object_or_404(Order.objects.select_related("customer", "created_by").prefetch_related("items"), number=number, channel=Order.Channel.POS)
    return render(request, "pos/receipt.html", {"order": order, "seller": InvoiceSettings.objects.order_by("pk").first()})
