"""Automatic sign-out of team accounts after a period without activity.

The deadline is kept server-side in the session and slides with every request, so it holds
even if the browser tab is closed, the JavaScript is blocked or several tabs are open. The
page script only *warns* a minute before and lets the person stay signed in.

Customer accounts are not concerned: their session follows Django's usual cookie age.
"""
import time
from urllib.parse import urlencode

from django.conf import settings
from django.contrib.auth import logout
from django.http import HttpResponse, JsonResponse
from django.shortcuts import redirect
from django.urls import reverse
from django.views.decorators.http import require_http_methods

SESSION_KEY = "_weska_staff_activity"
# Rewriting the session on every click is pointless: a few seconds of precision are enough.
WRITE_EVERY_SECONDS = 15
# Management, technical admin, stock and point of sale. On the shop, an expired team member
# simply continues as a visitor.
TEAM_PREFIXES = ("/gestion/", "/gestion-technique/", "/equipe/")


def _is_team(user):
    return user.is_authenticated and (user.is_staff or user.is_superuser)


def seconds_left(request, now=None):
    last = request.session.get(SESSION_KEY)
    if last is None:
        return settings.WESKA_STAFF_IDLE_TIMEOUT
    return max(0, int(settings.WESKA_STAFF_IDLE_TIMEOUT - ((now or time.time()) - last)))


def touch(request, now=None, force=False):
    now = now or time.time()
    last = request.session.get(SESSION_KEY)
    if force or last is None or now - last >= WRITE_EVERY_SECONDS:
        request.session[SESSION_KEY] = now


def _login_redirect(request):
    query = {"expiree": "1"}
    if request.method == "GET" and not request.htmx:
        query["next"] = request.get_full_path()
    url = f"{reverse('backoffice:login')}?{urlencode(query)}"
    if request.htmx:
        response = HttpResponse(status=204)
        response["HX-Redirect"] = url
        return response
    if request.path == reverse("backoffice:session") or request.headers.get("Accept", "").startswith("application/json"):
        return JsonResponse({"seconds_left": 0, "login_url": url}, status=401)
    return redirect(url)


class StaffIdleTimeoutMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if settings.WESKA_STAFF_IDLE_TIMEOUT and _is_team(request.user):
            now = time.time()
            if request.session.get(SESSION_KEY) is not None and seconds_left(request, now) <= 0:
                on_team_pages = request.path.startswith(TEAM_PREFIXES)
                logout(request)
                if on_team_pages or request.htmx:
                    return _login_redirect(request)
            # Checking the remaining time is not an activity; everything else is.
            elif not (request.path == reverse("backoffice:session") and request.method == "GET"):
                touch(request, now)
        return self.get_response(request)


@require_http_methods(["GET", "POST"])
def session_status(request):
    """GET: time left before sign-out (no effect). POST: the person chose to stay signed in."""
    if not _is_team(request.user):
        return JsonResponse({"seconds_left": 0, "login_url": f"{reverse('backoffice:login')}?expiree=1"}, status=401)
    if request.method == "POST":
        touch(request, force=True)
    response = JsonResponse({"seconds_left": seconds_left(request), "timeout": settings.WESKA_STAFF_IDLE_TIMEOUT})
    response["Cache-Control"] = "no-store"
    return response
