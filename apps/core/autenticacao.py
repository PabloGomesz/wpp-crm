from rest_framework.authentication import SessionAuthentication


class Sessao(SessionAuthentication):
    """Responde 401 a quem não entrou, para a tela saber que deve pedir outro passe (403 é sem permissão)."""

    def authenticate_header(self, request):
        return "Sessao"
