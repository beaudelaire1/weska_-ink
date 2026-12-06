"""Sales screens of the management area: orders, preparation queue, exports, statistics, promo codes."""
import csv
import re
from datetime import datetime, time, timedelta

from django.contrib import messages
from django.contrib.auth.decorators import user_passes_test
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db.models import Avg, Count, F, Max, Q, Sum
from django.db.models.functions import TruncDate
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.views.decorators.http import require_POST

from core.permissions import staff_with
from orders.models import Customer, Order, OrderItem, PromoCode
from orders.services import ALLOWED_TRANSITIONS, transition_order

from .forms import PromoCodeForm
from .views import _safe_back, _sorted

ORDER_SORTS = {"number": "number", "date": "created_at", "total": "total_cents", "customer": "customer__full_name"}

# Bulk actions follow the normal order workflow: each order is moved through ``transition_order``.
ORDER_BULK_ACTIONS = {
    "processing": ("Passer en préparation", Order.Status.PROCESSING),
    "ready": ("Marquer prêtes à remettre", Order.Status.READY),
    "completed": ("Marquer terminées", Order.Status.COMPLETED),
}


def _local_day_start(day):
    return timezone.make_aware(datetime.combine(day, time.min))


def _date_range(request):
    """``?du=AAAA-MM-JJ&au=AAAA-MM-JJ`` as two local dates, either may be missing."""
    start = parse_date(request.GET.get("du", "") or "")
    end = parse_date(request.GET.get("au", "") or "")
    if start and end and end < start:
        start, end = end, start
    return start, end


def _filtered_orders(request):
    orders = Order.objects.select_related("customer")
    query = request.GET.get("q", "").strip()
    channel = request.GET.get("channel", "")
    status = request.GET.get("status", "")
    start, end = _date_range(request)
    if query:
        orders = orders.filter(
            Q(number__icontains=query)
            | Q(customer__full_name__icontains=query)
            | Q(customer__email__icontains=query)
            | Q(customer__phone__icontains=query)
        )
    if channel in dict(Order.Channel.choices):
        orders = orders.filter(channel=channel)
    if start:
        orders = orders.filter(created_at__gte=_local_day_start(start))
    if end:
        orders = orders.filter(created_at__lt=_local_day_start(end + timedelta(days=1)))
    status_counts = dict(orders.values_list("status").annotate(total=Count("pk")).values_list("status", "total"))
    if status == "to_prepare":
        orders = orders.filter(status__in=Order.PREPARATION_STATUSES)
    elif status in dict(Order.Status.choices):
        orders = orders.filter(status=status)
    filters = {"query": query, "channel": channel, "status": status, "start": start, "end": end}
    return _sorted(orders, request, ORDER_SORTS, ("-created_at",)), status_counts, filters


@user_passes_test(staff_with("orders.view_order"))
def order_list(request):
    orders, status_counts, filters = _filtered_orders(request)
    page = Paginator(orders.prefetch_related("items"), 25).get_page(request.GET.get("page"))
    to_prepare = sum(status_counts.get(value, 0) for value in Order.PREPARATION_STATUSES)
    tabs = [("", "Toutes", sum(status_counts.values())), ("to_prepare", "À préparer", to_prepare)]
    tabs += [(value, label, status_counts.get(value, 0)) for value, label in Order.Status.choices if value not in Order.PREPARATION_STATUSES]
    return render(request, "backoffice/order_list.html", {
        "orders": page.object_list,
        "page_obj": page,
        "filters": filters,
        "status_tabs": tabs,
        "channels": Order.Channel.choices,
        "bulk_actions": ORDER_BULK_ACTIONS,
        "can_change_order": request.user.has_perm("orders.change_order"),
        "export_query": request.GET.urlencode(),
    })


