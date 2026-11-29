from django.urls import path

from . import views

app_name = "backoffice"
urlpatterns = [
    path("connexion/", views.staff_login, name="login"),
    path("notifications/", views.notification_list, name="notifications"),
    path("", views.dashboard, name="dashboard"),
    path("deconnexion/", views.sign_out, name="logout"),
    path("produits/", views.product_list, name="products"),
    path("produits/ajouter/", views.product_create, name="product_create"),
    path("produits/<int:pk>/modifier/", views.product_update, name="product_update"),
    path("collections/", views.collection_list, name="collections"),
    path("collections/<int:pk>/modifier/", views.collection_update, name="collection_update"),
    path("livraisons/", views.delivery_zone_list, name="delivery_zones"),
    path("livraisons/ajouter/", views.delivery_zone_create, name="delivery_zone_create"),
    path("livraisons/<int:pk>/modifier/", views.delivery_zone_update, name="delivery_zone_update"),
    path("clients/", views.customer_list, name="customers"),
    path("clients/<int:pk>/", views.customer_detail, name="customer_detail"),
    path("stocks/", views.stock_overview, name="stock"),
    path("commandes/", views.order_list, name="orders"),
    path("commandes/<str:number>/", views.order_detail, name="order_detail"),
    path("commandes/<str:number>/statut/", views.order_update, name="order_update"),
]
