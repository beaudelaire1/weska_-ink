from django.urls import path

from . import views

app_name = "billing"
urlpatterns = [
    path("", views.invoice_list, name="list"),
    path("export.csv", views.invoice_export, name="export"),
    path("parametres/", views.invoice_settings, name="settings"),
    path("commande/<str:number>/creer/", views.invoice_from_order, name="from_order"),
    path("<int:pk>/", views.invoice_detail, name="detail"),
    path("<int:pk>/supprimer-brouillon/", views.invoice_delete_draft, name="delete_draft"),
    path("<int:pk>/pdf/", views.invoice_pdf, name="pdf"),
    path("<int:pk>/avoir/", views.credit_note_create, name="credit_note_create"),
    path("avoirs/<int:pk>/pdf/", views.credit_note_pdf, name="credit_note_pdf"),
]
