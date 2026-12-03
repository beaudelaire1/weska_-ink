"""Template helpers shared by every screen of the management area."""
from django import template
from django.utils.html import format_html

register = template.Library()

# One visual tone per business state, so a status reads the same on every screen.
STATUS_TONES = {
    # Orders
    "PENDING": "attention",
    "PAID": "info",
    "PROCESSING": "info",
    "READY": "ready",
    "COMPLETED": "done",
    "CANCELLED": "danger",
    "REFUNDED": "danger",
    # Products
    "PUBLISHED": "ready",
    "DRAFT": "muted",
    "UNAVAILABLE": "attention",
    "ARCHIVED": "muted",
    # Invoices and credit notes
    "ISSUED": "ready",
}


@register.filter
def tone(status):
    return STATUS_TONES.get(str(status), "muted")


@register.simple_tag
def badge(status, label):
    return format_html('<span class="bo-badge tone-{}">{}</span>', tone(status), label)


@register.simple_tag(takes_context=True)
def nav_state(context, *prefixes):
    """``aria-current="page"`` when the current view name starts with one of ``prefixes``.

    A prefix starting with ``!`` excludes that view name, e.g. ``"billing:" "!billing:settings"``.
    """
    match = getattr(context.get("request"), "resolver_match", None)
    view_name = getattr(match, "view_name", "") or ""
    if any(prefix.startswith("!") and view_name == prefix[1:] for prefix in prefixes):
        return ""
    if any(not prefix.startswith("!") and view_name.startswith(prefix) for prefix in prefixes):
        return format_html('aria-current="page"')
    return ""


@register.inclusion_tag("backoffice/partials/sort_header.html", takes_context=True)
def sort_header(context, label, field, numeric=False):
    """Column header that toggles ``?sort=field`` / ``?sort=-field`` while keeping the other filters."""
    request = context["request"]
    current = request.GET.get("sort", "")
    if current == field:
        direction, next_sort = "ascending", f"-{field}"
    elif current == f"-{field}":
        direction, next_sort = "descending", field
    else:
        direction, next_sort = "", field
    params = request.GET.copy()
    params["sort"] = next_sort
    params.pop("page", None)
    return {"label": label, "direction": direction, "query": params.urlencode(), "numeric": numeric}


@register.simple_tag(takes_context=True)
def page_query(context, page_number):
    params = context["request"].GET.copy()
    params["page"] = page_number
    return "?" + params.urlencode()
