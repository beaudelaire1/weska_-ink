"""Boîte de réception des messages du formulaire de contact."""
from urllib.parse import quote

from django.contrib import messages
from django.contrib.auth.decorators import user_passes_test
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from core.models import ContactMessage
from core.permissions import staff_with

from .models import Notification

STATUS_TABS = [("", "Nouveaux", ContactMessage.Status.NEW), ("traites", "Traités", ContactMessage.Status.HANDLED), ("tous", "Tous", None)]


@user_passes_test(staff_with("core.view_contactmessage"))
def contact_message_list(request):
    view = request.GET.get("vue", "")
    query = " ".join(request.GET.get("q", "").split())
    base = ContactMessage.objects.all()
    if query:
        base = base.filter(Q(full_name__icontains=query) | Q(email__icontains=query) | Q(subject_label__icontains=query) | Q(message__icontains=query))
    tabs = [(value, label, base.filter(status=status).count() if status else base.count()) for value, label, status in STATUS_TABS]
    status = next((status for value, _, status in STATUS_TABS if value == view), ContactMessage.Status.NEW)
    shown = base.filter(status=status) if status else base
    page_obj = Paginator(shown, 25).get_page(request.GET.get("page"))
    return render(request, "backoffice/contact_message_list.html", {
        "page_obj": page_obj, "contact_messages": page_obj.object_list, "view_tabs": tabs,
        "selected_view": view if view in {"traites", "tous"} else "", "query": query,
    })


@user_passes_test(staff_with("core.view_contactmessage"))
def contact_message_detail(request, pk):
    contact = get_object_or_404(ContactMessage.objects.select_related("handled_by"), pk=pk)
    # Ouvrir le message marque comme lue la notification correspondante de la personne connectée.
    Notification.objects.filter(
        recipient_user=request.user, kind=Notification.Kind.CONTACT_MESSAGE, read_at__isnull=True,
        target_path=request.path,
    ).update(read_at=timezone.now())
    reply_subject = quote(f"Re : {contact.subject_label} · WESKA INK")
    return render(request, "backoffice/contact_message_detail.html", {
        "contact": contact,
        "reply_href": f"mailto:{contact.email}?subject={reply_subject}",
        "can_change": request.user.has_perm("core.change_contactmessage"),
    })


@require_POST
@user_passes_test(staff_with("core.change_contactmessage"))
def contact_message_update(request, pk):
    contact = get_object_or_404(ContactMessage, pk=pk)
    action = request.POST.get("action")
    if action == "handled":
        contact.status, contact.handled_at, contact.handled_by = ContactMessage.Status.HANDLED, timezone.now(), request.user
        messages.success(request, "Message marqué comme traité.")
    elif action == "reopen":
        contact.status, contact.handled_at, contact.handled_by = ContactMessage.Status.NEW, None, None
        messages.success(request, "Message remis dans les nouveaux.")
    else:
        raise PermissionDenied
    contact.save(update_fields=["status", "handled_at", "handled_by"])
    return redirect("backoffice:contact_message", pk=contact.pk)
