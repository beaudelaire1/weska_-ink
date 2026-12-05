from django.contrib import messages
from django.contrib.auth.decorators import user_passes_test
from django.core.exceptions import ValidationError
from django.db.models import Q
from django.shortcuts import redirect, render

from catalog.models import Product
from core.permissions import staff_with

from .models import StockItem, StockMovement
from .services import adjust_stock


@user_passes_test(staff_with("inventory.view_stockitem"))
def stock_list(request):
    rows = StockItem.objects.select_related("product", "product__collection")
    query = request.GET.get("q", "").strip()
    low_only = request.GET.get("low") == "1"
    if query:
        rows = rows.filter(Q(product__name__icontains=query) | Q(product__sku__icontains=query))
    stock_items = list(rows)
    low_stock = [row for row in stock_items if row.available <= row.alert_threshold]
    if low_only:
        stock_items = low_stock
    movements = StockMovement.objects.select_related("stock_item__product", "actor")[:12]
    return render(request, "inventory/stock_list.html", {
        "stock_items": stock_items,
        "low_stock": low_stock,
        "movements": movements,
        "products": Product.objects.exclude(status=Product.Status.ARCHIVED).order_by("name"),
        "can_adjust_stock": request.user.is_superuser or request.user.has_perm("inventory.add_stockmovement"),
        "can_change_threshold": request.user.is_superuser or request.user.has_perm("inventory.change_stockitem"),
        "query": query,
        "low_only": low_only,
    })


@user_passes_test(staff_with("inventory.add_stockmovement"))
def stock_movement(request):
    if request.method != "POST":
        return redirect("inventory:list")
    try:
        product = Product.objects.get(pk=request.POST.get("product"))
        quantity = int(request.POST.get("quantity", "0"))
        kind = request.POST.get("movement_type", "")
        reason = request.POST.get("reason", "").strip()
        if kind not in (StockMovement.Type.RECEIPT, StockMovement.Type.ADJUSTMENT, StockMovement.Type.RETURN):
            raise ValidationError("Type de mouvement non autorisé.")
        if not reason or quantity == 0 or (kind != StockMovement.Type.ADJUSTMENT and quantity < 0):
            raise ValidationError("Saisissez un motif et une variation valide. Les ajustements peuvent être positifs ou négatifs.")
        adjust_stock(product, quantity, kind, reason, request.user)
        messages.success(request, f"Stock mis à jour pour {product.name}.")
    except Product.DoesNotExist:
        messages.error(request, "Produit introuvable.")
    except ValueError:
        messages.error(request, "La variation doit être un nombre entier, par exemple 12 ou -1.")
    except ValidationError as error:
        messages.error(request, error.messages[0])
    return redirect("inventory:list")


@user_passes_test(staff_with("inventory.change_stockitem"))
def stock_threshold(request):
    if request.method != "POST":
        return redirect("inventory:list")
    try:
        stock = StockItem.objects.get(pk=request.POST.get("stock"))
        threshold = int(request.POST.get("threshold", ""))
        if threshold < 0:
            raise ValueError
        stock.alert_threshold = threshold
        stock.save(update_fields=["alert_threshold", "updated_at"])
        messages.success(request, f"Seuil d'alerte enregistré pour {stock.product.name}.")
    except (StockItem.DoesNotExist, TypeError, ValueError):
        messages.error(request, "Le seuil de stock doit être un nombre entier positif ou nul.")
    return redirect("inventory:list")
