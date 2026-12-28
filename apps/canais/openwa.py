"""Único arquivo que conhece a API HTTP do OpenWA (v0.42.0)."""

import base64
from urllib.parse import quote, urlsplit

import requests
from django.conf import settings
from urllib3.exceptions import HTTPError

FOTO_MAXIMA = 2 * 1024 * 1024


class OpenWAErro(Exception):
    def __init__(self, mensagem, status=None):
        super().__init__(mensagem)
        self.status = status


class OpenWALimite(OpenWAErro):
    """Consultas demais em pouco tempo. Não diz nada sobre o número: ele pode estar ótimo."""


class OpenWASemResposta(OpenWAErro):
    """Não sabemos se o OpenWA executou o pedido."""


def _requisitar(metodo, caminho, *, timeout=20, **kwargs):
    headers = {"X-API-Key": settings.OPENWA_API_KEY, **kwargs.pop("headers", {})}
    try:
        r = requests.request(
            metodo, f"{settings.OPENWA_URL}/api{caminho}", headers=headers, timeout=timeout, **kwargs
        )
    except requests.ConnectTimeout as e:
        raise OpenWAErro("O serviço de WhatsApp (OpenWA) está fora do ar.") from e
    except requests.ConnectionError as e:
        # Conexão recusada: nada foi enviado. Queda no meio: não dá para saber.
        if "NewConnectionError" in repr(e):
            raise OpenWAErro("O serviço de WhatsApp (OpenWA) está fora do ar.") from e
        raise OpenWASemResposta("O OpenWA encerrou a conexão sem responder.") from e
    except requests.RequestException as e:
        raise OpenWASemResposta("O OpenWA não respondeu a tempo.") from e

    if r.status_code == 429:
        raise OpenWALimite("Muitos pedidos ao WhatsApp em pouco tempo. Tente de novo em instantes.", 429)
    if not r.ok:
        try:
            corpo = r.json()
        except ValueError:
            corpo = None
        detalhe = corpo.get("message") if isinstance(corpo, dict) else None
        if isinstance(detalhe, list):
            detalhe = "; ".join(map(str, detalhe))
        raise OpenWAErro(detalhe or f"O OpenWA respondeu com erro {r.status_code}.", r.status_code)
    return r


def _chamar(*args, **kwargs):
    r = _requisitar(*args, **kwargs)
    return r.json() if r.content else None


def criar_sessao(nome):
    return _chamar("POST", "/sessions", json={"name": nome})


def listar_sessoes():
    return _chamar("GET", "/sessions")


def buscar_sessao_por_nome(nome):
    return next((s for s in listar_sessoes() if s["name"] == nome), None)


def obter_sessao(sessao_id):
    return _chamar("GET", f"/sessions/{sessao_id}")


def iniciar_sessao(sessao_id):
    return _chamar("POST", f"/sessions/{sessao_id}/start", timeout=60)


def sair_da_sessao(sessao_id):
    return _chamar("POST", f"/sessions/{sessao_id}/logout", timeout=60)


def obter_qr(sessao_id):
    """Imagem do QR code como data URL, ou None se ainda não estiver pronta."""
    try:
        return _chamar("GET", f"/sessions/{sessao_id}/qr")["qrCode"]
    except OpenWAErro as e:
        if e.status in (400, 404, 409):
            return None
        raise


def listar_webhooks(sessao_id):
    return _chamar("GET", f"/sessions/{sessao_id}/webhooks")


def criar_webhook(sessao_id, url, segredo, eventos):
    return _chamar(
        "POST",
        f"/sessions/{sessao_id}/webhooks",
        json={"url": url, "secret": segredo, "events": eventos, "retryCount": 5},
    )


def atualizar_webhook(sessao_id, webhook_id, eventos):
    return _chamar("PUT", f"/sessions/{sessao_id}/webhooks/{webhook_id}", json={"events": eventos})


def remover_webhook(sessao_id, webhook_id):
    return _chamar("DELETE", f"/sessions/{sessao_id}/webhooks/{webhook_id}")


