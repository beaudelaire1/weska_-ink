from django.urls import path

from . import views

urlpatterns = [
    path("", views.home, name="home"),
    path("a-propos/", views.about, name="about"),
    path("contact/", views.contact, name="contact"),
    path("faq/", views.faq, name="faq"),
    path("mentions-legales/", views.legal, name="legal"),
    path("robots.txt", views.robots, name="robots"),
    path("sante/", views.health, name="health"),
]
