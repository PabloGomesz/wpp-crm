from django.conf import settings
from django.http import HttpResponse
from django.utils.cache import patch_vary_headers


class CorsMiddleware:
    """Deixa só a tela do CRM (CRM_ORIGENS) usar a API a partir de outro endereço."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if not request.path.startswith("/api/"):
            return self.get_response(request)
        origem = request.headers.get("Origin")
        permitida = origem in settings.CRM_ORIGENS
        previa = request.method == "OPTIONS" and "Access-Control-Request-Method" in request.headers
        resposta = HttpResponse(status=204) if permitida and previa else self.get_response(request)
        patch_vary_headers(resposta, ["Origin"])
        if permitida:
            resposta["Access-Control-Allow-Origin"] = origem
            resposta["Access-Control-Allow-Credentials"] = "true"
            if previa:
                resposta["Access-Control-Allow-Methods"] = "GET, POST, PUT, PATCH, DELETE"
                resposta["Access-Control-Allow-Headers"] = "Content-Type, X-CSRFToken"
                resposta["Access-Control-Max-Age"] = "3600"
        return resposta