def enviar_texto(sessao_id, chat_id, texto, chave, citada=None):
    return _chamar(
        "POST",
        f"/sessions/{sessao_id}/messages/send-text",
        json={"chatId": chat_id, "text": texto} | ({"quotedMessageId": citada} if citada else {}),
        headers={"Idempotency-Key": chave},
        timeout=45,
    )


def enviar_arquivo(sessao_id, chat_id, tipo, conteudo, mimetype, chave, *, nome="", legenda="", citada=None):
    """tipo: image, video, audio, voice (mensagem de voz) ou document."""
    corpo = {"chatId": chat_id, "base64": base64.b64encode(conteudo).decode(), "mimetype": mimetype}
    if tipo == "voice":
        corpo |= {"ptt": True, "mimetype": "audio/ogg; codecs=opus"}
    if tipo == "document" and nome:
        corpo["filename"] = nome
    if legenda:
        corpo["caption"] = legenda
    if citada:
        corpo["quotedMessageId"] = citada
    rota = "audio" if tipo == "voice" else tipo
    return _chamar(
        "POST",
        f"/sessions/{sessao_id}/messages/send-{rota}",
        json=corpo,
        headers={"Idempotency-Key": chave},
        timeout=100,
    )


def baixar_midia(sessao_id, chat_id, mensagem_id, timeout):
    """(conteúdo, mimetype), ou None se o OpenWA não tem o arquivo."""
    caminho = f"/sessions/{sessao_id}/messages/{quote(chat_id)}/{quote(mensagem_id, safe='')}/media"
    try:
        r = _requisitar("GET", caminho, timeout=timeout)
    except OpenWAErro as e:
        if e.status == 404:
            return None
        raise
    return r.content, r.headers.get("Content-Type", "")


def verificar_numero(sessao_id, telefone):
    """Telefone como o WhatsApp o conhece (resolve o 9º dígito), ou None se não existir."""
    r = _chamar("GET", f"/sessions/{sessao_id}/contacts/check/{quote(telefone)}")
    if not r["exists"]:
        return None
    return r["whatsappId"].split("@")[0]


def lid_do_telefone(sessao_id, telefone):
    return _chamar("GET", f"/sessions/{sessao_id}/contacts/{quote(telefone)}/lid").get("lid")


def telefone_do_lid(sessao_id, lid):
    r = _chamar("GET", f"/sessions/{sessao_id}/contacts/{quote(lid)}/phone", timeout=5)
    return r.get("phone")


def obter_contato(sessao_id, ids):
    """name (agenda do celular) e pushName (perfil), do primeiro id que o OpenWA conhecer."""
    for contato_id in dict.fromkeys(filter(None, ids)):
        try:
            return _chamar("GET", f"/sessions/{sessao_id}/contacts/{quote(contato_id)}")
        except OpenWAErro as e:
            if e.status != 404:
                raise
    return {}


def foto_do_contato(sessao_id, chat_id):
    """Endereço temporário da foto, ou None se não há foto ou a pessoa a esconde."""
    return _chamar("GET", f"/sessions/{sessao_id}/contacts/{quote(chat_id)}/profile-picture").get("url")


def baixar_foto(url):
    partes = urlsplit(url)
    if partes.scheme != "https" or not (partes.hostname or "").endswith(".whatsapp.net"):
        raise OpenWAErro("Endereço de foto inesperado.")
    try:
        with requests.get(url, timeout=10, stream=True, allow_redirects=False) as r:
            conteudo = r.raw.read(FOTO_MAXIMA + 1) if r.status_code == 200 else b""
    except (requests.RequestException, HTTPError) as e:
        raise OpenWAErro("Não foi possível baixar a foto.") from e
    if not conteudo.startswith(b"\xff\xd8\xff") or len(conteudo) > FOTO_MAXIMA:
        raise OpenWAErro("O WhatsApp não devolveu uma foto válida.")
    return conteudo