@user_passes_test(staff_with("orders.change_order"))
@require_POST
def order_bulk(request):
    action = request.POST.get("action", "")
    numbers = request.POST.getlist("selected")
    if action not in ORDER_BULK_ACTIONS or not numbers:
        messages.error(request, "Choisis au moins une commande et une action.")
        return redirect(_safe_back(request, "backoffice:orders"))
    label, target = ORDER_BULK_ACTIONS[action]
    moved, skipped = 0, []
    for order in Order.objects.filter(number__in=numbers):
        if target not in ALLOWED_TRANSITIONS.get(order.status, set()):
            skipped.append(order.number)
            continue
        try:
            transition_order(order, target, request.user, "Action groupée depuis la liste des commandes")
        except ValidationError:
            skipped.append(order.number)
        else:
            moved += 1
    if moved:
        messages.success(request, f"{moved} commande{'s' if moved > 1 else ''} mise{'s' if moved > 1 else ''} à jour : {label.lower()}.")
    if skipped:
        messages.warning(request, f"Non modifiée{'s' if len(skipped) > 1 else ''}, le statut actuel ne le permet pas : {', '.join(skipped)}.")
    return redirect(_safe_back(request, "backoffice:orders"))


# A cell starting with one of these is run as a formula by Excel or LibreOffice (CSV injection):
# a customer named "=HYPERLINK(...)" must stay plain text in the export.
FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


NUMBER = re.compile(r"-?\d+(?:[.,]\d+)?")


def spreadsheet_safe(value):
    if isinstance(value, str) and value.startswith(FORMULA_PREFIXES) and not NUMBER.fullmatch(value):
        return "'" + value
    return value


class _SafeCsvWriter:
    def __init__(self, writer):
        self._writer = writer

    def writerow(self, row):
        return self._writer.writerow([spreadsheet_safe(value) for value in row])


def _csv_response(filename):
    """CSV readable by Excel in French: UTF-8 with BOM and semicolon separator, formulas neutralised."""
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    response.write("\ufeff")
    return response, _SafeCsvWriter(csv.writer(response, delimiter=";"))


def euros(cents):
    return f"{(cents or 0) / 100:.2f}".replace(".", ",")


@user_passes_test(staff_with("orders.view_order"))
def order_export(request):
    orders, _, _ = _filtered_orders(request)
    response, writer = _csv_response(f"commandes-weska-ink-{timezone.localdate():%Y-%m-%d}.csv")
    writer.writerow([
        "Numéro", "Date", "Canal", "Statut", "Client", "E-mail", "Téléphone", "Remise", "Zone",
        "Articles (€)", "Réduction (€)", "Code promo", "Frais de remise (€)", "Total TTC (€)", "Moyen de paiement",
    ])
    for order in orders.iterator(chunk_size=500):
        customer = order.customer
        writer.writerow([
            order.number,
            timezone.localtime(order.created_at).strftime("%d/%m/%Y %H:%M"),
            order.get_channel_display(),
            order.get_status_display(),
            customer.full_name if customer else "",
            customer.email if customer else "",
            customer.phone if customer else "",
            order.get_fulfillment_display(),
            order.delivery_zone_name,
            euros(order.subtotal_cents),
            euros(order.discount_cents),
            order.promo_code_label,
            euros(order.shipping_cents),
            euros(order.total_cents),
            order.payment_method_label,
        ])
    return response


CUSTOMER_SORTS = {"name": "full_name", "orders": "order_count", "value": "lifetime_value", "since": "created_at", "last": "last_order_at"}
# Segments shown as tabs; each one is a filter on the paid-order count or the creation date.
CUSTOMER_SEGMENTS = {
    "loyal": "Fidèles",
    "once": "Un achat",
    "none": "Sans achat",
    "new": "Nouveaux (30 jours)",
}
CUSTOMER_ACCOUNTS = {"account": "Avec compte client", "guest": "Sans compte (invité)"}
CUSTOMER_NEWS = {"yes": "Accepte les nouveautés", "no": "Refuse les nouveautés"}
CUSTOMER_FULFILLMENTS = {"PICKUP": "Préfère le retrait", "DELIVERY": "Préfère la livraison"}


def _segment_filter(segment, now):
    return {
        "loyal": Q(order_count__gte=2),
        "once": Q(order_count=1),
        "none": Q(order_count=0),
        "new": Q(created_at__gte=now - timedelta(days=30)),
    }[segment]


