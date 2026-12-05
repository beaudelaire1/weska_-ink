from decimal import Decimal, InvalidOperation

from django.db.models import F, Q
from django.shortcuts import get_object_or_404, render
from django.urls import reverse

from core import seo

from .models import Collection, Product

SORTS = {
    "": ("Sélection", ("-is_featured", "name")),
    "prix": ("Prix croissant", ("price", "name")),
    "prix-desc": ("Prix décroissant", ("-price", "name")),
    "nouveautes": ("Nouveautés", ("-created_at",)),
}


def _sorted(products, request):
    key = request.GET.get("tri", "")
    return products.order_by(*SORTS.get(key, SORTS[""])[1]), key if key in SORTS else ""


def _products():
    return Product.objects.filter(status=Product.Status.PUBLISHED).select_related("collection", "stock")


def catalog(request):
    products = _products()
    query = request.GET.get("q", "").strip()
    collection_id = request.GET.get("collection", "")
    if query:
        products = products.filter(Q(name__icontains=query) | Q(short_description__icontains=query) | Q(sku__icontains=query))
    if collection_id.isdigit():
        products = products.filter(collection_id=int(collection_id))
    for param, lookup in (("min_price", "price__gte"), ("max_price", "price__lte")):
        raw_price = request.GET.get(param, "").strip()
        if raw_price:
            try:
                price = Decimal(raw_price.replace(",", "."))
                products = products.filter(**{lookup: price})
            except (InvalidOperation, ValueError):
                pass
    if request.GET.get("availability") == "in_stock":
        products = products.filter(stock__quantity_on_hand__gt=F("stock__quantity_reserved"))
    products, sort = _sorted(products, request)
    active_filters = bool(query or collection_id or request.GET.get("min_price") or request.GET.get("max_price") or request.GET.get("availability"))
    context = {
        "products": products, "collections": Collection.objects.filter(is_active=True), "query": query,
        "selected_collection": collection_id, "sorts": [(k, v[0]) for k, v in SORTS.items()], "sort": sort,
        "active_filters": active_filters,
    }
    template = "catalog/partials/product_grid.html" if request.htmx else "catalog/catalog.html"
    return render(request, template, context)


def collection(request, slug):
    selected = get_object_or_404(Collection, slug=slug, is_active=True)
    products, sort = _sorted(_products().filter(collection=selected), request)
    return render(request, "catalog/catalog.html", {
        "products": products, "collections": Collection.objects.filter(is_active=True), "active_collection": selected,
        "selected_collection": str(selected.id), "sorts": [(k, v[0]) for k, v in SORTS.items()], "sort": sort,
        "structured_data": [seo.breadcrumbs([("Boutique", reverse("catalog:list")), (selected.name, selected.get_absolute_url())])],
    })


def product_detail(request, slug):
    product = get_object_or_404(_products().prefetch_related("images"), slug=slug)
    related = _products().filter(collection=product.collection).exclude(pk=product.pk)[:4] if product.collection else []
    trail = [("Boutique", reverse("catalog:list"))]
    if product.collection:
        trail.append((product.collection.name, product.collection.get_absolute_url()))
    trail.append((product.name, product.get_absolute_url()))
    return render(request, "catalog/product_detail.html", {
        "product": product, "related_products": related,
        "structured_data": [seo.product(product), seo.breadcrumbs(trail)],
    })
