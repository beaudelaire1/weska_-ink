import logging

from django.conf import settings
from django.db import connection, transaction
from django.db.models import Count, Min, Q
from django.http import HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.crypto import constant_time_compare
from django.views.decorators.cache import never_cache

from catalog.models import Collection, Product
from orders.models import DeliveryZone

from . import seo
from .forms import ContactForm
from .models import ContactMessage
from .templatetags.assets import asset_url

logger = logging.getLogger(__name__)


HOME_PRODUCT_COUNT = 8


def home(request):
    """Storefront home: real catalogue data and practical information, nothing invented."""
    published = Product.objects.filter(status=Product.Status.PUBLISHED)
    products = list(
        published.filter(Q(collection__isnull=True) | Q(collection__is_active=True))
        .select_related("collection", "stock")
        .order_by("-is_featured", "-created_at")[:HOME_PRODUCT_COUNT]
    )
    collections = list(
        Collection.objects.filter(is_active=True)
        .annotate(product_count=Count("products", filter=Q(products__status=Product.Status.PUBLISHED)))
        .filter(product_count__gt=0)[:3]
    )
    for collection in collections:
        # Without a cover, show a real product photo of the collection rather than a stock picture.
        collection.preview = collection.cover or next(
            (p.image for p in published.filter(collection=collection).exclude(image="").order_by("-is_featured")[:1]), None
        )
    price_from = published.aggregate(value=Min("price"))["value"]
    zones = list(DeliveryZone.objects.filter(is_active=True).order_by("display_order", "name"))
    return render(request, "core/home.html", {
        # The intro shows real products, those with a photo first; never a stock or invented picture.
        "hero_products": sorted(products, key=lambda product: not product.image)[:3],
        "products": products,
        "product_total": published.count(),
        "price_from_cents": int(price_from * 100) if price_from is not None else None,
        "collections": collections,
        "delivery_zones": zones,
        "card_payment": bool(settings.STRIPE_SECRET_KEY),
        "structured_data": [seo.organization(), seo.website()],
    })


def about(request):
    return render(request, "core/about.html")


def contact(request):
    # ?sujet=commande (lien depuis une commande, la FAQ…) présélectionne le sujet.
    initial = {"subject": request.GET.get("sujet")} if request.GET.get("sujet") in dict(ContactForm.SUBJECTS) else {}
    form = ContactForm(request.POST or None, initial=initial)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        if data["website"]:
            request.session["contact_sent"] = {"first_name": data["full_name"].split()[0], "email": data["email"], "subject": data["subject_label"]}
            return redirect("contact")

        # Le message est d'abord enregistré : il reste dans la gestion même si la messagerie est
        # indisponible. L'e-mail à l'équipe part ensuite par la file de notifications (relances
        # automatiques), donc le visiteur n'attend jamais le serveur de messagerie.
        from backoffice.notifications import notify_contact_message

        with transaction.atomic():
            contact = ContactMessage.objects.create(
                full_name=data["full_name"], email=data["email"], phone=data.get("phone", ""),
                subject=data["subject"], subject_label=data["subject_label"], message=data["message"],
            )
            notify_contact_message(contact)
        # Confirmation affichée dans le panneau du formulaire (motif Post/Redirect/Get), lue une seule fois.
        request.session["contact_sent"] = {"first_name": data["full_name"].split()[0], "email": data["email"], "subject": data["subject_label"]}
        return redirect("contact")
    sent = request.session.pop("contact_sent", None) if request.method == "GET" else None
    return render(request, "core/contact.html", {"form": form, "sent": sent})


def faq(request):
    from .models import FaqEntry

    zones = DeliveryZone.objects.filter(is_active=True).order_by("display_order", "name")
    return render(request, "core/faq.html", {
        "delivery_zones": zones,
        "extra_questions": FaqEntry.objects.filter(is_published=True),
    })


def legal(request):
    return render(request, "core/legal.html")


