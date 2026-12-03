"""``{% icon "shopping-bag" %}``: an icon from the vendored Lucide sprite.

Only the icons listed in ``scripts/icons.txt`` are in the sprite (``npm run vendor`` rebuilds it).
An unknown name raises an error in DEBUG so a missing icon is caught during development.
"""
import re
from functools import cache

from django import template
from django.conf import settings
from django.templatetags.static import static
from django.utils.html import format_html

register = template.Library()
SPRITE = "vendor/lucide/sprite.svg"


@cache
def available_icons():
    sprite = settings.BASE_DIR / "static" / SPRITE
    return frozenset(re.findall(r'<symbol id="([\w-]+)"', sprite.read_text(encoding="utf-8")))


@register.simple_tag
def icon(name, css_class="", label=""):
    if settings.DEBUG and name not in available_icons():
        raise template.TemplateSyntaxError(f"L'icône « {name} » n'est pas dans le sprite : ajoute-la à scripts/icons.txt.")
    accessibility = format_html('role="img" aria-label="{}"', label) if label else format_html('aria-hidden="true"')
    return format_html(
        '<svg class="icon{}" {} focusable="false"><use href="{}#{}"></use></svg>',
        f" {css_class}" if css_class else "", accessibility, static(SPRITE), name,
    )