def _filtered_customers(request):
    """Customers matching the list filters, with their paid orders counted the same way everywhere."""
    paid = Q(orders__status__in=Order.PAID_STATUSES)
    customers = Customer.objects.annotate(
        order_count=Count("orders", filter=paid, distinct=True),
        lifetime_value=Sum("orders__total_cents", filter=paid),
        last_order_at=Max("orders__created_at", filter=paid),
    )
    query = request.GET.get("q", "").strip()
    account = request.GET.get("compte", "")
    news = request.GET.get("nouveautes", "")
    fulfillment = request.GET.get("remise", "")
    segment = request.GET.get("segment", "")
    start, end = _date_range(request)
    if query:
        customers = customers.filter(Q(full_name__icontains=query) | Q(email__icontains=query) | Q(phone__icontains=query))
    if account == "account":
        customers = customers.filter(user__isnull=False)
    elif account == "guest":
        customers = customers.filter(user__isnull=True)
    if news in CUSTOMER_NEWS:
        customers = customers.filter(marketing_opt_in=news == "yes")
    if fulfillment in CUSTOMER_FULFILLMENTS:
        customers = customers.filter(preferred_fulfillment=fulfillment)
    if start:
        customers = customers.filter(created_at__gte=_local_day_start(start))
    if end:
        customers = customers.filter(created_at__lt=_local_day_start(end + timedelta(days=1)))
    now = timezone.now()
    counts = {key: customers.filter(_segment_filter(key, now)).count() for key in CUSTOMER_SEGMENTS}
    counts[""] = customers.count()
    if segment in CUSTOMER_SEGMENTS:
        customers = customers.filter(_segment_filter(segment, now))
    filters = {"query": query, "account": account, "news": news, "fulfillment": fulfillment, "segment": segment, "start": start, "end": end}
    return customers, counts, filters


@user_passes_test(staff_with("orders.view_customer"))
def customer_list(request):
    customers, counts, filters = _filtered_customers(request)
    page = Paginator(_sorted(customers, request, CUSTOMER_SORTS, ("-created_at",)), 25).get_page(request.GET.get("page"))
    keep = request.GET.copy()
    for key in ("segment", "page"):
        keep.pop(key, None)
    return render(request, "backoffice/customer_list.html", {
        "customers": page.object_list,
        "page_obj": page,
        "filters": filters,
        "has_filters": any(value for key, value in filters.items() if key != "segment"),
        "segment_tabs": [("", "Tous", counts[""])] + [(key, label, counts[key]) for key, label in CUSTOMER_SEGMENTS.items()],
        "tab_query": keep.urlencode(),
        "accounts": CUSTOMER_ACCOUNTS,
        "news_choices": CUSTOMER_NEWS,
        "fulfillments": CUSTOMER_FULFILLMENTS,
        "export_query": request.GET.urlencode(),
    })


@user_passes_test(staff_with("orders.view_customer"))
def customer_export(request):
    customers, _, _ = _filtered_customers(request)
    response, writer = _csv_response(f"clients-weska-ink-{timezone.localdate():%Y-%m-%d}.csv")
    writer.writerow(["Nom", "E-mail", "Téléphone", "Compte client", "Nouveautés", "Client depuis", "Dernière commande payée", "Commandes payées", "Total dépensé (€)"])
    for customer in customers.order_by("full_name").iterator(chunk_size=500):
        writer.writerow([
            customer.full_name,
            customer.email,
            customer.phone,
            "Oui" if customer.user_id else "Non",
            "Oui" if customer.marketing_opt_in else "Non",
            timezone.localtime(customer.created_at).strftime("%d/%m/%Y"),
            timezone.localtime(customer.last_order_at).strftime("%d/%m/%Y") if customer.last_order_at else "",
            customer.order_count,
            euros(customer.lifetime_value),
        ])
    return response


