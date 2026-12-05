from django.urls import path

from core.idle import session_status

from . import views, views_catalog_io, views_messages, views_sales, views_settings

app_name = "backoffice"
urlpatterns = [
    path("connexion/", views.staff_login, name="login"),
    path("deconnexion/", views.sign_out, name="logout"),
    path("session/", session_status, name="session"),
    path("", views.dashboard, name="dashboard"),
    path("notifications/", views.notification_list, name="notifications"),
    path("messages/", views_messages.contact_message_list, name="contact_messages"),
    path("messages/<int:pk>/", views_messages.contact_message_detail, name="contact_message"),
    path("messages/<int:pk>/statut/", views_messages.contact_message_update, name="contact_message_update"),
    path("statistiques/", views_sales.statistics, name="statistics"),
    # Ventes
    path("commandes/", views_sales.order_list, name="orders"),
    path("commandes/export.csv", views_sales.order_export, name="order_export"),
    path("commandes/actions/", views_sales.order_bulk, name="order_bulk"),
    path("a-preparer/", views_sales.preparation, name="preparation"),
    path("commandes/<str:number>/", views.order_detail, name="order_detail"),
    path("commandes/<str:number>/statut/", views.order_update, name="order_update"),
    path("commandes/<str:number>/bon-de-preparation/", views_sales.packing_slip, name="packing_slip"),
    path("codes-promo/", views_sales.promotion_list, name="promotions"),
    path("codes-promo/ajouter/", views_sales.promotion_create, name="promotion_create"),
    path("codes-promo/<int:pk>/modifier/", views_sales.promotion_update, name="promotion_update"),
    # Catalogue
    path("produits/", views.product_list, name="products"),
    path("produits/actions/", views.product_bulk, name="product_bulk"),
    path("produits/ajouter/", views.product_create, name="product_create"),
    path("produits/export.xlsx", views_catalog_io.product_export, name="product_export"),
    path("produits/import/", views_catalog_io.product_import, name="product_import"),
    path("produits/import/modele.xlsx", views_catalog_io.product_import_template, name="product_import_template"),
    path("produits/import/valider/", views_catalog_io.product_import_confirm, name="product_import_confirm"),
    path("produits/<int:pk>/modifier/", views.product_update, name="product_update"),
    path("collections/", views.collection_list, name="collections"),
    path("collections/<int:pk>/modifier/", views.collection_update, name="collection_update"),
    path("stocks/", views.stock_overview, name="stock"),
    # Clients
    path("clients/", views_sales.customer_list, name="customers"),
    path("clients/export.csv", views_sales.customer_export, name="customer_export"),
    path("clients/<int:pk>/", views.customer_detail, name="customer_detail"),
    # Réglages
    path("reglages/", views_settings.settings_hub, name="settings"),
    path("livraisons/", views.delivery_zone_list, name="delivery_zones"),
    path("livraisons/ajouter/", views.delivery_zone_create, name="delivery_zone_create"),
    path("livraisons/<int:pk>/modifier/", views.delivery_zone_update, name="delivery_zone_update"),
    path("reglages/equipe/", views_settings.team_list, name="team"),
    path("reglages/equipe/ajouter/", views_settings.team_create, name="team_create"),
    path("reglages/equipe/<int:pk>/modifier/", views_settings.team_update, name="team_update"),
    path("reglages/contenus/", views_settings.content, name="content"),
    path("reglages/e-mails/", views_settings.email_previews, name="email_previews"),
    path("reglages/e-mails/<slug:slug>/apercu/", views_settings.email_preview_frame, name="email_preview_frame"),
    path("reglages/contenus/faq/ajouter/", views_settings.faq_create, name="faq_create"),
    path("reglages/contenus/faq/<int:pk>/modifier/", views_settings.faq_update, name="faq_update"),
    path("reglages/contenus/faq/<int:pk>/supprimer/", views_settings.faq_delete, name="faq_delete"),
]
