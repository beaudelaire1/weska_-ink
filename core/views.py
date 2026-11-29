import logging

from django.conf import settings
from django.contrib import messages
from django.core.mail import EmailMultiAlternatives
from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.template.loader import render_to_string

from catalog.models import Collection, Product
from .forms import ContactForm


logger = logging.getLogger(__name__)


def home(request):
    collections = Collection.objects.filter(is_active=True)[:3]
    products = Product.objects.filter(status=Product.Status.PUBLISHED).select_related("collection")[:4]
    return render(request, "core/home.html", {"collections": collections, "featured_products": products})


def about(request):
    return render(request, "core/about.html")


def contact(request):
    form = ContactForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        if data["website"]:
            messages.success(request, "Merci, ton message a bien été envoyé. L'équipe te répondra dès que possible.")
            return redirect("contact")

        context = {"contact": data}
        email = EmailMultiAlternatives(
            subject=f"Message de contact WESKA INK · {data['subject']}",
            body=render_to_string("emails/contact_message.txt", context),
            from_email=settings.DEFAULT_FROM_EMAIL,
            to=settings.WESKA_ADMIN_EMAILS or [settings.DEFAULT_FROM_EMAIL],
            reply_to=[data["email"]],
        )
        email.encoding = "utf-8"
        email.attach_alternative(render_to_string("emails/contact_message.html", context), "text/html")
        try:
            email.send(fail_silently=False)
        except Exception:
            logger.exception("Contact form email could not be sent")
            form.add_error(None, "L'envoi du message a échoué. Réessaie dans quelques instants.")
        else:
            messages.success(request, "Merci, ton message a bien été envoyé. L'équipe te répondra dès que possible.")
            return redirect("contact")
    return render(request, "core/contact.html", {"form": form})


def faq(request):
    return render(request, "core/faq.html")


def legal(request):
    return render(request, "core/legal.html")


def robots(request):
    return HttpResponse("User-agent: *\nAllow: /\n", content_type="text/plain")