@user_passes_test(staff_with("orders.view_order"))
def preparation(request):
    """Paid orders still to hand over, grouped by step, oldest first."""
    orders = (
        Order.objects.filter(status__in=[*Order.PREPARATION_STATUSES, Order.Status.READY])
        .select_related("customer", "delivery_zone")
        .prefetch_related("items")
        .order_by("created_at")
    )
    columns = [
        (Order.Status.PAID, "À préparer", "Payées, rien n'a encore été préparé.", Order.Status.PROCESSING, "Commencer"),
        (Order.Status.PROCESSING, "En préparation", "Articles en cours de préparation.", Order.Status.READY, "Prête"),
        (Order.Status.READY, "Prêtes à remettre", "En attente du retrait ou de la livraison.", Order.Status.COMPLETED, "Remise au client"),
    ]
    grouped = {status: [] for status, *_ in columns}
    for order in orders:
        grouped[order.status].append(order)
    return render(request, "backoffice/preparation.html", {
        "columns": [
            {"status": status, "title": title, "hint": hint, "next_status": next_status, "next_label": next_label, "orders": grouped[status]}
            for status, title, hint, next_status, next_label in columns
        ],
        "can_change_order": request.user.has_perm("orders.change_order"),
        "total": len(orders),
    })


@user_passes_test(staff_with("orders.view_order"))
def packing_slip(request, number):
    order = get_object_or_404(Order.objects.select_related("customer", "delivery_zone").prefetch_related("items"), number=number)
    return render(request, "backoffice/packing_slip.html", {
        "order": order,
        "item_count": sum(item.quantity for item in order.items.all()),
    })


STAT_PERIODS = {"7": "7 derniers jours", "30": "30 derniers jours", "90": "3 derniers mois", "365": "12 derniers mois"}


@user_passes_test(staff_with("orders.view_order"))
def statistics(request):
    period = request.GET.get("periode", "30")
    if period not in STAT_PERIODS:
        period = "30"
    days = int(period)
    today = timezone.localdate()
    start_day = today - timedelta(days=days - 1)
    start = _local_day_start(start_day)
    previous_start = _local_day_start(start_day - timedelta(days=days))

    paid = Order.objects.filter(status__in=Order.PAID_STATUSES)
    current = paid.filter(created_at__gte=start)
    previous = paid.filter(created_at__gte=previous_start, created_at__lt=start)
    summary = current.aggregate(revenue=Sum("total_cents"), count=Count("pk"), basket=Avg("total_cents"), discount=Sum("discount_cents"))
    previous_revenue = previous.aggregate(value=Sum("total_cents"))["value"] or 0
    revenue = summary["revenue"] or 0
    trend = round((revenue - previous_revenue) / previous_revenue * 100) if previous_revenue else None

    # Daily series, or weekly beyond three months so the chart stays readable.
    by_day = {
        row["day"]: (row["total"] or 0, row["count"])
        for row in current.annotate(day=TruncDate("created_at", tzinfo=timezone.get_current_timezone()))
        .values("day").annotate(total=Sum("total_cents"), count=Count("pk"))
    }
    step = 7 if days > 90 else 1
    buckets = []
    cursor = start_day
    while cursor <= today:
        span = [cursor + timedelta(days=offset) for offset in range(step) if cursor + timedelta(days=offset) <= today]
        buckets.append({
            "start": cursor,
            "end": span[-1],
            "value": sum(by_day.get(day, (0, 0))[0] for day in span),
            "count": sum(by_day.get(day, (0, 0))[1] for day in span),
        })
        cursor += timedelta(days=step)
    peak = max((bucket["value"] for bucket in buckets), default=0)
    for bucket in buckets:
        bucket["height"] = max(3, round(bucket["value"] / peak * 100)) if bucket["value"] and peak else 0

    channels = [
        {"label": label, "revenue": row["revenue"] or 0, "count": row["count"]}
        for value, label in Order.Channel.choices
        for row in [current.filter(channel=value).aggregate(revenue=Sum("total_cents"), count=Count("pk"))]
    ]
    for channel in channels:
        channel["share"] = round(channel["revenue"] / revenue * 100) if revenue else 0

    top_products = (
        OrderItem.objects.filter(order__in=current)
        .values("product_name", "sku")
        .annotate(units=Sum("quantity"), revenue=Sum(F("quantity") * F("unit_price_cents")))
        .order_by("-units", "-revenue")[:10]
    )
    # No VAT applies in French Guiana, so TTC prices are also the net prices the margin is computed on.
    line_sales = F("quantity") * F("unit_price_cents")
    sold_items = OrderItem.objects.filter(order__in=current)
    all_sales = sold_items.aggregate(value=Sum(line_sales))["value"] or 0
    costed = sold_items.filter(unit_cost_cents__isnull=False).aggregate(sales=Sum(line_sales), cost=Sum(F("quantity") * F("unit_cost_cents")))
    costed_sales = costed["sales"] or 0
    margin = {
        "amount": costed_sales - (costed["cost"] or 0),
        "rate": round((costed_sales - (costed["cost"] or 0)) / costed_sales * 100) if costed_sales else None,
        "coverage": round(costed_sales / all_sales * 100) if all_sales else 0,
    }
    promo_usage = (
        current.exclude(promo_code_label="")
        .values("promo_code_label")
        .annotate(count=Count("pk"), discount=Sum("discount_cents"))
        .order_by("-count")[:5]
    )
    return render(request, "backoffice/statistics.html", {
        "periods": STAT_PERIODS,
        "period": period,
        "period_label": STAT_PERIODS[period],
        "start_day": start_day,
        "today": today,
        "revenue": revenue,
        "order_count": summary["count"] or 0,
        "average_basket": round(summary["basket"] or 0),
        "discount_total": summary["discount"] or 0,
        "trend": trend,
        "buckets": buckets,
        "bucket_step": step,
        "channels": channels,
        "top_products": top_products,
        "margin": margin,
        "promo_usage": promo_usage,
        "new_customers": Customer.objects.filter(created_at__gte=start).count(),
    })


