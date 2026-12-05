import json

from django import template
from django.core.serializers.json import DjangoJSONEncoder
from django.utils.html import format_html
from django.utils.safestring import mark_safe

register = template.Library()

# Same escaping as django.utils.html.json_script: the JSON cannot close the <script> element.
_ESCAPES = {ord(">"): "\\u003E", ord("<"): "\\u003C", ord("&"): "\\u0026"}


@register.simple_tag
def jsonld(blocks):
    """``{% jsonld structured_data %}``: one <script type="application/ld+json"> per block of the list."""
    scripts = []
    for block in blocks or []:
        if block:
            payload = json.dumps(block, cls=DjangoJSONEncoder, ensure_ascii=False).translate(_ESCAPES)
            scripts.append(format_html('<script type="application/ld+json">{}</script>', mark_safe(payload)))
    return mark_safe("\n".join(scripts))


@register.filter
def absolute_media(file_field):
    """Absolute URL of an uploaded file, as Open Graph requires."""
    from core.seo import absolute_media_url

    return absolute_media_url(file_field)
