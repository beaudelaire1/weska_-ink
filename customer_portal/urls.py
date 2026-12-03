from django.conf import settings
from django.contrib.auth import views as auth_views
from django.urls import path, reverse_lazy

from . import views
from .forms import CustomerPasswordResetForm, CustomerSetPasswordForm

app_name = "customer_portal"
urlpatterns = [
    path("", views.account_home, name="home"),
    path("creer-un-compte/", views.signup, name="signup"),
    path("verification/<str:token>/", views.verify_email, name="verify"),
    path("renvoyer-la-verification/", views.resend_verification, name="resend_verification"),
    path("connexion/", views.customer_login, name="login"),
    path("mot-de-passe/oublie/", auth_views.PasswordResetView.as_view(
        form_class=CustomerPasswordResetForm,
        template_name="customer_portal/password_reset.html",
        email_template_name="customer_portal/password_reset_email.txt",
        html_email_template_name="emails/password_reset.html",
        subject_template_name="customer_portal/password_reset_subject.txt",
        from_email=settings.DEFAULT_FROM_EMAIL,
        success_url=reverse_lazy("customer_portal:password_reset_done"),
    ), name="password_reset"),
    path("mot-de-passe/e-mail-envoye/", auth_views.PasswordResetDoneView.as_view(template_name="customer_portal/password_reset_done.html"), name="password_reset_done"),
    path("mot-de-passe/reinitialiser/<uidb64>/<token>/", auth_views.PasswordResetConfirmView.as_view(
        form_class=CustomerSetPasswordForm,
        template_name="customer_portal/password_reset_confirm.html",
        success_url=reverse_lazy("customer_portal:password_reset_complete"),
    ), name="password_reset_confirm"),
    path("mot-de-passe/termine/", auth_views.PasswordResetCompleteView.as_view(template_name="customer_portal/password_reset_complete.html"), name="password_reset_complete"),
    path("deconnexion/", views.customer_logout, name="logout"),
    path("commandes/", views.order_list, name="orders"),
    path("commandes/<str:number>/", views.order_detail, name="order_detail"),
    path("factures/<int:pk>/pdf/", views.invoice_pdf, name="invoice_pdf"),
    path("avoirs/<int:pk>/pdf/", views.credit_note_pdf, name="credit_note_pdf"),
    path("notifications/", views.notification_list, name="notifications"),
    path("mes-donnees/", views.privacy, name="privacy"),
    path("mes-donnees/export/", views.privacy_export, name="privacy_export"),
]