PROMO_STATES = {
    "active": ("Actif", "ready"),
    "scheduled": ("Programmé", "info"),
    "expired": ("Expiré", "muted"),
    "exhausted": ("Épuisé", "attention"),
    "inactive": ("Désactivé", "muted"),
}


@user_passes_test(staff_with("orders.view_promocode"))
def promotion_list(request):
    now = timezone.now()
    promos = list(PromoCode.objects.annotate(
        uses=Count("orders", filter=~Q(orders__status__in=[Order.Status.CANCELLED, Order.Status.REFUNDED])),
        discount_total=Sum("orders__discount_cents", filter=Q(orders__status__in=Order.PAID_STATUSES)),
    ).order_by("-is_active", "-created_at"))
    query = request.GET.get("q", "").strip()
    if query:
        needle = query.casefold()
        promos = [promo for promo in promos if needle in promo.code.casefold() or needle in promo.description.casefold()]
    counts = {key: 0 for key in PROMO_STATES}
    for promo in promos:
        promo.state_key = promo.state(now)
        promo.state_label, promo.state_tone = PROMO_STATES[promo.state_key]
        counts[promo.state_key] += 1
    selected = request.GET.get("etat", "")
    tabs = [("", "Tous", len(promos))] + [(key, label, counts[key]) for key, (label, _) in PROMO_STATES.items()]
    if selected in PROMO_STATES:
        promos = [promo for promo in promos if promo.state_key == selected]
    return render(request, "backoffice/promotion_list.html", {
        "promos": promos,
        "query": query,
        "selected_state": selected,
        "state_tabs": tabs,
        "can_add": request.user.has_perm("orders.add_promocode"),
        "can_change": request.user.has_perm("orders.change_promocode"),
    })


@user_passes_test(staff_with("orders.add_promocode"))
def promotion_create(request):
    form = PromoCodeForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        promo = form.save()
        messages.success(request, f"Le code {promo.code} est créé.")
        return redirect("backoffice:promotions")
    return render(request, "backoffice/promotion_form.html", {"form": form, "is_new": True})


@user_passes_test(staff_with("orders.change_promocode"))
def promotion_update(request, pk):
    promo = get_object_or_404(PromoCode, pk=pk)
    form = PromoCodeForm(request.POST or None, instance=promo)
    if request.method == "POST" and form.is_valid():
        promo = form.save()
        messages.success(request, f"Le code {promo.code} a été mis à jour.")
        return redirect("backoffice:promotions")
    return render(request, "backoffice/promotion_form.html", {
        "form": form,
        "promo": promo,
        "is_new": False,
        "recent_orders": promo.orders.select_related("customer").order_by("-created_at")[:8],
    })