def robots(request):
    lines = [
        "User-agent: *",
        "Disallow: /gestion/",
        "Disallow: /gestion-technique/",
        "Disallow: /equipe/",
        "Disallow: /mon-compte/",
        "Disallow: /commande/",
        "Allow: /",
        f"Sitemap: {request.build_absolute_uri(reverse('sitemap'))}",
    ]
    return HttpResponse("\n".join(lines) + "\n", content_type="text/plain")


def web_manifest(request):
    manifest = {
        "name": "WESKA INK",
        "short_name": "WESKA INK",
        "description": "Tatouages temporaires dessinés et vendus en Guyane.",
        "lang": "fr",
        "start_url": reverse("home"),
        "scope": "/",
        "display": "browser",
        "background_color": "#f6f0e8",
        "theme_color": "#f6f0e8",
        "icons": [
            {"src": asset_url("images/icon-192.png"), "sizes": "192x192", "type": "image/png"},
            {"src": asset_url("images/icon-512.png"), "sizes": "512x512", "type": "image/png"},
            {
                "src": asset_url("images/icon-maskable-512.png"),
                "sizes": "512x512",
                "type": "image/png",
                "purpose": "maskable",
            },
        ],
    }
    response = JsonResponse(manifest, json_dumps_params={"ensure_ascii": False})
    response["Content-Type"] = "application/manifest+json"
    return response


def favicon(request):
    """Browsers and crawlers ask for /favicon.ico whatever the page declares."""
    return redirect(asset_url("images/favicon.ico"))


@never_cache
def health(request):
    """Liveness and readiness probe.

    Public callers only get ``{"status": ...}``. Staff, or a monitor sending the
    ``X-Health-Token`` header, also get the database, job and backlog details.
    ``?strict=1`` answers 503 when the service is degraded, for external uptime monitors.
    """
    report = {"status": "ok"}
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
    except Exception:
        logger.exception("Health check: database unreachable")
        return JsonResponse({"status": "down", "database": "unreachable"}, status=503)

    from core.jobs import job_health

    jobs = job_health()
    alerts = _operational_backlog()
    degraded = any(job["stale"] or job["failing"] for job in jobs.values()) or any(alerts.values())
    report["status"] = "degraded" if degraded else "ok"
    token = settings.WESKA_HEALTH_TOKEN
    authorised = (request.user.is_authenticated and request.user.is_staff) or (
        token and constant_time_compare(request.headers.get("X-Health-Token", ""), token)
    )
    if authorised:
        report.update({"database": "ok", "jobs": jobs, "backlog": alerts, "version": settings.WESKA_RELEASE})
    status = 503 if degraded and request.GET.get("strict") == "1" else 200
    return JsonResponse(report, status=status)


def _operational_backlog():
    from datetime import timedelta

    from django.utils import timezone

    from backoffice.models import Notification
    from inventory.models import StockReservation
    from payments.models import PaymentEvent

    from .models import OutgoingEmail

    now = timezone.now()
    # Sent e-mails leave the queue within a minute: anything older means the worker is down
    # or the SMTP server refuses them (see last_error in the technical admin).
    overdue = now - timedelta(minutes=15)
    return {
        "emails_given_up": Notification.objects.filter(email_status=Notification.EmailStatus.FAILED, email_attempts__gte=5).exclude(recipient_email="").count(),
        "emails_not_sent": (
            Notification.objects.exclude(recipient_email="").exclude(email_status=Notification.EmailStatus.SENT).filter(created_at__lt=overdue).count()
            + OutgoingEmail.objects.filter(created_at__lt=overdue).count()
        ),
        "reservations_overdue": StockReservation.objects.filter(status=StockReservation.Status.ACTIVE, expires_at__lt=now - timedelta(minutes=30), order__status="PENDING").count(),
        "payment_events_unprocessed": PaymentEvent.objects.filter(processed_at__isnull=True, received_at__lt=now - timedelta(minutes=30)).count(),
    }
