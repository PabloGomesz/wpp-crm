from django.urls import path

from . import views, webhooks

urlpatterns = [
    path("canais/", views.lista),
    path("canais/meu/", views.meu),
    path("canais/meu/conectar/", views.conectar),
    path("canais/meu/desconectar/", views.desconectar),
    path("webhooks/openwa/<uuid:canal_id>/", webhooks.openwa, name="webhook_openwa"),
]
