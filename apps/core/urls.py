from django.urls import path

from . import views

urlpatterns = [
    path("entrar/", views.entrar),
    path("sair/", views.sair),
    path("eu/", views.eu),
    path("usuarios/", views.usuarios),
]
