"""Helpers shared by the HTML e-mail templates."""
from django import template
from django.conf import settings

register = template.Library()


@register.simple_tag
def weska_site_url():
    """Absolute site root without trailing slash, so every e-mail can link back to the shop."""
    return settings.WESKA_SITE_URL.rstrip("/")
