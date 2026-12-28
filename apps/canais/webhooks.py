import hashlib
import hmac
import json
import logging

from django.db import transaction
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from apps.conversas import midia
from apps.conversas import servicos as conversas

from .models import Canal, EventoWebhook
from .openwa import OpenWAErro

log = logging.getLogger(__name__)


def assinatura_valida(canal, request):
    esperada = "sha256=" + hmac.new(
        canal.webhook_segredo.encode(), request.body, hashlib.sha256
    ).hexdigest()
    recebida = request.headers.get("X-OpenWA-Signature", "")
    return hmac.compare_digest(esperada.encode(), recebida.encode())


@csrf_exempt
@require_POST
def openwa(request, canal_id):
    canal = get_object_or_404(Canal, pk=canal_id)
    if not assinatura_valida(canal, request):
        return HttpResponse(status=401)
    try:
        corpo = json.loads(request.body)
        evento, chave, dados = corpo["event"], corpo["idempotencyKey"], corpo["data"]
    except (ValueError, KeyError, TypeError):
        return HttpResponse(status=400)
    if corpo.get("sessionId") != canal.sessao_id:
        return JsonResponse({"ignorado": "sessão antiga"})

    # Consulta de rede: fora da transação.
    if evento in ("message.received", "message.sent"):
        dados = conversas.completar_telefone(canal, dados)

    try:
        with transaction.atomic():
            _, novo = EventoWebhook.objects.get_or_create(canal=canal, evento=evento, chave=chave)
            mensagem = processar(canal, evento, dados) if novo else None
    except conversas.MensagemDesconhecida:
        # O aviso pode ter chegado antes da mensagem: com erro, o OpenWA tenta de novo.
        # Se continuar desconhecida, é uma mensagem anterior à conexão com o CRM.
        tentativa = request.headers.get("X-OpenWA-Retry-Count", "")
        if tentativa.isdecimal() and int(tentativa) >= 2:
            return JsonResponse({"ignorado": "mensagem desconhecida"})
        return HttpResponse(status=409)

    # Já gravada: se o arquivo não vier agora, é baixado quando alguém abrir a conversa.
    if mensagem is not None:
        try:
            midia.garantir_arquivo(mensagem, timeout=6)
        except (OpenWAErro, OSError) as e:  # OSError: disco cheio
            log.warning("Arquivo da mensagem %s fica para depois: %s", mensagem.pk, e)
    return JsonResponse({"ok": True})


def travar(canal):
    return Canal.objects.select_for_update().get(pk=canal.pk)


def processar(canal, evento, dados):
    if evento in ("message.received", "message.sent"):
        return conversas.registrar_do_whatsapp(canal, dados)
    elif evento in ("message.ack", "message.failed"):
        conversas.atualizar_status(canal, dados)
    elif evento == "message.edited":
        conversas.editar(canal, dados)
    elif evento == "message.revoked":
        conversas.apagar(canal, dados)
    elif evento == "message.reaction":
        conversas.reagir(canal, dados)
    elif evento == "session.status" and dados.get("status") in Canal.Status.values:
        travar(canal).mudar_status(dados["status"])
    elif evento == "session.authenticated":
        travar(canal).mudar_status(Canal.Status.CONECTADO, telefone=dados.get("phone") or "")
    elif evento == "session.disconnected":
        log.warning("Canal %s desconectado: %s", canal.pk, dados.get("reason"))
        travar(canal).mudar_status(Canal.Status.DESCONECTADO, str(dados.get("reason") or ""))
