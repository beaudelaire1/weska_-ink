from django.conf import settings
from django.core.checks import Tags, Warning, register


@register(Tags.security, deploy=True)
def turnstile_configured(app_configs, **kwargs):
    if settings.TURNSTILE_SITE_KEY and settings.TURNSTILE_SECRET_KEY:
        return []
    return [Warning(
        "Cloudflare Turnstile est désactivé : les formulaires publics ne sont pas protégés contre les robots.",
        hint="Renseigne TURNSTILE_SITE_KEY et TURNSTILE_SECRET_KEY (voir docs/deploiement-coolify.md).",
        id="core.W001",
    )]
