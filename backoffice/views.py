from datetime import datetime, time, timedelta

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login, logout
from django.contrib.auth.decorators import user_passes_test
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, F, Max, Q, Sum
from django.db.models.functions import TruncDate
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.text import slugify
from django.views.decorators.http import require_POST

from billing.models import Invoice
from catalog.models import Collection, Product, ProductImage
from core.permissions import staff_with
from customer_portal.privacy import ERASED_NAME, erase_customer_profile
from inventory.models import StockItem, StockMovement
from inventory.services import adjust_stock
from orders.models import Customer, DeliveryZone, Order
from orders.services import ALLOWED_TRANSITIONS, REFUNDABLE_STATUSES, cancel_and_refund_order, transition_order

from .forms import (
    CollectionForm,
    CustomerForm,
    DeliveryZoneForm,
    GalleryUploadForm,
    OrderOperationsForm,
    OrderRefundForm,
    OrderStatusForm,
    ProductForm,
    ProductImageFormSet,
    StaffAuthenticationForm,
)
from .models import Notification
from .notifications import deliver_notification_email


def _can_view_backoffice(user):
    permissions = (
        "catalog.view_product", "catalog.view_collection", "inventory.view_stockitem",
        "orders.view_order", "orders.view_customer", "orders.view_deliveryzone",
        "billing.view_invoice",
    )
    return user.is_authenticated and user.is_staff and (
        user.is_superuser or any(user.has_perm(permission) for permission in permissions)
    )


staff_backoffice = user_passes_test(_can_view_backoffice)


