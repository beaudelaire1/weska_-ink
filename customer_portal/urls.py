from django.conf import settings
from django.contrib.auth import views as auth_views
from django.urls import path, reverse_lazy

from . import views, views_account
from .forms import CustomerPasswordResetForm, CustomerSetPasswordForm

app_name = "customer_portal"
urlpatterns = [
    path("", views_account.account_home, name="home"),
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
    path("commandes/", views_account.order_list, name="orders"),
    path("commandes/<str:number>/", views_account.order_detail, name="order_detail"),
    path("commandes/<str:number>/commander-a-nouveau/", views_account.order_reorder, name="order_reorder"),
    path("adresses/", views_account.address_list, name="addresses"),
    path("adresses/ajouter/", views_account.address_form, name="address_create"),
    path("adresses/<int:pk>/modifier/", views_account.address_form, name="address_update"),
    path("adresses/<int:pk>/par-defaut/", views_account.address_default, name="address_default"),
    path("adresses/<int:pk>/supprimer/", views_account.address_delete, name="address_delete"),
    path("profil/", views_account.profile, name="profile"),
    path("profil/confirmer-e-mail/<str:token>/", views_account.email_confirm, name="email_confirm"),
    path("preferences/", views_account.preferences, name="preferences"),
    path("factures/<int:pk>/pdf/", views.invoice_pdf, name="invoice_pdf"),
    path("avoirs/<int:pk>/pdf/", views.credit_note_pdf, name="credit_note_pdf"),
    path("notifications/", views_account.notification_list, name="notifications"),
    path("mes-donnees/", views_account.privacy, name="privacy"),
    path("mes-donnees/export/", views.privacy_export, name="privacy_export"),
]
