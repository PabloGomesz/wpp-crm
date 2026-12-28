from django.urls import path
from rest_framework.routers import SimpleRouter

from .views import ConversaViewSet, EtiquetaViewSet, armazenamento, arquivo, eventos, foto

router = SimpleRouter()
router.register("conversas", ConversaViewSet, basename="conversa")
router.register("etiquetas", EtiquetaViewSet)
urlpatterns = [
    path("armazenamento/", armazenamento),
    path("eventos/", eventos),
    path("mensagens/<int:pk>/arquivo/", arquivo),
    path("contatos/<int:pk>/foto/", foto),
    *router.urls,
]
