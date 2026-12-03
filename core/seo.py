"""Technical SEO helpers: absolute URLs, indexing rules and schema.org structured data.

Structured data follows https://schema.org and Google Search Central's guidance for
Organization, WebSite, Product (with Offer) and BreadcrumbList. Only facts stored in the
database are published: no invented ratings, reviews or prices.
"""
from django.conf import settings
from django.urls import reverse

# Private or transactional areas: never indexed (they are also disallowed in robots.txt).
NOINDEX_NAMESPACES = {"customer_portal", "orders", "payments", "backoffice", "billing", "pos", "inventory"}


def absolute_url(path):
    return f"{settings.WESKA_SITE_URL}{path}"


def absolute_media_url(file_field):
    if not file_field:
        return ""
    url = file_field.url
    return url if url.startswith(("http://", "https://")) else absolute_url(url)


def should_index(request):
    match = getattr(request, "resolver_match", None)
    return not (match and match.namespace in NOINDEX_NAMESPACES)


def organization():
    return {
        "@context": "https://schema.org",
        "@type": "OnlineStore",
        "name": "WESKA INK",
        "url": absolute_url("/"),
        "description": "Tatouages temporaires à poser soi-même, commandés en ligne en Guyane.",
        "areaServed": {"@type": "AdministrativeArea", "name": "Guyane"},
    }


def website():
    return {
        "@context": "https://schema.org",
        "@type": "WebSite",
        "name": "WESKA INK",
        "url": absolute_url("/"),
        "inLanguage": "fr-FR",
        "potentialAction": {
            "@type": "SearchAction",
            "target": {"@type": "EntryPoint", "urlTemplate": absolute_url(reverse("catalog:list")) + "?q={search_term_string}"},
            "query-input": "required name=search_term_string",
        },
    }


def breadcrumbs(items):
    """``items``: list of (name, path) from the root to the current page."""
    return {
        "@context": "https://schema.org",
        "@type": "BreadcrumbList",
        "itemListElement": [
            {"@type": "ListItem", "position": position, "name": name, "item": absolute_url(path)}
            for position, (name, path) in enumerate(items, start=1)
        ],
    }


def product(product):
    available = getattr(getattr(product, "stock", None), "available", 0) > 0
    data = {
        "@context": "https://schema.org",
        "@type": "Product",
        "name": product.name,
        "sku": product.sku,
        "description": product.short_description or product.description,
        "brand": {"@type": "Brand", "name": "WESKA INK"},
        "url": absolute_url(product.get_absolute_url()),
        "offers": {
            "@type": "Offer",
            "url": absolute_url(product.get_absolute_url()),
            "price": f"{product.price:.2f}",
            "priceCurrency": "EUR",
            "availability": "https://schema.org/InStock" if available else "https://schema.org/OutOfStock",
            "itemCondition": "https://schema.org/NewCondition",
        },
    }
    if product.collection:
        data["category"] = product.collection.name
    images = [absolute_media_url(product.image)] if product.image else []
    images += [absolute_media_url(image.image) for image in product.images.all()]
    if images:
        data["image"] = images
    return data
