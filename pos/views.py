from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import user_passes_test
from django.core.exceptions import ValidationError
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render

from catalog.models import Product
from core.permissions import staff_with
from orders.forms import POSCustomerForm
from orders.models import Customer, Order
from orders.services import create_pos_order, transition_order


def payment_choices():
    labels = {"CASH": "Espèces", "CARD": "Carte bancaire", "TRANSFER": "Virement", "OTHER": "Autre"}
    return [(method, labels.get(method, method.title())) for method in settings.POS_PAYMENT_METHODS]


@user_passes_test(staff_with("orders.add_order"))
def sale(request):
    products = Product.objects.filter(status=Product.Status.PUBLISHED).select_related("collection", "stock").order_by("name")
    form = POSCustomerForm(request.POST or None, choices=payment_choices())
    if request.method == "POST":
        rows = []
        for product in products:
            try:
                quantity = max(0, int(request.POST.get(f"qty_{product.pk}", "0")))
            except ValueError:
                quantity = 0
            if quantity:
                rows.append({"product": product, "quantity": quantity})
        if not rows:
            form.add_error(None, "Sélectionnez au moins un article.")
        if form.is_valid() and rows:
            data = form.cleaned_data
            customer = None
            if data["email"]:
                customer, _ = Customer.objects.get_or_create(email=data["email"].strip().lower(), defaults={"full_name": data["full_name"] or "Client caisse", "phone": data["phone"]})
            elif data["full_name"] or data["phone"]:
                customer = Customer.objects.create(full_name=data["full_name"] or "Client caisse", email="", phone=data["phone"])
            try:
                order = create_pos_order(rows, data["payment_method"], request.user, customer)
            except ValidationError as error:
                form.add_error(None, error.message)
            else:
                messages.success(request, f"Vente {order.number} enregistrée.")
                return redirect("pos:receipt", number=order.number)
    query = request.GET.get("q", "").strip()
    if query:
        products = products.filter(Q(name__icontains=query) | Q(sku__icontains=query))
    return render(request, "pos/sale.html", {"products": products, "form": form})


@user_passes_test(staff_with("orders.view_order"))
def dashboard(request):
    return redirect("backoffice:dashboard")


@user_passes_test(staff_with("orders.view_order"))
def order_list(request):
    return redirect("backoffice:orders")


@user_passes_test(staff_with("orders.change_order"))
def update_order(request, number):
    order = get_object_or_404(Order, number=number)
    if request.method == "POST":
        try:
            new_status = request.POST.get("status")
            if new_status == order.status:
                messages.info(request, "Aucun changement de statut à enregistrer.")
            else:
                transition_order(order, new_status, request.user, request.POST.get("note", ""))
                messages.success(request, "Statut de commande mis à jour.")
        except ValidationError as error:
            messages.error(request, error.message)
    return redirect("backoffice:order_detail", number=order.number)


@user_passes_test(staff_with("orders.view_order"))
def receipt(request, number):
    order = get_object_or_404(Order.objects.select_related("customer", "created_by").prefetch_related("items"), number=number, channel=Order.Channel.POS)
    return render(request, "pos/receipt.html", {"order": order})
