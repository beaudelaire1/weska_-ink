"""Signed-in customer area: dashboard, orders, addresses, profile and security, preferences, data."""
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import logout, update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.core import signing
from django.core.exceptions import ValidationError
from django.core.mail import EmailMultiAlternatives, send_mail
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Prefetch, Q, Sum
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from backoffice.models import Notification
from billing.models import Invoice
from catalog.models import Product
from orders.cart import MAX_LINE_QUANTITY, Cart
from orders.models import Customer, CustomerAddress, Order, OrderItem

from .forms import AccountDeletionForm, AddressForm, CustomerPasswordChangeForm, EmailChangeForm, PreferencesForm, ProfileForm
from .privacy import OPEN_STATUSES, erase_customer_account

account_required = login_required(login_url="customer_portal:login")
EMAIL_CHANGE_SALT = "weska-ink.customer-email-change"
EMAIL_CHANGE_MAX_AGE = 60 * 60 * 24

ORDER_FILTERS = {
    "en-cours": ("En cours", Q(status__in=OPEN_STATUSES)),
    "terminees": ("Terminées", Q(status=Order.Status.COMPLETED)),
    "annulees": ("Annulées", Q(status__in=[Order.Status.CANCELLED, Order.Status.REFUNDED])),
}


# --------------------------------------------------------------------------
# Shared helpers
# --------------------------------------------------------------------------
def _customer(request):
    """The profile behind the signed-in account; created on first need (e.g. an account verified before profiles existed)."""
    customer = Customer.objects.filter(user=request.user).order_by("pk").first()
    if customer is None:
        customer = Customer.objects.create(user=request.user, full_name=request.user.get_full_name() or request.user.email or request.user.get_username(), email=request.user.email)
    return customer


def _orders(request):
    return Order.objects.filter(customer__user=request.user)


def _render(request, template, active, context=None):
    unread = Notification.objects.filter(audience=Notification.Audience.CUSTOMER, recipient_user=request.user, read_at__isnull=True).count()
    return render(request, template, {"account_active": active, "account_unread": unread, **(context or {})})


def order_steps(order):
    """Visual progress of an order: list of {label, state, date}; empty for cancelled or refunded orders."""
    if order.status in (Order.Status.CANCELLED, Order.Status.REFUNDED):
        return []
    delivery = order.fulfillment == Order.Fulfillment.DELIVERY
    plan = [
        (Order.Status.PAID, "Confirmée"),
        (Order.Status.PROCESSING, "En préparation"),
        (Order.Status.READY, "Prête à livrer" if delivery else "Prête à retirer"),
        (Order.Status.COMPLETED, "Livrée" if delivery else "Retirée"),
    ]
    dates = {}
    for event in order.status_history.all():
        dates[event.new_status] = event.created_at
    statuses = [status for status, _ in plan]
    current = statuses.index(order.status) if order.status in statuses else -1
    steps = []
    for index, (status, label) in enumerate(plan):
        state = "done" if index < current or (index == current and status == Order.Status.COMPLETED) else "current" if index == current else "upcoming"
        date = dates.get(status) or (order.created_at if status == Order.Status.PAID and current >= 0 else None)
        steps.append({"label": label, "state": state, "date": date if state != "upcoming" else None})
    return steps


def _order_queryset():
    items = OrderItem.objects.select_related("product").order_by("pk")
    return Order.objects.select_related("customer").prefetch_related(Prefetch("items", queryset=items), "status_history")


# --------------------------------------------------------------------------
# Dashboard and orders
# --------------------------------------------------------------------------
def account_home(request):
    if not request.user.is_authenticated:
        return redirect("customer_portal:login")
    return dashboard(request)


