"""Real address of the visitor, for the brute-force lockout (django-axes) and the logs.

In production the site sits behind Cloudflare, then Coolify's Traefik. Traefik trusts no
proxy, so it replaces X-Forwarded-For with Cloudflare's own address: the visitor's address only
survives in the ``CF-Connecting-IP`` header that Cloudflare sets. That header is only
trustworthy when the server refuses connections that do not come from Cloudflare (netcup
firewall limited to Cloudflare's ranges): otherwise anyone reaching the server directly could
write any address in it.
"""
import ipaddress

from django.conf import settings


def _valid(value):
    try:
        return str(ipaddress.ip_address((value or "").strip()))
    except ValueError:
        return None


def client_ip(request):
    header = settings.WESKA_CLIENT_IP_HEADER
    if header:
        address = _valid(request.META.get("HTTP_" + header.upper().replace("-", "_")))
        if address:
            return address
    return _valid(request.META.get("REMOTE_ADDR"))
