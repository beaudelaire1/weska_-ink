import logging

import stripe
from django.conf import settings
from django.http import HttpResponse, HttpResponseBadRequest
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from .services import process_stripe_event

logger = logging.getLogger(__name__)


@csrf_exempt
@require_POST
def stripe_webhook(request):
    if not settings.STRIPE_WEBHOOK_SECRET:
        return HttpResponse("Stripe webhook non configuré.", status=503)
    signature = request.headers.get("Stripe-Signature", "")
    try:
        event = stripe.Webhook.construct_event(request.body, signature, settings.STRIPE_WEBHOOK_SECRET).to_dict_recursive()
    except (ValueError, stripe.SignatureVerificationError):
        return HttpResponseBadRequest("Signature invalide.")
    try:
        process_stripe_event(event)
    except Exception:
        # Answer 500 so Stripe retries (up to 3 days); the team is alerted once per event.
        logger.exception("Erreur lors du traitement du webhook Stripe %s", event.get("id"))
        try:
            from backoffice.notifications import notify_operations_alert

            notify_operations_alert(
                event_key=f"stripe-webhook-error:{event.get('id')}",
                title="Webhook Stripe en échec",
                message=(
                    f"L'événement Stripe {event.get('id')} ({event.get('type')}) n'a pas pu être traité. "
                    "Stripe va le renvoyer automatiquement ; si l'erreur persiste, consulte les journaux de l'application."
                ),
            )
        except Exception:
            logger.exception("Impossible d'enregistrer l'alerte d'échec du webhook Stripe")
        return HttpResponse("Erreur de traitement.", status=500)
    return HttpResponse(status=200)