def staff_login(request):
    if _can_view_backoffice(request.user):
        return redirect("backoffice:dashboard")
    form = StaffAuthenticationForm(request, data=request.POST or None)
    if request.method == "POST" and form.is_valid():
        login(request, form.get_user())
        next_url = request.POST.get("next") or request.GET.get("next")
        if next_url and url_has_allowed_host_and_scheme(next_url, allowed_hosts={request.get_host()}):
            return redirect(next_url)
        return redirect("backoffice:dashboard")
    return render(request, "backoffice/login.html", {"form": form, "idle_minutes": settings.WESKA_STAFF_IDLE_TIMEOUT // 60})


@user_passes_test(lambda user: user.is_authenticated and user.is_staff)
@require_POST
def sign_out(request):
    logout(request)
    return redirect("home")


def _unique_product_slug(name, current=None):
    base = slugify(name) or "produit"
    candidate = base
    suffix = 2
    products = Product.objects.all()
    if current:
        products = products.exclude(pk=current.pk)
    while products.filter(slug=candidate).exists():
        candidate = f"{base}-{suffix}"
        suffix += 1
    return candidate


@staff_backoffice
def dashboard(request):
    today = timezone.localdate()
    can_orders = request.user.is_superuser or request.user.has_perm("orders.view_order")
    can_stock = request.user.is_superuser or request.user.has_perm("inventory.view_stockitem")
    can_products = request.user.is_superuser or request.user.has_perm("catalog.view_product")
    can_customers = request.user.is_superuser or request.user.has_perm("orders.view_customer")
    can_billing = request.user.is_superuser or request.user.has_perm("billing.view_invoice")

    paid_orders = Order.objects.filter(status__in=Order.PAID_STATUSES) if can_orders else Order.objects.none()
    start_today = timezone.make_aware(datetime.combine(today, time.min))
    today_orders = paid_orders.filter(created_at__gte=start_today)

    low_stock = StockItem.objects.select_related("product").annotate(
        available_qty=F("quantity_on_hand") - F("quantity_reserved"),
    ).filter(available_qty__lte=F("alert_threshold")).order_by("available_qty", "product__name") if can_stock else StockItem.objects.none()

    week_start = today - timedelta(days=6)
    week_start_dt = timezone.make_aware(datetime.combine(week_start, time.min))
    revenue_by_date = {
        row["day"]: row["total"] or 0
        for row in paid_orders.filter(created_at__gte=week_start_dt)
        .annotate(day=TruncDate("created_at", tzinfo=timezone.get_current_timezone()))
        .values("day")
        .annotate(total=Sum("total_cents"))
    }
    revenue_days = []
    max_revenue = max(revenue_by_date.values(), default=0)
    french_days = ("lun.", "mar.", "mer.", "jeu.", "ven.", "sam.", "dim.")
    for offset in range(7):
        day = week_start + timedelta(days=offset)
        value = revenue_by_date.get(day, 0)
        revenue_days.append({
            "date": day,
            "label": french_days[day.weekday()],
            "value": value,
            "height": max(5, int(value / max_revenue * 100)) if value and max_revenue else 0,
            "is_today": day == today,
        })

    context = {
        "today": today,
        "today_revenue": today_orders.aggregate(value=Sum("total_cents"))["value"] or 0,
        "today_order_count": today_orders.count(),
        "active_order_count": Order.objects.filter(status__in=[Order.Status.PENDING, Order.Status.PAID, Order.Status.PROCESSING, Order.Status.READY]).count() if can_orders else 0,
        "low_stock_count": low_stock.count() if can_stock else 0,
        "published_product_count": Product.objects.filter(status=Product.Status.PUBLISHED).count() if can_products else 0,
        "customer_count": Customer.objects.count() if can_customers else 0,
        "draft_invoice_count": Invoice.objects.filter(status=Invoice.Status.DRAFT).count() if can_billing else 0,
        "invoice_month_total": Invoice.objects.filter(status=Invoice.Status.ISSUED, issue_date__year=today.year, issue_date__month=today.month).aggregate(value=Sum("total_incl_tax_cents"))["value"] or 0 if can_billing else 0,
        "recent_invoices": Invoice.objects.select_related("order", "order__customer")[:5] if can_billing else [],
        "recent_orders": Order.objects.exclude(status__in=[Order.Status.CANCELLED, Order.Status.REFUNDED]).select_related("customer")[:6] if can_orders else [],
        "low_stock_items": low_stock[:6],
        "recent_movements": StockMovement.objects.select_related("stock_item__product", "actor")[:5] if can_stock else [],
        "revenue_days": revenue_days,
        "can_orders": can_orders,
        "can_stock": can_stock,
        "can_products": can_products,
        "can_customers": can_customers,
        "can_billing": can_billing,
    }
    return render(request, "backoffice/dashboard.html", context)


PRODUCT_SORTS = {"name": "name", "price": "price", "stock": "available_qty", "updated": "updated_at", "sku": "sku"}


def _sorted(queryset, request, allowed, default):
    """Apply ``?sort=field`` or ``?sort=-field`` when ``field`` is whitelisted in ``allowed``."""
    requested = request.GET.get("sort", "")
    key = requested.lstrip("-")
    if key in allowed:
        field = allowed[key]
        return queryset.order_by(f"-{field}" if requested.startswith("-") else field, "pk")
    return queryset.order_by(*default)


@user_passes_test(staff_with("catalog.view_product"))
def product_list(request):
    products = Product.objects.select_related("collection", "stock").annotate(
        available_qty=F("stock__quantity_on_hand") - F("stock__quantity_reserved"),
        gallery_count=Count("images", distinct=True),
    )
    query = request.GET.get("q", "").strip()
    status = request.GET.get("status", "")
    collection = request.GET.get("collection", "")
    if query:
        products = products.filter(Q(name__icontains=query) | Q(sku__icontains=query))
    if collection == "none":
        products = products.filter(collection__isnull=True)
    elif collection.isdigit():
        products = products.filter(collection_id=int(collection))
    status_counts = dict(products.values_list("status").annotate(total=Count("pk")).values_list("status", "total"))
    if status in dict(Product.Status.choices):
        products = products.filter(status=status)
    elif status == "low":
        products = products.filter(available_qty__lte=F("stock__alert_threshold"))
    products = _sorted(products, request, PRODUCT_SORTS, ("name",))
    page = Paginator(products, 25).get_page(request.GET.get("page"))
    return render(request, "backoffice/product_list.html", {
        "page_obj": page,
        "products": page.object_list,
        "query": query,
        "selected_status": status,
        "selected_collection": collection,
        "status_tabs": [(value, label, status_counts.get(value, 0)) for value, label in Product.Status.choices],
        "total_count": sum(status_counts.values()),
        "collections": Collection.objects.order_by("display_order", "name"),
        "can_add_product": request.user.has_perm("catalog.add_product"),
        "can_change_product": request.user.has_perm("catalog.change_product"),
        "can_import": request.user.has_perm("catalog.add_product") and request.user.has_perm("catalog.change_product"),
        "bulk_actions": PRODUCT_BULK_ACTIONS,
    })


PRODUCT_BULK_ACTIONS = {
    "publish": ("Publier", Product.Status.PUBLISHED),
    "unavailable": ("Marquer indisponibles", Product.Status.UNAVAILABLE),
    "draft": ("Passer en non publié", Product.Status.DRAFT),
    "archive": ("Archiver", Product.Status.ARCHIVED),
}


@user_passes_test(staff_with("catalog.change_product"))
@require_POST
def product_bulk(request):
    action = request.POST.get("action", "")
    ids = [int(pk) for pk in request.POST.getlist("selected") if pk.isdigit()]
    if action not in PRODUCT_BULK_ACTIONS or not ids:
        messages.error(request, "Choisis au moins un produit et une action.")
    else:
        label, status = PRODUCT_BULK_ACTIONS[action]
        updated = Product.objects.filter(pk__in=ids).exclude(status=status).update(status=status, updated_at=timezone.now())
        messages.success(request, f"{updated} produit{'s' if updated > 1 else ''} mis à jour : {label.lower()}.")
    return redirect(_safe_back(request, "backoffice:products"))


def _safe_back(request, fallback):
    """Return to the list the action was launched from, with its filters, when the address is local."""
    back = request.POST.get("next", "")
    if back and url_has_allowed_host_and_scheme(back, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        return back
    return reverse(fallback)


@user_passes_test(staff_with("catalog.add_product"))
def product_create(request):
    form = ProductForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            product = form.save(commit=False)
            product.slug = _unique_product_slug(product.name)
            product.save()
            stock, _ = StockItem.objects.get_or_create(product=product)
            stock.alert_threshold = form.cleaned_data["alert_threshold"]
            stock.save(update_fields=["alert_threshold", "updated_at"])
            initial_stock = form.cleaned_data.get("initial_stock") or 0
            if initial_stock:
                adjust_stock(product, initial_stock, StockMovement.Type.RECEIPT, "Stock initial à la création du produit", request.user)
        messages.success(request, f"{product.name} a été ajouté au catalogue. Tu peux maintenant ajouter ses photos.")
        return redirect("backoffice:product_update", pk=product.pk)
    return render(request, "backoffice/product_form.html", {"form": form, "is_new": True})


@user_passes_test(staff_with("catalog.change_product"))
def product_update(request, pk):
    product = get_object_or_404(Product.objects.select_related("stock", "collection"), pk=pk)
    form = ProductForm(request.POST or None, request.FILES or None, instance=product)
    form.fields.pop("initial_stock")
    if not request.POST:
        form.initial["alert_threshold"] = getattr(getattr(product, "stock", None), "alert_threshold", 3)
    gallery = ProductImageFormSet(request.POST or None, request.FILES or None, instance=product, prefix="gallery")
    upload = GalleryUploadForm(request.POST or None, request.FILES or None, prefix="upload")
    if request.method == "POST" and form.is_valid() and gallery.is_valid() and upload.is_valid():
        with transaction.atomic():
            product = form.save()
            gallery.save()
            next_order = (product.images.aggregate(top=Max("display_order"))["top"] or 0) + 1
            for offset, photo in enumerate(upload.cleaned_data["photos"]):
                ProductImage.objects.create(product=product, image=photo, display_order=next_order + offset, alt_text=product.name)
            stock, _ = StockItem.objects.get_or_create(product=product)
            stock.alert_threshold = form.cleaned_data["alert_threshold"]
            stock.save(update_fields=["alert_threshold", "updated_at"])
        messages.success(request, f"Les informations de {product.name} ont été enregistrées.")
        return redirect("backoffice:product_update", pk=product.pk)
    return render(request, "backoffice/product_form.html", {
        "form": form, "product": product, "is_new": False, "gallery": gallery, "upload": upload,
    })


@user_passes_test(staff_with("catalog.view_collection"))
def collection_list(request):
    form = CollectionForm(request.POST or None, request.FILES or None)
    can_add = request.user.is_superuser or request.user.has_perm("catalog.add_collection")
    if request.method == "POST" and can_add and form.is_valid():
        collection = form.save(commit=False)
        collection.slug = slugify(collection.name)
        if not collection.slug:
            form.add_error("name", "Choisis un nom qui permet de créer une adresse de collection.")
        elif Collection.objects.filter(slug=collection.slug).exists():
            form.add_error("name", "Une collection avec un nom très proche existe déjà.")
        else:
            collection.save()
            messages.success(request, f"La collection {collection.name} a été créée.")
            return redirect("backoffice:collections")
    collections = Collection.objects.annotate(product_count=Count("products")).order_by("display_order", "name")
    return render(request, "backoffice/collection_list.html", {
        "collections": collections,
        "form": form,
        "can_add": can_add,
    })


@user_passes_test(staff_with("catalog.change_collection"))
def collection_update(request, pk):
    collection = get_object_or_404(Collection, pk=pk)
    form = CollectionForm(request.POST or None, request.FILES or None, instance=collection)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, f"La collection {collection.name} a été mise à jour.")
        return redirect("backoffice:collections")
    return render(request, "backoffice/collection_form.html", {"collection": collection, "form": form})


@user_passes_test(staff_with("orders.view_deliveryzone"))
def delivery_zone_list(request):
    zones = DeliveryZone.objects.all()
    return render(request, "backoffice/delivery_zone_list.html", {
        "zones": zones,
        "can_add": request.user.is_superuser or request.user.has_perm("orders.add_deliveryzone"),
        "can_change": request.user.is_superuser or request.user.has_perm("orders.change_deliveryzone"),
    })


@user_passes_test(staff_with("orders.add_deliveryzone"))
def delivery_zone_create(request):
    form = DeliveryZoneForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        zone = form.save(commit=False)
        zone.fee_cents = int(form.cleaned_data["fee_euros"] * 100)
        zone.save()
        messages.success(request, f"La zone {zone.name} est disponible pour les commandes.")
        return redirect("backoffice:delivery_zones")
    return render(request, "backoffice/delivery_zone_form.html", {"form": form, "is_new": True})


@user_passes_test(staff_with("orders.change_deliveryzone"))
def delivery_zone_update(request, pk):
    zone = get_object_or_404(DeliveryZone, pk=pk)
    form = DeliveryZoneForm(request.POST or None, instance=zone)
    if request.method == "POST" and form.is_valid():
        zone = form.save(commit=False)
        zone.fee_cents = int(form.cleaned_data["fee_euros"] * 100)
        zone.save()
        messages.success(request, f"La zone {zone.name} a été mise à jour.")
        return redirect("backoffice:delivery_zones")
    return render(request, "backoffice/delivery_zone_form.html", {"form": form, "zone": zone, "is_new": False})


@user_passes_test(staff_with("inventory.view_stockitem"))
def stock_overview(request):
    return redirect("inventory:list")


@user_passes_test(staff_with("orders.view_order"))
def order_detail(request, number):
    order = get_object_or_404(
        Order.objects.select_related("customer", "delivery_zone", "created_by")
        .prefetch_related("items", "status_history__actor"),
        number=number,
    )
    can_change = request.user.is_superuser or request.user.has_perm("orders.change_order")
    status_choices = [(order.status, f"— {order.get_status_display()} —")] + [
        (value, label) for value, label in Order.Status.choices
        if value in ALLOWED_TRANSITIONS.get(order.status, set())
    ]
    status_form = OrderStatusForm(choices=status_choices, initial={"status": order.status})
    operations_form = OrderOperationsForm(instance=order)
    refund_form = OrderRefundForm()

    if request.method == "POST":
        if not can_change:
            raise PermissionDenied
        if request.POST.get("action") == "status":
            status_form = OrderStatusForm(request.POST, choices=status_choices)
            if status_form.is_valid():
                new_status = status_form.cleaned_data["status"]
                if new_status == order.status:
                    messages.info(request, "Le statut de la commande n'a pas changé.")
                else:
                    try:
                        transition_order(order, new_status, request.user, status_form.cleaned_data["note"])
                    except ValidationError as error:
                        status_form.add_error("status", error.messages[0] if error.messages else str(error))
                    else:
                        messages.success(request, "Le statut de la commande a été mis à jour.")
                        return redirect("backoffice:order_detail", number=order.number)
        elif request.POST.get("action") == "refund":
            refund_form = OrderRefundForm(request.POST)
            if refund_form.is_valid():
                try:
                    cancel_and_refund_order(order, request.user, refund_form.cleaned_data["reason"], restock=refund_form.cleaned_data["restock"])
                except ValidationError as error:
                    refund_form.add_error(None, error.messages[0] if error.messages else str(error))
                else:
                    messages.success(request, "La commande a été annulée et remboursée.")
                    return redirect("backoffice:order_detail", number=order.number)
        elif request.POST.get("action") == "operations":
            operations_form = OrderOperationsForm(request.POST, instance=order)
            if operations_form.is_valid():
                previous_tracking = order.tracking_reference
                order = operations_form.save()
                if order.tracking_reference and order.tracking_reference != previous_tracking:
                    from .notifications import notify_delivery_update
                    notify_delivery_update(order)
                messages.success(request, "Les informations de suivi ont été enregistrées.")
                return redirect("backoffice:order_detail", number=order.number)
        else:
            raise PermissionDenied

    invoice = getattr(order, "invoice", None)
    return render(request, "backoffice/order_detail.html", {
        "order": order,
        "status_form": status_form,
        "operations_form": operations_form,
        "refund_form": refund_form,
        "can_refund": can_change and order.status in REFUNDABLE_STATUSES,
        "refund_locked": can_change and order.status in {Order.Status.PROCESSING, Order.Status.READY},
        "can_change": can_change,
        "invoice": invoice,
        "can_view_invoice": request.user.is_superuser or request.user.has_perm("billing.view_invoice"),
        "can_create_invoice": request.user.is_superuser or request.user.has_perm("billing.add_invoice"),
    })


@user_passes_test(staff_with("orders.change_order"))
@require_POST
def order_update(request, number):
    order = get_object_or_404(Order, number=number)
    try:
        transition_order(order, request.POST.get("status", ""), request.user, request.POST.get("note", ""))
    except ValidationError as error:
        messages.error(request, error.messages[0] if error.messages else str(error))
    else:
        messages.success(request, f"Commande {order.number} : {order.get_status_display().lower()}.")
    back = request.POST.get("next", "")
    if back and url_has_allowed_host_and_scheme(back, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        return redirect(back)
    return redirect("backoffice:order_detail", number=order.number)


@user_passes_test(staff_with("orders.view_customer"))
def customer_detail(request, pk):
    customer = get_object_or_404(Customer.objects.select_related("user"), pk=pk)
    can_change = request.user.is_superuser or request.user.has_perm("orders.change_customer")
    form = CustomerForm(instance=customer)
    can_erase = request.user.is_superuser or request.user.has_perm("orders.delete_customer")
    if request.method == "POST" and request.POST.get("action") == "erase":
        if not can_erase:
            raise PermissionDenied
        try:
            erase_customer_profile(customer)
        except ValidationError as error:
            messages.error(request, error.messages[0])
        else:
            messages.success(request, "Les données personnelles du client ont été effacées. Les factures émises restent conservées.")
        return redirect("backoffice:customer_detail", pk=customer.pk)
    if request.method == "POST":
        if not can_change:
            raise PermissionDenied
        form = CustomerForm(request.POST, instance=customer)
        if form.is_valid():
            customer = form.save()
            messages.success(request, "Les coordonnées du client ont été mises à jour.")
            return redirect("backoffice:customer_detail", pk=customer.pk)

    orders = customer.orders.select_related("delivery_zone").prefetch_related("items")
    return render(request, "backoffice/customer_detail.html", {
        "customer": customer,
        "orders": orders,
        "order_count": orders.count(),
        "lifetime_value": orders.filter(status__in=Order.PAID_STATUSES).aggregate(value=Sum("total_cents"))["value"] or 0,
        "form": form,
        "can_change": can_change,
        "can_erase": can_erase and customer.full_name != ERASED_NAME,
    })


def _can_view_notifications(user):
    return user.is_authenticated and user.is_staff and (
        user.is_superuser
        or user.has_perm("orders.view_order")
        or user.has_perm("inventory.view_stockitem")
        or user.has_perm("billing.view_invoice")
    )


@user_passes_test(_can_view_notifications)
def notification_list(request):
    # Email-only recipients configured in WESKA_ADMIN_EMAILS do not share the
    # in-app inbox with every staff account.
    notification_query = Notification.objects.filter(
        audience=Notification.Audience.STAFF,
        recipient_user=request.user,
    )
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "read_all":
            notification_query.filter(read_at__isnull=True).update(read_at=timezone.now())
            messages.success(request, "Toutes les notifications ont été marquées comme lues.")
        elif action == "read":
            notification = get_object_or_404(notification_query, pk=request.POST.get("notification"))
            if notification.read_at is None:
                notification.read_at = timezone.now()
                notification.save(update_fields=["read_at"])
        elif action == "retry_email":
            notification = get_object_or_404(notification_query, pk=request.POST.get("notification"))
            if notification.email_error and notification.recipient_email:
                deliver_notification_email(notification.pk)
                notification.refresh_from_db()
                if notification.email_status == Notification.EmailStatus.SENT:
                    messages.success(request, "L'e-mail de notification a été envoyé.")
                else:
                    messages.error(request, "L'e-mail n'a pas pu être envoyé. Il pourra être relancé par la commande de reprise.")
        else:
            raise PermissionDenied
        return redirect("backoffice:notifications")

    unread_count = notification_query.filter(read_at__isnull=True).count()
    failed = Q(email_error__gt="") & ~Q(email_status=Notification.EmailStatus.SENT)
    view = request.GET.get("vue", "")
    kind = request.GET.get("type", "")
    shown = notification_query
    if kind in Notification.Kind.values:
        shown = shown.filter(kind=kind)
    tabs = [("", "Toutes", shown.count()), ("unread", "Non lues", shown.filter(read_at__isnull=True).count()), ("email_failed", "E-mail en échec", shown.filter(failed).count())]
    if view == "unread":
        shown = shown.filter(read_at__isnull=True)
    elif view == "email_failed":
        shown = shown.filter(failed)
    present = set(notification_query.values_list("kind", flat=True).distinct())
    page_obj = Paginator(shown.select_related("order"), 30).get_page(request.GET.get("page"))
    return render(request, "backoffice/notification_list.html", {
        "notifications": page_obj.object_list,
        "page_obj": page_obj,
        "unread_count": unread_count,
        "view_tabs": tabs,
        "selected_view": view,
        "selected_kind": kind,
        "kinds": [(value, label) for value, label in Notification.Kind.choices if value in present or value == kind],
    })
