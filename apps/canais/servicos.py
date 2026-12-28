import logging
from datetime import timedelta

from django.conf import settings
from django.urls import reverse
from django.utils import timezone

from . import openwa
from .models import Canal

log = logging.getLogger(__name__)

EVENTOS = [
    "message.received",
    "message.sent",
    "message.ack",
    "message.failed",
    "message.edited",
    "message.revoked",
    "message.reaction",
    "session.status",
    "session.authenticated",
    "session.disconnected",
]
PARADOS = {Canal.Status.CRIADO, Canal.Status.DESCONECTADO, Canal.Status.FALHOU}
CONECTANDO = {Canal.Status.INICIANDO, Canal.Status.QR, Canal.Status.AUTENTICANDO}


def _aplicar(canal, sessao):
    canal.mudar_status(
        sessao["status"],
        sessao.get("lastError") or "",
        sessao_id=sessao["id"],
        telefone=sessao.get("phone") or canal.telefone,
        verificado_em=timezone.now(),
    )
    return canal


def _obter_ou_criar_sessao(canal):
    if canal.sessao_id:
        try:
            return openwa.obter_sessao(canal.sessao_id)
        except openwa.OpenWAErro as e:
            if e.status != 404:
                raise
    # O nome é fixo por canal: repetir o pedido nunca cria uma segunda sessão.
    try:
        return openwa.criar_sessao(canal.nome_sessao)
    except openwa.OpenWAErro as e:
        existente = openwa.buscar_sessao_por_nome(canal.nome_sessao) if e.status == 409 else None
        if existente is None:
            raise
        return existente


def _garantir_webhook(canal):
    url = settings.WEBHOOK_BASE_URL + reverse("webhook_openwa", args=[canal.id])
    existe = False
    for w in openwa.listar_webhooks(canal.sessao_id):
        if w["url"] == url and w["active"] and not existe:
            existe = True
            if set(w["events"]) != set(EVENTOS):
                openwa.atualizar_webhook(canal.sessao_id, w["id"], EVENTOS)
        else:
            openwa.remover_webhook(canal.sessao_id, w["id"])
    if not existe:
        openwa.criar_webhook(canal.sessao_id, url, canal.webhook_segredo, EVENTOS)


def conectar(usuario):
    canal, _ = Canal.objects.get_or_create(atendente=usuario)
    _aplicar(canal, _obter_ou_criar_sessao(canal))
    # Antes de iniciar, para nenhum evento se perder.
    _garantir_webhook(canal)
    if canal.status in PARADOS:
        try:
            openwa.iniciar_sessao(canal.sessao_id)
        except openwa.OpenWAErro as e:
            if e.status != 400:  # 400: já estava iniciada
                raise
    return sincronizar(canal)


def sincronizar(canal):
    if not canal.sessao_id:
        return canal
    try:
        return _aplicar(canal, openwa.obter_sessao(canal.sessao_id))
    except openwa.OpenWAErro as e:
        if e.status != 404:
            raise
        return _sessao_sumiu(canal)


def _sessao_sumiu(canal):
    canal.mudar_status(
        Canal.Status.DESCONECTADO,
        "A sessão não existe mais. Conecte o número de novo.",
        sessao_id="",
        verificado_em=timezone.now(),
    )
    return canal


def sincronizar_para_tela(canal):
    """Os webhooks já mantêm o status em dia: só consulta o OpenWA de vez em quando."""
    espera = timedelta(seconds=4 if canal.status in CONECTANDO else 45)
    if canal.verificado_em and timezone.now() - canal.verificado_em < espera:
        return canal
    try:
        return sincronizar(canal)
    except openwa.OpenWALimite:
        return canal


def desconectar(canal):
    if not canal.sessao_id:
        return canal
    try:
        openwa.sair_da_sessao(canal.sessao_id)
    except openwa.OpenWAErro:
        # Sem aparelho vinculado (QR ainda na tela), o OpenWA para a sessão mas responde erro.
        if sincronizar(canal).status not in PARADOS:
            raise
    else:
        sincronizar(canal)
    canal.monitorar, canal.caiu_em = False, None
    canal.save(update_fields=["monitorar", "caiu_em"])
    return canal


def verificar_todos(conferir_webhooks=True):
    """Confere no OpenWA se os números estão ativos, com uma única consulta para todos."""
    canais = list(Canal.objects.filter(monitorar=True).select_related("atendente"))
    if not canais:
        return []
    try:
        sessoes = {s["id"]: s for s in openwa.listar_sessoes()}
    except openwa.OpenWALimite as e:
        log.warning("Verificação adiada: %s", e)
        return []
    except openwa.OpenWAErro as e:
        for canal in canais:
            canal.mudar_status(Canal.Status.DESCONECTADO, str(e), verificado_em=timezone.now())
        return canais
    for canal in canais:
        if canal.sessao_id in sessoes:
            _aplicar(canal, sessoes[canal.sessao_id])
            if conferir_webhooks:
                _conferir_webhook(canal)
        else:
            _sessao_sumiu(canal)
    return canais


def _conferir_webhook(canal):
    try:
        _garantir_webhook(canal)  # sem ele, o número conectado não recebe nada
    except openwa.OpenWAErro as e:
        log.warning("Não consegui conferir o webhook do canal %s: %s", canal.pk, e)
