import json

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import authenticate, get_user_model, login, logout
from django.contrib.auth.decorators import login_required
from django.core import signing
from django.core.exceptions import ValidationError
from django.core.mail import EmailMultiAlternatives
from django.core.paginator import Paginator
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from backoffice.models import Notification
from billing.models import CreditNote, Invoice
from billing.pdf import render_credit_note_pdf, render_invoice_pdf
from orders.models import Customer, Order

from .forms import AccountDeletionForm, CustomerLoginForm, CustomerSignupForm, EmailForm
from .privacy import erase_customer_account, export_personal_data

TOKEN_SALT = "weska-ink.customer-email-verification"
TOKEN_MAX_AGE = 60 * 60 * 24


def _send_verification(request, user):
    token = signing.dumps(user.pk, salt=TOKEN_SALT)
    url = request.build_absolute_uri(reverse("customer_portal:verify", kwargs={"token": token}))
    context = {"user": user, "verification_url": url}
    email = EmailMultiAlternatives(
        subject="Confirme ton adresse e-mail · WESKA INK",
        body=render_to_string("emails/account_verification.txt", context),
        from_email=settings.DEFAULT_FROM_EMAIL,
        to=[user.email],
    )
    email.encoding = "utf-8"
    email.attach_alternative(render_to_string("emails/account_verification.html", context), "text/html")
    email.send(fail_silently=True)


def account_home(request):
    if request.user.is_authenticated:
        return redirect("customer_portal:orders")
    return redirect("customer_portal:login")


def signup(request):
    if request.user.is_authenticated:
        return redirect("customer_portal:orders")
    form = CustomerSignupForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        User = get_user_model()
        email = form.cleaned_data["email"]
        try:
            with transaction.atomic():
                user = User.objects.create_user(
                    username=form.username_for(email),
                    email=email,
                    password=form.cleaned_data["password1"],
                    is_active=False,
                )
                user.first_name = form.cleaned_data["full_name"][:150]
                user.save(update_fields=["first_name"])
                Customer.objects.create(
                    full_name=form.cleaned_data["full_name"],
                    email=email,
                    phone=form.cleaned_data["phone"],
                    user=user,
                )
        except IntegrityError:
            form.add_error("email", "Ce compte n'a pas pu être créé. Essaie de te connecter ou utilise une autre adresse.")
        else:
            _send_verification(request, user)
            return render(request, "customer_portal/check_email.html", {"email": email})
    return render(request, "customer_portal/signup.html", {"form": form})


def verify_email(request, token):
    try:
        user_id = signing.loads(token, salt=TOKEN_SALT, max_age=TOKEN_MAX_AGE)
    except signing.SignatureExpired:
        messages.error(request, "Ce lien a expiré. Demande un nouvel e-mail de vérification.")
        return redirect("customer_portal:resend_verification")
    except signing.BadSignature:
        raise Http404
    User = get_user_model()
    user = get_object_or_404(User, pk=user_id, is_staff=False, is_superuser=False, customer_profiles__isnull=False)
    if user.is_active:
        messages.info(request, "Cette adresse e-mail est déjà vérifiée. Tu peux te connecter.")
        return redirect("customer_portal:login")
    with transaction.atomic():
        user.is_active = True
        user.save(update_fields=["is_active"])
        profiles = list(Customer.objects.filter(Q(user=user) | Q(email__iexact=user.email, user__isnull=True)).order_by("pk"))
        if profiles:
            provisional = next((profile for profile in profiles if profile.user_id == user.pk), None)
            canonical = next((profile for profile in profiles if profile.user_id is None), profiles[0])
            if provisional and provisional.pk != canonical.pk:
                canonical.full_name = provisional.full_name
                canonical.phone = provisional.phone or canonical.phone
            canonical.email = user.email
            canonical.user = user
            canonical.save(update_fields=["full_name", "phone", "email", "user"])
            for duplicate in profiles:
                if duplicate.pk == canonical.pk:
                    continue
                Order.objects.filter(customer_id=duplicate.pk).update(customer=canonical)
                duplicate.delete()
        else:
            Customer.objects.create(full_name=user.first_name or user.email, email=user.email, user=user)
    messages.success(request, "Adresse confirmée. Ton espace client est prêt, tu peux maintenant te connecter.")
    return redirect("customer_portal:login")


def resend_verification(request):
    form = EmailForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        User = get_user_model()
        user = User.objects.filter(
            email__iexact=form.cleaned_data["email"],
            is_active=False,
            is_staff=False,
            is_superuser=False,
            customer_profiles__isnull=False,
        ).distinct().first()
        if user:
            _send_verification(request, user)
        messages.success(request, "Si un compte en attente existe pour cette adresse, un nouveau lien vient d'être envoyé.")
        return redirect("customer_portal:login")
    return render(request, "customer_portal/resend_verification.html", {"form": form})


