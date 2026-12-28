from django.contrib import admin
from django.contrib.auth.views import LoginView, LogoutView
from django.urls import include, path

urlpatterns = [
    path("admin/", admin.site.urls),
    path("login/", LoginView.as_view(template_name="painel_teste/login.html"), name="login"),
    path("logout/", LogoutView.as_view(), name="logout"),
    path("api/", include("apps.core.urls")),
    path("api/", include("apps.canais.urls")),
    path("api/", include("apps.conversas.urls")),
    path("", include("apps.painel_teste.urls")),
]
