from rest_framework.authentication import SessionAuthentication


class Sessao(SessionAuthentication):
    """Responde 401 a quem não entrou, para a tela saber que deve pedir outro passe (403 é sem permissão)."""

    def authenticate(self, request):
        resultado = super().authenticate(request)
        if resultado:
            # Leads que a pessoa cuida no CRM, guardados na entrada (veja core/passe.py).
            resultado[0].crm_leads = tuple(request._request.session.get("crm_leads", ()))
        return resultado

    def authenticate_header(self, request):
        return "Sessao"
