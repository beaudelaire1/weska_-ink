"""Settings screens of the management area: hub, team and roles, site texts and FAQ."""
from django.contrib import messages
from django.contrib.auth import get_user_model, update_session_auth_hash
from django.contrib.auth.decorators import user_passes_test
from django.core.exceptions import PermissionDenied
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.clickjacking import xframe_options_sameorigin
from django.views.decorators.http import require_POST

from core.models import FaqEntry, SiteContent
from core.permissions import staff_with

from .email_previews import preview_list, render_preview, sample_order
from .forms import FaqEntryForm, SiteContentForm, TeamMemberForm, staff_roles
from .views import staff_backoffice

User = get_user_model()


@staff_backoffice
def settings_hub(request):
    user = request.user
    sections = [
        {
            "title": "Boutique",
            "items": [
                ("Livraisons et retrait", "Zones desservies, frais de livraison, ordre d'affichage.", "truck", "backoffice:delivery_zones", "orders.view_deliveryzone"),
                ("Bandeau d'annonce", "Les deux phrases affichées en haut de chaque page.", "megaphone", "backoffice:content", "core.change_sitecontent"),
                ("Questions fréquentes", "Les questions ajoutées sous les réponses de la FAQ.", "circle-help", "backoffice:content", "core.view_faqentry"),
                ("Codes promo", "Réductions en pourcentage ou en euros, dates et limites.", "percent", "backoffice:promotions", "orders.view_promocode"),
            ],
        },
        {
            "title": "Communication",
            "items": [
                ("E-mails clients", "Aperçu de chaque e-mail envoyé aux clients et à l'équipe.", "mail", "backoffice:email_previews", "core.view_sitecontent"),
            ],
        },
        {
            "title": "Facturation",
            "items": [
                ("Informations de facturation", "Raison sociale, adresse, mentions et numérotation des factures.", "receipt", "billing:settings", "billing.change_invoicesettings"),
            ],
        },
        {
            "title": "Équipe",
            "items": [
                ("Équipe et rôles", "Comptes de l'équipe, rôles et accès.", "users", "backoffice:team", "auth.view_user"),
            ],
        },
    ]
    visible = []
    for section in sections:
        items = [
            {"title": title, "text": text, "icon": icon, "url": url}
            for title, text, icon, url, permission in section["items"]
            if user.has_perm(permission)
        ]
        if items:
            visible.append({"title": section["title"], "items": items})
    return render(request, "backoffice/settings.html", {"sections": visible})


@user_passes_test(staff_with("auth.view_user"))
def team_list(request):
    members = (
        User.objects.filter(is_staff=True)
        .prefetch_related("groups")
        .order_by("-is_active", "first_name", "username")
    )
    roles = staff_roles()
    role_ids = {role.pk for role in roles}
    for member in members:
        member.role = next((group for group in member.groups.all() if group.pk in role_ids), None)
    return render(request, "backoffice/team_list.html", {
        "members": members,
        "roles_ready": bool(roles),
        "can_add": request.user.has_perm("auth.add_user"),
        "can_change": request.user.has_perm("auth.change_user"),
    })


@user_passes_test(staff_with("auth.add_user"))
def team_create(request):
    if not staff_roles():
        messages.error(request, "Les rôles ne sont pas encore créés. Lance la commande setup_roles sur le serveur.")
        return redirect("backoffice:team")
    form = TeamMemberForm(request.POST or None, editor=request.user)
    if request.method == "POST" and form.is_valid():
        member = form.save()
        messages.success(request, f"Le compte de {member.get_full_name() or member.username} est créé. Transmets-lui son identifiant et son mot de passe en main propre.")
        return redirect("backoffice:team")
    return render(request, "backoffice/team_form.html", {"form": form, "is_new": True})


@user_passes_test(staff_with("auth.change_user"))
def team_update(request, pk):
    member = get_object_or_404(User, pk=pk, is_staff=True)
    if member.is_superuser and not request.user.is_superuser:
        raise PermissionDenied
    form = TeamMemberForm(request.POST or None, instance=member, editor=request.user)
    if request.method == "POST" and form.is_valid():
        member = form.save()
        if member.pk == request.user.pk and form.cleaned_data.get("password1"):
            update_session_auth_hash(request, member)
        messages.success(request, f"Le compte de {member.get_full_name() or member.username} a été mis à jour.")
        return redirect("backoffice:team")
    return render(request, "backoffice/team_form.html", {"form": form, "member": member, "is_new": False})


@user_passes_test(staff_with("core.view_faqentry"))
def content(request):
    site_content = SiteContent.load()
    can_change_content = request.user.has_perm("core.change_sitecontent")
    form = SiteContentForm(request.POST or None, instance=site_content)
    if request.method == "POST":
        if not can_change_content:
            raise PermissionDenied
        if form.is_valid():
            form.save()
            messages.success(request, "Le bandeau d'annonce a été mis à jour sur la boutique.")
            return redirect("backoffice:content")
    return render(request, "backoffice/content.html", {
        "form": form,
        "can_change_content": can_change_content,
        "faq_entries": FaqEntry.objects.all(),
        "can_add_faq": request.user.has_perm("core.add_faqentry"),
        "can_change_faq": request.user.has_perm("core.change_faqentry"),
        "can_delete_faq": request.user.has_perm("core.delete_faqentry"),
    })


@user_passes_test(staff_with("core.add_faqentry"))
def faq_create(request):
    form = FaqEntryForm(request.POST or None, initial={"display_order": FaqEntry.objects.count() + 1})
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "La question a été ajoutée à la FAQ.")
        return redirect("backoffice:content")
    return render(request, "backoffice/faq_form.html", {"form": form, "is_new": True})


@user_passes_test(staff_with("core.change_faqentry"))
def faq_update(request, pk):
    entry = get_object_or_404(FaqEntry, pk=pk)
    form = FaqEntryForm(request.POST or None, instance=entry)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "La question a été mise à jour.")
        return redirect("backoffice:content")
    return render(request, "backoffice/faq_form.html", {"form": form, "entry": entry, "is_new": False,
                                                         "can_delete": request.user.has_perm("core.delete_faqentry")})


@user_passes_test(staff_with("core.delete_faqentry"))
@require_POST
def faq_delete(request, pk):
    entry = get_object_or_404(FaqEntry, pk=pk)
    entry.delete()
    messages.success(request, "La question a été retirée de la FAQ.")
    return redirect("backoffice:content")


@user_passes_test(staff_with("core.view_sitecontent"))
def email_previews(request):
    """Gallery of the e-mails customers receive, shown with a recent order."""
    order = sample_order()
    entries = preview_list(order)
    slugs = [entry["slug"] for entry in entries if entry["available"]]
    current = request.GET.get("modele") if request.GET.get("modele") in slugs else (slugs[0] if slugs else None)
    groups = {}
    for entry in entries:
        groups.setdefault(entry["group"], []).append(entry)
    return render(request, "backoffice/email_previews.html", {
        "groups": groups,
        "current": current,
        "current_label": next((entry["label"] for entry in entries if entry["slug"] == current), ""),
        "order": order,
    })


@user_passes_test(staff_with("core.view_sitecontent"))
@xframe_options_sameorigin
def email_preview_frame(request, slug):
    html = render_preview(slug, sample_order(), request.user)
    if html is None:
        raise Http404
    response = HttpResponse(html)
    response["X-Robots-Tag"] = "noindex"
    return response
