import logging

from django.db import DatabaseError
from django.db.models import F

logger = logging.getLogger(__name__)

MANAGEMENT_PREFIXES = ("/gestion/", "/equipe/")


def management_counters(request):
    """Sidebar counters: orders waiting for preparation and stock alerts. Only on management pages."""
    user = request.user
    if not request.path.startswith(MANAGEMENT_PREFIXES) or not (user.is_authenticated and user.is_staff):
        return {}
    from core.models import ContactMessage
    from inventory.models import StockItem
    from orders.models import Order

    counters = {"preparation_count": 0, "low_stock_count": 0, "new_contact_message_count": 0}
    try:
        if user.has_perm("orders.view_order"):
            counters["preparation_count"] = Order.objects.filter(status__in=Order.PREPARATION_STATUSES).count()
        if user.has_perm("inventory.view_stockitem"):
            counters["low_stock_count"] = StockItem.objects.filter(
                quantity_on_hand__lte=F("quantity_reserved") + F("alert_threshold"),
            ).count()
        if user.has_perm("core.view_contactmessage"):
            counters["new_contact_message_count"] = ContactMessage.objects.filter(status=ContactMessage.Status.NEW).count()
    except DatabaseError:
        logger.exception("Management counters unavailable")
    return counters
