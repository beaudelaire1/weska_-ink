from django.urls import path

from . import views

app_name = "inventory"
urlpatterns = [
    path("", views.stock_list, name="list"),
    path("mouvement/", views.stock_movement, name="movement"),
    path("seuil/", views.stock_threshold, name="threshold"),
]
