"""Login vindo do CRM em PHP.

O CRM assina um passe que vale 1 minuto (ação conversas_passe do api.php) e o navegador o troca aqui
por uma sessão curta. Quando ela vence, a tela pede outro passe, e o CRM confere de novo se a pessoa
continua ativa e qual é o papel dela.
"""

import base64
import hashlib
import hmac
import json
import time

from django.conf import settings

from .models import Usuario

GESTORES = {"admin", "lider"}
FOLGA = 60  # segundos de diferença tolerada entre os relógios dos dois servidores
MAXIMO_LEADS = 5000


class PasseInvalido(Exception):
    pass


def abrir(passe):
    segredo = settings.CRM_SEGREDO
    if len(segredo) < 32:
        raise PasseInvalido("O login pelo CRM não está configurado neste servidor.")
    corpo, _, assinatura = passe.partition(".")
    certa = hmac.new(segredo.encode(), corpo.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(certa.encode(), assinatura.encode()):
        raise PasseInvalido("Passe inválido.")
    try:
        dados = json.loads(base64.urlsafe_b64decode(corpo + "=" * (-len(corpo) % 4)))
        crm_id, expira = int(dados["id"]), int(dados["exp"])
        nome, email, papel = str(dados["nome"]), str(dados["email"]), str(dados["papel"])
    except (ValueError, KeyError, TypeError) as e:
        raise PasseInvalido("Passe inválido.") from e
    agora = time.time()
    if dados.get("para") != "conversas" or not agora - FOLGA < expira < agora + 60 + FOLGA:
        raise PasseInvalido("Passe vencido. Se continuar, confira o relógio dos servidores.")
    return {"crm_id": crm_id, "nome": nome, "email": email, "papel": papel, "leads": _leads(dados.get("leads", []))}


def _leads(valor):
    """IDs dos leads que a pessoa cuida no CRM. Dão acesso, só de leitura, às conversas desses leads."""
    if not isinstance(valor, list) or len(valor) > MAXIMO_LEADS:
        raise PasseInvalido("Passe inválido.")
    ids = {str(v) for v in valor if isinstance(v, (int, str)) and not isinstance(v, bool)}
    return sorted(i for i in ids if i.isdecimal() and len(i) <= 64)


def usuario_do_passe(passe):
    dados = abrir(passe)
    usuario, _ = Usuario.objects.get_or_create(
        crm_id=str(dados["crm_id"]), defaults={"username": f"crm-{dados['crm_id']}", "password": "!"}
    )
    # O CRM nunca abre a administração daqui: quem tem acesso a ela entra com a senha própria.
    if usuario.is_staff or usuario.is_superuser:
        raise PasseInvalido("Este usuário é administrador das conversas e entra por /login/.")
    if not usuario.is_active:
        raise PasseInvalido("Usuário desativado nas conversas.")
    usuario.first_name, usuario.last_name = dados["nome"][:150], ""
    usuario.email = dados["email"][:254]
    usuario.papel = Usuario.Papel.GESTOR if dados["papel"] in GESTORES else Usuario.Papel.ATENDENTE
    usuario.save(update_fields=["first_name", "last_name", "email", "papel"])
    usuario.crm_leads = tuple(dados["leads"])
    return usuario