@account_required
def dashboard(request):
    customer = _customer(request)
    orders = _orders(request)
    current = _order_queryset().filter(customer__user=request.user, status__in=OPEN_STATUSES).order_by("-created_at").first()
    recent = list(_order_queryset().filter(customer__user=request.user).exclude(pk=getattr(current, "pk", None)).order_by("-created_at")[:3])
    totals = orders.filter(status__in=Order.PAID_STATUSES).aggregate(count=Count("pk"), spent=Sum("total_cents"))
    notifications = Notification.objects.filter(audience=Notification.Audience.CUSTOMER, recipient_user=request.user).order_by("-created_at")[:3]
    return _render(request, "customer_portal/dashboard.html", "home", {
        "customer": customer,
        "current_order": current,
        "current_steps": order_steps(current) if current else [],
        "recent_orders": recent,
        "order_count": totals["count"] or 0,
        "open_count": orders.filter(status__in=OPEN_STATUSES).count(),
        "default_address": customer.addresses.filter(is_default=True).first(),
        "address_count": customer.addresses.count(),
        "notifications": notifications,
        "member_since": request.user.date_joined,
    })


@account_required
def order_list(request):
    active = request.GET.get("filtre", "")
    base = _orders(request)
    orders = _order_queryset().filter(customer__user=request.user).order_by("-created_at")
    if active in ORDER_FILTERS:
        orders = orders.filter(ORDER_FILTERS[active][1])
    else:
        active = ""
    page_obj = Paginator(orders, 10).get_page(request.GET.get("page"))
    for order in page_obj.object_list:
        order.steps = order_steps(order)
    tabs = [("", "Toutes", base.count())] + [(key, label, base.filter(query).count()) for key, (label, query) in ORDER_FILTERS.items()]
    return _render(request, "customer_portal/order_list.html", "orders", {"orders": page_obj.object_list, "page_obj": page_obj, "tabs": tabs, "active_filter": active})


@account_required
def order_detail(request, number):
    order = get_object_or_404(_order_queryset(), number=number, customer__user=request.user)
    invoice = Invoice.objects.filter(order=order, status=Invoice.Status.ISSUED).prefetch_related("credit_notes").first()
    reorderable = [item for item in order.items.all() if item.product_id and item.product.status == Product.Status.PUBLISHED]
    return _render(request, "customer_portal/order_detail.html", "orders", {
        "order": order,
        "steps": order_steps(order),
        "history": sorted(order.status_history.all(), key=lambda event: event.created_at, reverse=True),
        "invoice": invoice,
        "can_reorder": bool(reorderable),
    })


@account_required
@require_POST
def order_reorder(request, number):
    order = get_object_or_404(Order.objects.prefetch_related("items__product__stock"), number=number, customer__user=request.user)
    cart = Cart(request)
    added, missing = 0, []
    for item in order.items.all():
        product = item.product
        if product is None or product.status != Product.Status.PUBLISHED:
            missing.append(item.product_name)
            continue
        count = cart.add(product, min(item.quantity, MAX_LINE_QUANTITY))
        added += count
        if count < item.quantity:
            missing.append(item.product_name)
    if added:
        messages.success(request, f"{added} article{'s' if added > 1 else ''} de la commande {order.number} ajouté{'s' if added > 1 else ''} au panier.")
    if missing:
        messages.warning(request, "Pas assez de stock ou plus disponible : " + ", ".join(dict.fromkeys(missing)) + ".")
    return redirect("orders:cart" if added else "customer_portal:order_detail", **({} if added else {"number": order.number}))


@account_required
def notification_list(request):
    notification_query = Notification.objects.filter(audience=Notification.Audience.CUSTOMER, recipient_user=request.user)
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
        else:
            raise Http404
        return redirect("customer_portal:notifications")
    page_obj = Paginator(notification_query.select_related("order").order_by("-created_at"), 20).get_page(request.GET.get("page"))
    return _render(request, "customer_portal/notification_list.html", "notifications", {
        "notifications": page_obj.object_list,
        "page_obj": page_obj,
        "unread_count": notification_query.filter(read_at__isnull=True).count(),
    })


# --------------------------------------------------------------------------
# Addresses
# --------------------------------------------------------------------------
@account_required
def address_list(request):
    customer = _customer(request)
    return _render(request, "customer_portal/address_list.html", "addresses", {
        "addresses": customer.addresses.select_related("delivery_zone"),
        "can_add": customer.addresses.count() < CustomerAddress.MAX_PER_CUSTOMER,
        "max_addresses": CustomerAddress.MAX_PER_CUSTOMER,
    })


