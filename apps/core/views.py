import uuid

from django.conf import settings
from django.contrib.auth import login, logout
from django.middleware.csrf import get_token
from django.db.models import Q
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.response import Response

from .models import Usuario
from .passe import PasseInvalido, usuario_do_passe


def resumo(usuario):
    return {
        "id": usuario.id,
        "nome": usuario.nome,
        "papel": "gestor" if usuario.eh_gestor else usuario.papel,
        "crm_id": usuario.crm_id,
    }


@api_view(["POST"])
@authentication_classes([])
@permission_classes([])
def entrar(request):
    """Troca o passe assinado pelo CRM em PHP por uma sessão daqui."""
    passe = request.data.get("passe") if isinstance(request.data, dict) else None
    try:
        usuario = usuario_do_passe(passe if isinstance(passe, str) else "")
    except PasseInvalido as e:
        return Response({"erro": str(e)}, status=403)
    login(request._request, usuario, backend="django.contrib.auth.backends.ModelBackend")
    request._request.session.set_expiry(settings.CRM_SESSAO_SEGUNDOS)
    # Os leads que a pessoa cuida valem até a sessão vencer; a tela pede outro passe para atualizar.
    request._request.session["crm_leads"] = list(usuario.crm_leads)
    # A tela está em outro endereço e não consegue ler o cookie: recebe o valor aqui.
    return Response({"usuario": resumo(usuario), "csrf": get_token(request._request)})


@api_view(["POST"])
def sair(request):
    logout(request._request)
    return Response(status=204)


@api_view(["GET"])
def eu(request):
    return Response(resumo(request.user))


@api_view(["GET"])
def usuarios(request):
    """Opções do seletor de dono: o gestor vê a equipe, o atendente vê só a si.
    ?canal=<id>: só quem pode ficar com conversas daquele número (quem tem acesso e os gestores)."""
    if not request.user.eh_gestor:
        return Response([resumo(request.user)])
    pessoas = Usuario.objects.filter(is_active=True, is_staff=False, is_superuser=False)
    canal = request.query_params.get("canal", "")
    if canal:
        try:
            uuid.UUID(canal)
        except ValueError:
            return Response([])
        pessoas = pessoas.filter(Q(canais__id=canal) | Q(papel=Usuario.Papel.GESTOR)).distinct()
    return Response([resumo(u) for u in pessoas.order_by("first_name", "username")])
