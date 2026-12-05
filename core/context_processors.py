import logging

from django.conf import settings
from django.db import DatabaseError
from django.db.models import Count, Q

from catalog.models import Collection, Product
from orders.cart import Cart

from . import seo
from .models import SiteContent

logger = logging.getLogger(__name__)


def store_context(request):
    try:
        collections = list(
            Collection.objects.filter(is_active=True)
            .annotate(product_count=Count("products", filter=Q(products__status=Product.Status.PUBLISHED)))
            .filter(product_count__gt=0)[:8]
        )
        rows = Cart(request).items
        site_content = SiteContent.load()
    except DatabaseError:
        # Keep public pages rendering (e.g. before migrations); the error is still logged.
        logger.exception("Store context unavailable")
        collections, rows, site_content = [], [], SiteContent()
    cart_count = sum(row["quantity"] for row in rows)
    cart_total = sum(row["line_total_cents"] for row in rows)

    unread_notification_count = 0
    if request.user.is_authenticated:
        from backoffice.models import Notification

        audience = Notification.Audience.STAFF if request.user.is_staff else Notification.Audience.CUSTOMER
        try:
            unread_notification_count = Notification.objects.filter(
                audience=audience,
                recipient_user=request.user,
                read_at__isnull=True,
            ).count()
        except DatabaseError:
            logger.exception("Unread notification count unavailable")
    return {
        "nav_collections": collections,
        "site_content": site_content,
        "canonical_url": seo.absolute_url(request.path),
        "indexable": seo.should_index(request),
        "cart_count": cart_count,
        "cart_total": cart_total,
        "pickup_instructions": settings.WESKA_PICKUP_INSTRUCTIONS,
        "card_payment": bool(settings.STRIPE_SECRET_KEY),
        "unread_notification_count": unread_notification_count,
        "idle_timeout": settings.WESKA_STAFF_IDLE_TIMEOUT if request.user.is_authenticated and (request.user.is_staff or request.user.is_superuser) else 0,
    }
