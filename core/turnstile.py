"""Cloudflare Turnstile: bot check on the public forms (sign-up, logins, password reset,
contact, checkout).

The check is active once ``TURNSTILE_SITE_KEY`` and ``TURNSTILE_SECRET_KEY`` are both set;
without them (development, tests) forms behave exactly as before. Each protected form names
an *action*; Cloudflare signs it into the token and the server refuses a token minted for
another form. Tokens are single use and checked server side against ``siteverify``. If
Cloudflare cannot be reached the submission is refused (fail closed) and logged.
"""
import json
import logging
import uuid
from urllib import error, parse, request

from django import forms
from django.conf import settings

logger = logging.getLogger(__name__)

SITEVERIFY_URL = "https://challenges.cloudflare.com/turnstile/v0/siteverify"
FIELD_NAME = "turnstile"
MESSAGE_MISSING = "Patiente un instant pendant la vérification anti-robots, puis renvoie le formulaire."
MESSAGE_FAILED = "La vérification anti-robots a échoué. Recharge la page et réessaie."
MESSAGE_UNAVAILABLE = "La vérification anti-robots est momentanément indisponible. Réessaie dans un instant."


def is_enabled():
    return bool(settings.TURNSTILE_SITE_KEY and settings.TURNSTILE_SECRET_KEY)


class TurnstileUnavailable(Exception):
    pass


def verify(token, action, remote_ip=None):
    """Return True when Cloudflare confirms ``token`` was issued for ``action``."""
    payload = {
        "secret": settings.TURNSTILE_SECRET_KEY,
        "response": token,
        "idempotency_key": str(uuid.uuid4()),
    }
    if remote_ip:
        payload["remoteip"] = remote_ip
    data = parse.urlencode(payload).encode()
    try:
        with request.urlopen(request.Request(SITEVERIFY_URL, data=data, method="POST"), timeout=settings.TURNSTILE_TIMEOUT) as response:
            result = json.loads(response.read().decode("utf-8"))
    except (error.URLError, TimeoutError, ValueError) as exc:
        logger.error("Turnstile injoignable : %s", exc)
        raise TurnstileUnavailable from exc
    if not result.get("success"):
        logger.info("Turnstile refusé (%s) : %s", action, ", ".join(result.get("error-codes", [])) or "sans code")
        return False
    if result.get("action") != action:
        logger.warning("Turnstile : jeton émis pour « %s », attendu « %s ».", result.get("action"), action)
        return False
    return True


class TurnstileWidget(forms.Widget):
    template_name = "forms/turnstile_widget.html"

    def __init__(self, action, attrs=None):
        super().__init__(attrs)
        self.action = action

    def get_context(self, name, value, attrs):
        context = super().get_context(name, None, attrs)
        context["widget"].update({"site_key": settings.TURNSTILE_SITE_KEY, "action": self.action, "appearance": settings.TURNSTILE_APPEARANCE})
        return context

    def value_from_datadict(self, data, files, name):
        return data.get(name, "")

    def use_required_attribute(self, initial):
        return False


class TurnstileField(forms.CharField):
    def __init__(self, action, **kwargs):
        self.action = action
        kwargs.setdefault("label", "")
        kwargs.setdefault("template_name", "forms/turnstile_field.html")
        kwargs.setdefault("widget", TurnstileWidget(action))
        super().__init__(required=False, max_length=4096, **kwargs)
        self.remote_ip = None
        self._accepted_token = None

    def clean(self, value):
        value = (value or "").strip()
        if value and value == self._accepted_token:
            return ""
        if not value:
            raise forms.ValidationError(MESSAGE_MISSING, code="turnstile_missing")
        try:
            accepted = verify(value, self.action, self.remote_ip)
        except TurnstileUnavailable:
            raise forms.ValidationError(MESSAGE_UNAVAILABLE, code="turnstile_unavailable") from None
        if not accepted:
            raise forms.ValidationError(MESSAGE_FAILED, code="turnstile_failed")
        self._accepted_token = value
        return ""


class TurnstileFormMixin:
    """Adds the Turnstile check to a form exposed to bots.

    The check runs before any other validation. When it fails, the other fields and the
    form's own ``clean()`` (authentication, existing account, password rules, promo codes)
    are not evaluated, so a bot learns nothing and triggers no lookup.
    """

    turnstile_action = "form"

    def __init__(self, *args, turnstile_remote_ip=None, **kwargs):
        super().__init__(*args, **kwargs)
        if is_enabled():
            field = TurnstileField(self.turnstile_action)
            field.remote_ip = turnstile_remote_ip
            self.fields[FIELD_NAME] = field

    def _clean_fields(self):
        field = self.fields.get(FIELD_NAME)
        if field is not None:
            try:
                field.clean(self[FIELD_NAME].data)
            except forms.ValidationError as exc:
                self.add_error(FIELD_NAME, exc)
                return
        super()._clean_fields()

    def clean(self):
        if self.has_error(FIELD_NAME):
            return self.cleaned_data
        return super().clean()