def customer_login(request):
    if request.user.is_authenticated:
        return redirect("customer_portal:orders")
    form = CustomerLoginForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        User = get_user_model()
        user_record = User.objects.filter(
            email__iexact=form.cleaned_data["email"],
            is_staff=False,
            is_superuser=False,
            customer_profiles__isnull=False,
        ).distinct().first()
        authenticated = authenticate(
            request,
            username=user_record.get_username() if user_record else "",
            password=form.cleaned_data["password"],
        )
        if authenticated:
            login(request, authenticated)
            target = request.POST.get("next", "")
            if target and url_has_allowed_host_and_scheme(target, {request.get_host()}, require_https=request.is_secure()):
                return redirect(target)
            return redirect("customer_portal:orders")
        form.add_error(None, "Adresse ou mot de passe incorrect. Vérifie aussi que ton adresse a été confirmée.")
    return render(request, "customer_portal/login.html", {"form": form})


@require_POST
def customer_logout(request):
    logout(request)
    messages.success(request, "Tu es déconnecté·e de ton espace client.")
    return redirect("customer_portal:login")


@login_required(login_url="customer_portal:login")
def order_list(request):
    orders = Order.objects.filter(customer__user=request.user).select_related("customer").prefetch_related("items")
    page_obj = Paginator(orders, 15).get_page(request.GET.get("page"))
    return render(request, "customer_portal/order_list.html", {"orders": page_obj.object_list, "page_obj": page_obj})


@login_required(login_url="customer_portal:login")
def order_detail(request, number):
    order = get_object_or_404(
        Order.objects.select_related("customer").prefetch_related("items", "status_history"),
        number=number,
        customer__user=request.user,
    )
    invoice = Invoice.objects.filter(order=order, status=Invoice.Status.ISSUED).first()
    return render(request, "customer_portal/order_detail.html", {"order": order, "invoice": invoice})


@login_required(login_url="customer_portal:login")
def invoice_pdf(request, pk):
    invoice = get_object_or_404(
        Invoice.objects.select_related("order", "order__customer").prefetch_related("lines"),
        pk=pk,
        status=Invoice.Status.ISSUED,
        order__customer__user=request.user,
    )
    response = HttpResponse(render_invoice_pdf(invoice), content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename="{invoice.number}.pdf"'
    return response


@login_required(login_url="customer_portal:login")
def notification_list(request):
    notification_query = Notification.objects.filter(
        audience=Notification.Audience.CUSTOMER,
        recipient_user=request.user,
    )
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "read_all":
            notification_query.filter(read_at__isnull=True).update(read_at=timezone.now())
            messages.success(request, "Toutes les notifications ont été marquées comme lues.")
        elif action == "read":
            notification = get_object_or_404(notification_query, pk=request.POST.get("notification"))
            if notification.read_at is None:
                notification.read_at = timezone.now()
                notification.save(update_fields=["read_at"])
        else:
            raise Http404
        return redirect("customer_portal:notifications")
    page_obj = Paginator(notification_query.select_related("order"), 30).get_page(request.GET.get("page"))
    return render(request, "customer_portal/notification_list.html", {
        "notifications": page_obj.object_list,
        "page_obj": page_obj,
        "unread_count": notification_query.filter(read_at__isnull=True).count(),
    })


@login_required(login_url="customer_portal:login")
def credit_note_pdf(request, pk):
    note = get_object_or_404(
        CreditNote.objects.select_related("invoice", "invoice__order", "invoice__order__customer").prefetch_related("invoice__lines"),
        pk=pk,
        invoice__status=Invoice.Status.ISSUED,
        invoice__order__customer__user=request.user,
    )
    response = HttpResponse(render_credit_note_pdf(note), content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename="{note.number}.pdf"'
    return response


@login_required(login_url="customer_portal:login")
def privacy(request):
    form = AccountDeletionForm(request.user, request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            erase_customer_account(request.user)
        except ValidationError as error:
            form.add_error(None, error.messages[0])
        else:
            logout(request)
            messages.success(request, "Ton compte et tes données personnelles ont été supprimés. Les factures émises sont conservées anonymement le temps imposé par la loi.")
            return redirect("home")
    return render(request, "customer_portal/privacy.html", {"form": form})


@login_required(login_url="customer_portal:login")
def privacy_export(request):
    payload = json.dumps(export_personal_data(request.user), ensure_ascii=False, indent=2)
    response = HttpResponse(payload, content_type="application/json; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="weska-ink-mes-donnees-{timezone.localdate():%Y-%m-%d}.json"'
    return response
