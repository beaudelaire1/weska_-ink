"""Shared rendering for every customer-facing form.

Forms that inherit ``StorefrontFormMixin`` render each field with ``templates/forms/field.html``
(label, control, help text, errors) so the glass form styles in ``static/css/components.css``
apply everywhere without per-template markup. ``{{ form }}`` and ``{{ form.field.as_field_group }}``
both use it.
"""
from django.forms.renderers import TemplatesSetting


class StorefrontFormRenderer(TemplatesSetting):
    form_template_name = "forms/form.html"
    field_template_name = "forms/field.html"


class StorefrontFormMixin:
    default_renderer = StorefrontFormRenderer


class BackofficeFormRenderer(TemplatesSetting):
    """Management area forms: same structure, styled by ``static/css/backoffice.css``."""

    form_template_name = "backoffice/forms/form.html"
    field_template_name = "backoffice/forms/field.html"


class BackofficeFormMixin:
    default_renderer = BackofficeFormRenderer
