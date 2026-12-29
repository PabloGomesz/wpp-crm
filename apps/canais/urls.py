from django.urls import path

from . import views, webhooks

urlpatterns = [
    path("canais/", views.lista),
    path("canais/<uuid:canal_id>/", views.detalhe),
    path("canais/<uuid:canal_id>/conectar/", views.conectar),
    path("canais/<uuid:canal_id>/desconectar/", views.desconectar),
    path("webhooks/openwa/<uuid:canal_id>/", webhooks.openwa, name="webhook_openwa"),
]
