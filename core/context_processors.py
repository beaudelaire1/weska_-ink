from django.conf import settings

from catalog.models import Collection
from orders.cart import Cart


def store_context(request):
    try:
        collections = Collection.objects.filter(is_active=True)[:5]
        cart = Cart(request)
    except Exception:
        collections, cart_count, cart_total = [], 0, 0
    else:
        cart_count, cart_total = cart.count, cart.total

    unread_notification_count = 0
    if request.user.is_authenticated:
        try:
            from backoffice.models import Notification

            audience = Notification.Audience.STAFF if request.user.is_staff else Notification.Audience.CUSTOMER
            unread_notification_count = Notification.objects.filter(
                audience=audience,
                recipient_user=request.user,
                read_at__isnull=True,
            ).count()
        except Exception:
            # Keep public pages available before the notification table is migrated.
            pass
    return {
        "nav_collections": collections,
        "cart_count": cart_count,
        "cart_total": cart_total,
        "pickup_instructions": settings.WESKA_PICKUP_INSTRUCTIONS,
        "unread_notification_count": unread_notification_count,
    }