def _save_address(form, customer):
    with transaction.atomic():
        address = form.save(commit=False)
        address.customer = customer
        first = not customer.addresses.exclude(pk=address.pk).exists()
        if address.is_default or first:
            customer.addresses.exclude(pk=address.pk).filter(is_default=True).update(is_default=False)
            address.is_default = True
        address.save()
    return address


@account_required
def address_form(request, pk=None):
    customer = _customer(request)
    address = get_object_or_404(CustomerAddress, pk=pk, customer=customer) if pk else None
    if address is None and customer.addresses.count() >= CustomerAddress.MAX_PER_CUSTOMER:
        messages.warning(request, f"Tu as déjà {CustomerAddress.MAX_PER_CUSTOMER} adresses : modifie ou supprime-en une.")
        return redirect("customer_portal:addresses")
    initial = {} if address else {"recipient_name": customer.full_name, "phone": customer.phone}
    form = AddressForm(request.POST or None, instance=address, initial=initial)
    if request.method == "POST" and form.is_valid():
        saved = _save_address(form, customer)
        messages.success(request, f"L'adresse « {saved.label} » est enregistrée.")
        return redirect("customer_portal:addresses")
    return _render(request, "customer_portal/address_form.html", "addresses", {"form": form, "address": address})


@account_required
@require_POST
def address_default(request, pk):
    customer = _customer(request)
    address = get_object_or_404(CustomerAddress, pk=pk, customer=customer)
    with transaction.atomic():
        customer.addresses.filter(is_default=True).update(is_default=False)
        address.is_default = True
        address.save(update_fields=["is_default", "updated_at"])
    messages.success(request, f"« {address.label} » est maintenant ton adresse par défaut.")
    return redirect("customer_portal:addresses")


@account_required
@require_POST
def address_delete(request, pk):
    customer = _customer(request)
    address = get_object_or_404(CustomerAddress, pk=pk, customer=customer)
    with transaction.atomic():
        was_default = address.is_default
        address.delete()
        if was_default:
            successor = customer.addresses.order_by("-updated_at").first()
            if successor:
                successor.is_default = True
                successor.save(update_fields=["is_default"])
    messages.success(request, f"L'adresse « {address.label} » a été supprimée.")
    return redirect("customer_portal:addresses")


# --------------------------------------------------------------------------
# Profile and security
# --------------------------------------------------------------------------
@account_required
def profile(request):
    customer = _customer(request)
    action = request.POST.get("action") if request.method == "POST" else None
    profile_form = ProfileForm(request.POST if action == "profile" else None, instance=customer, prefix="profile")
    email_form = EmailChangeForm(request.user, request.POST if action == "email" else None, prefix="email")
    password_form = CustomerPasswordChangeForm(request.user, request.POST if action == "password" else None, prefix="password")
    if action == "profile" and profile_form.is_valid():
        profile_form.save()
        request.user.first_name = customer.full_name.split(" ")[0][:150]
        request.user.save(update_fields=["first_name"])
        messages.success(request, "Ton profil est à jour.")
        return redirect("customer_portal:profile")
    if action == "email" and email_form.is_valid():
        _send_email_change(request, email_form.cleaned_data["email"])
        messages.success(request, f"Un lien de confirmation a été envoyé à {email_form.cleaned_data['email']}. Ton adresse changera dès que tu l'auras ouvert.")
        return redirect("customer_portal:profile")
    if action == "password" and password_form.is_valid():
        user = password_form.save()
        update_session_auth_hash(request, user)
        _send_security_notice(user, "Ton mot de passe a été modifié", "Le mot de passe de ton espace client WESKA INK vient d'être modifié. Si ce n'est pas toi, réinitialise-le tout de suite depuis la page de connexion et écris-nous.")
        messages.success(request, "Ton mot de passe a été modifié.")
        return redirect("customer_portal:profile")
    return _render(request, "customer_portal/profile.html", "profile", {
        "customer": customer,
        "profile_form": profile_form,
        "email_form": email_form,
        "password_form": password_form,
        "open_panel": action,
    })


