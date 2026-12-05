"""``{% asset "js/site.js" %}``: URL of a static file that changes whenever the file changes.

In production ManifestStaticFilesStorage already puts a content hash in the file name. In
development (DEBUG, plain storage) the URL never changed, so a browser could keep running an
old copy of site.js after an update: the navigation submenu then did nothing. A short hash of
the file content is appended instead, recomputed when the file's modification time changes.
"""
import hashlib
from functools import lru_cache
from os import stat

from django import template
from django.conf import settings
from django.contrib.staticfiles import finders
from django.templatetags.static import static

register = template.Library()


@lru_cache(maxsize=64)
def _content_hash(path, mtime_ns):
    with open(path, "rb") as handle:
        return hashlib.sha256(handle.read()).hexdigest()[:12]


def asset_url(name):
    url = static(name)
    if not settings.DEBUG:
        return url
    path = finders.find(name)
    if not path:
        return url
    return f"{url}?v={_content_hash(path, stat(path).st_mtime_ns)}"


@register.simple_tag
def asset(name):
    return asset_url(name)