def _send_email_change(request, new_email):
    token = signing.dumps({"user": request.user.pk, "email": new_email}, salt=EMAIL_CHANGE_SALT)
    url = request.build_absolute_uri(reverse("customer_portal:email_confirm", kwargs={"token": token}))
    context = {"user": request.user, "confirm_url": url, "new_email": new_email}
    email = EmailMultiAlternatives(
        subject="Confirme ta nouvelle adresse e-mail · WESKA INK",
        body=render_to_string("emails/email_change.txt", context),
        from_email=settings.DEFAULT_FROM_EMAIL,
        to=[new_email],
    )
    email.encoding = "utf-8"
    email.attach_alternative(render_to_string("emails/email_change.html", context), "text/html")
    email.send(fail_silently=True)


def _send_security_notice(user, subject, body):
    if user.email:
        send_mail(f"{subject} · WESKA INK", f"{body}\n\nWESKA INK · Change de style, pas de peau.", settings.DEFAULT_FROM_EMAIL, [user.email], fail_silently=True)


def email_confirm(request, token):
    try:
        data = signing.loads(token, salt=EMAIL_CHANGE_SALT, max_age=EMAIL_CHANGE_MAX_AGE)
    except signing.SignatureExpired:
        messages.error(request, "Ce lien a expiré. Refais la demande depuis ton profil.")
        return redirect("customer_portal:profile")
    except signing.BadSignature:
        raise Http404
    from django.contrib.auth import get_user_model

    User = get_user_model()
    user = get_object_or_404(User, pk=data.get("user"), is_active=True, is_staff=False, is_superuser=False)
    new_email = data.get("email", "")
    if User.objects.filter(email__iexact=new_email).exclude(pk=user.pk).exists():
        messages.error(request, "Cette adresse est désormais utilisée par un autre compte.")
        return redirect("customer_portal:profile")
    old_email = user.email
    if old_email.lower() != new_email.lower():
        with transaction.atomic():
            user.email = new_email
            user.save(update_fields=["email"])
            Customer.objects.filter(user=user).update(email=new_email)
        if old_email:
            send_mail(
                "Ton adresse e-mail a été modifiée · WESKA INK",
                f"L'adresse de ton espace client WESKA INK est maintenant {new_email}. Si ce n'est pas toi, écris-nous tout de suite.\n\nWESKA INK · Change de style, pas de peau.",
                settings.DEFAULT_FROM_EMAIL, [old_email], fail_silently=True,
            )
    messages.success(request, f"C'est fait : ton adresse est maintenant {new_email}.")
    return redirect("customer_portal:profile" if request.user.is_authenticated else "customer_portal:login")


# --------------------------------------------------------------------------
# Preferences and personal data
# --------------------------------------------------------------------------
@account_required
def preferences(request):
    customer = _customer(request)
    was_opted_in = customer.marketing_opt_in
    form = PreferencesForm(request.POST or None, instance=customer)
    if request.method == "POST" and form.is_valid():
        customer = form.save(commit=False)
        if customer.marketing_opt_in and not was_opted_in:
            customer.marketing_opt_in_at = timezone.now()
        elif not customer.marketing_opt_in:
            customer.marketing_opt_in_at = None
        customer.save(update_fields=["preferred_fulfillment", "marketing_opt_in", "marketing_opt_in_at"])
        messages.success(request, "Tes préférences sont enregistrées.")
        return redirect("customer_portal:preferences")
    return _render(request, "customer_portal/preferences.html", "preferences", {"form": form, "customer": customer})


@account_required
def privacy(request):
    form = AccountDeletionForm(request.user, request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            erase_customer_account(request.user)
        except ValidationError as error:
            form.add_error(None, error.messages[0])
        else:
            logout(request)
            messages.success(request, "Ton compte et tes données personnelles ont été supprimés. Les factures émises sont conservées anonymement le temps imposé par la loi.")
            return redirect("home")
    has_open_order = _orders(request).filter(status__in=OPEN_STATUSES).exists()
    return _render(request, "customer_portal/privacy.html", "privacy", {"form": form, "has_open_order": has_open_order, "open_panel": request.method == "POST"})
