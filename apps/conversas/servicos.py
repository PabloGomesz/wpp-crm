import logging
from datetime import datetime, timezone as tz

from django.core.files.base import ContentFile
from django.db import transaction
from django.utils import timezone

from apps.canais import openwa
from apps.canais.models import Canal
from apps.contatos.models import Contato
from apps.contatos.servicos import obter_contato

from .midia import limpar_mimetype
from .models import Conversa, Mensagem

log = logging.getLogger(__name__)
S = Mensagem.Status

STATUS_OPENWA = {
    "sent": S.ENVIADA,
    "delivered": S.ENTREGUE,
    "read": S.LIDA,
    "played": S.LIDA,
    "failed": S.FALHOU,
}
ORDEM = {S.PENDENTE: 0, S.FALHOU: 1, S.ENVIADA: 2, S.ENTREGUE: 3, S.LIDA: 4}


class MensagemDesconhecida(Exception):
    pass


class NaoPodeEnviar(Exception):
    pass


def _individual(dados):
    chat = dados.get("chatId") or ""
    return (
        not dados.get("isGroup")
        and not dados.get("isStatusBroadcast")
        and chat.endswith(("@c.us", "@lid"))
    )


def _avancar(atual, novo):
    """O status só anda para a frente: um aviso atrasado não desfaz um 'lida'."""
    if novo == S.FALHOU:
        return S.FALHOU if atual in (S.PENDENTE, S.ENVIADA) else atual
    return novo if ORDEM[novo] > ORDEM.get(atual, 99) else atual


def completar_telefone(canal, dados):
    """Descobre o telefone quando o WhatsApp só informou o ID oculto (@lid)."""
    if not _individual(dados) or not dados["chatId"].endswith("@lid"):
        return dados
    telefone = None if dados.get("fromMe") else dados.get("senderPhone")
    if not telefone:
        try:
            telefone = openwa.telefone_do_lid(canal.sessao_id, dados["chatId"])
        except openwa.OpenWAErro as e:
            log.warning("Não foi possível descobrir o telefone de um contato: %s", e)
    return {**dados, "telefone_resolvido": telefone}


@transaction.atomic
def obter_conversa(canal, contato):
    # Toda conversa nova chega sem dono: quem tem o número liberado pega.
    Conversa.objects.get_or_create(canal=canal, contato=contato)
    return Conversa.objects.select_for_update().get(canal=canal, contato=contato)


@transaction.atomic
def registrar_do_whatsapp(canal, dados):
    """Grava uma mensagem recebida, ou uma enviada (pelo CRM ou pelo celular)."""
    # hdCopyOf: cópia em HD de uma foto que já chegou como mensagem própria.
    if not _individual(dados) or not dados.get("id") or dados.get("hdCopyOf"):
        return None
    chat, minha = dados["chatId"], bool(dados.get("fromMe"))
    if chat.endswith("@lid"):
        ids = {"lid": chat, "telefone": dados.get("telefone_resolvido")}
    else:
        ids = {"telefone": chat.split("@")[0]}
    # Em mensagem enviada por nós, o nome que vem é o do atendente.
    perfil = {} if minha else dados.get("contact") or {}
    agenda = perfil.get("name")
    nome, origem = (agenda, Contato.Origem.AGENDA) if agenda else (perfil.get("pushName"), Contato.Origem.PERFIL)

    conversa = obter_conversa(canal, obter_contato(nome=nome, origem=origem, **ids))
    arquivo = dados.get("media") or {}
    citacao = dados.get("quotedMessage") or {}
    citada = conversa.mensagens.filter(id_externo=citacao["id"]).first() if citacao.get("id") else None
    quando = datetime.fromtimestamp(dados["timestamp"], tz.utc)
    mensagem, nova = Mensagem.objects.get_or_create(
        conversa=conversa,
        id_externo=dados["id"],
        defaults={
            "direcao": Mensagem.Direcao.SAIDA if minha else Mensagem.Direcao.ENTRADA,
            "tipo": dados.get("type") or "text",
            "texto": dados.get("body") or "",
            "mimetype": limpar_mimetype(arquivo["mimetype"]) if arquivo.get("mimetype") else "",
            "nome_arquivo": (arquivo.get("filename") or "")[:255],
            "tamanho": arquivo.get("sizeBytes"),
            "status": S.ENVIADA if minha else S.RECEBIDA,
            "citada": citada,
            "citada_texto": (citacao.get("body") or "Mensagem") if citacao else "",
            "enviada_em": quando,
        },
    )
    if nova:
        conversa.ultima_mensagem_em = max(filter(None, [conversa.ultima_mensagem_em, quando]))
        if minha:
            conversa.nao_lidas = 0
        else:
            conversa.nao_lidas += 1
            conversa.arquivada = False
        conversa.save(update_fields=["ultima_mensagem_em", "nao_lidas", "arquivada"])
        conversa.tocar()
    return mensagem


@transaction.atomic
def atualizar_status(canal, dados):
    novo = STATUS_OPENWA.get(dados.get("status"))
    chat = dados.get("chatId") or ""
    if novo is None or (chat and not chat.endswith(("@c.us", "@lid"))):
        return
    mensagem = _achar(canal, dados.get("id") or dados.get("messageId"))
    if mensagem.direcao == Mensagem.Direcao.SAIDA:
        mensagem.status = _avancar(mensagem.status, novo)
        mensagem.save(update_fields=["status"])
        mensagem.conversa.tocar()


def _achar(canal, id_externo):
    mensagem = (
        Mensagem.objects.select_for_update(of=["self"])
        .select_related("conversa")
        .filter(conversa__canal=canal, id_externo=id_externo or "")
        .first()
    )
    if mensagem is None:
        raise MensagemDesconhecida
    return mensagem


@transaction.atomic
def editar(canal, dados):
    if not _individual(dados):
        return
    mensagem = _achar(canal, dados.get("messageId"))
    quando = datetime.fromtimestamp(dados["timestamp"], tz.utc)
    texto = dados.get("body") or ""
    if (mensagem.editada_em and mensagem.editada_em > quando) or texto == mensagem.texto:
        return  # aviso atrasado ou repetido
    if mensagem.editada_em is None:
        mensagem.texto_original = mensagem.texto
    mensagem.texto, mensagem.editada_em = texto, quando
    mensagem.save(update_fields=["texto", "texto_original", "editada_em"])
    mensagem.conversa.tocar()


@transaction.atomic
def apagar(canal, dados):
    if not _individual(dados):
        return
    mensagem = _achar(canal, dados.get("revokedId") or dados.get("id"))
    if mensagem.apagada_em is None:
        mensagem.apagada_em = timezone.now()
        mensagem.save(update_fields=["apagada_em"])
        mensagem.conversa.tocar()


@transaction.atomic
def reagir(canal, dados):
    if not _individual(dados):
        return
    mensagem = _achar(canal, dados.get("messageId"))
    if isinstance(dados.get("reactions"), dict):
        reacoes = dados["reactions"]  # já vem com as reações de todos
    else:
        reacoes = {**mensagem.reacoes, dados["senderId"]: dados.get("reaction")}
    mensagem.reacoes = {quem: emoji for quem, emoji in reacoes.items() if emoji}
    mensagem.save(update_fields=["reacoes"])
    mensagem.conversa.tocar()


def escolher_canal(usuario, canal_id=None):
    """Por qual número sai a conversa nova: o escolhido, ou o único liberado para a pessoa."""
    canais = Canal.objects.do_usuario(usuario).filter(arquivado=False)
    if canal_id:
        canal = canais.filter(pk=canal_id).first()
        if canal is None:
            raise NaoPodeEnviar("Este número não está liberado para você.")
        return canal
    conectados = list(canais.filter(status=Canal.Status.CONECTADO)[:2])
    if not conectados:
        raise NaoPodeEnviar("Você não tem um número de WhatsApp conectado. Peça ao admin para liberar um.")
    if len(conectados) > 1:
        raise NaoPodeEnviar("Escolha por qual número a conversa vai sair.")
    return conectados[0]


def iniciar_conversa(usuario, telefone, nome="", canal=None):
    """Abre conversa com um número novo pelo número escolhido. Quem abre fica sendo o dono."""
    canal = escolher_canal(usuario, canal)
    _exigir_conectado(canal)
    confirmado = openwa.verificar_numero(canal.sessao_id, telefone)
    if confirmado is None:
        raise NaoPodeEnviar("Este número não tem WhatsApp.")
    try:
        lid = openwa.lid_do_telefone(canal.sessao_id, confirmado)
    except openwa.OpenWAErro:
        lid = None  # se faltar, o contato é unido quando a resposta chegar
    with transaction.atomic():
        contato = obter_contato(telefone=confirmado, lid=lid, nome=nome, origem=Contato.Origem.MANUAL)
        conversa = obter_conversa(canal, contato)
        if conversa.dono_id is None:
            conversa.dono = usuario
            conversa.save(update_fields=["dono"])
            conversa.tocar()
        return conversa


def _exigir_conectado(canal):
    if canal is None or not canal.sessao_id or canal.status != Canal.Status.CONECTADO:
        raise NaoPodeEnviar("O número de WhatsApp desta conversa não está conectado.")


def _id_citada(citada):
    return citada.id_externo if citada else None


def enviar_texto(conversa, autor, texto, citada=None):
    return _enviar(
        conversa,
        {"autor": autor, "texto": texto, "citada": citada},
        lambda sessao, chat, chave: openwa.enviar_texto(
            sessao, chat, texto, chave, citada=_id_citada(citada)
        ),
    )


def enviar_arquivo(conversa, autor, tipo, conteudo, mimetype, nome="", legenda="", citada=None):
    return _enviar(
        conversa,
        {
            "autor": autor,
            "tipo": tipo,
            "texto": legenda,
            "arquivo": ContentFile(conteudo, name="arquivo"),
            "mimetype": mimetype,
            "nome_arquivo": nome,
            "tamanho": len(conteudo),
            "citada": citada,
        },
        lambda sessao, chat, chave: openwa.enviar_arquivo(
            sessao, chat, tipo, conteudo, mimetype, chave,
            nome=nome, legenda=legenda, citada=_id_citada(citada),
        ),
    )


def _enviar(conversa, campos, chamar):
    canal = conversa.canal
    _exigir_conectado(canal)
    with transaction.atomic():
        agora = timezone.now()
        mensagem = Mensagem.objects.create(
            conversa=conversa,
            direcao=Mensagem.Direcao.SAIDA,
            **campos,
            status=S.PENDENTE,
            enviada_em=agora,
        )
        Conversa.objects.filter(pk=conversa.pk).update(ultima_mensagem_em=agora, nao_lidas=0)
        conversa.tocar()

    try:
        resposta = chamar(canal.sessao_id, conversa.contato.chat_id, str(mensagem.uuid))
    except openwa.OpenWASemResposta as e:
        # Pode ter sido enviada: fica pendente em vez de "falhou" para ninguém reenviar às cegas.
        mensagem.erro = f"{e} Confira no celular antes de reenviar."
        mensagem.save(update_fields=["erro"])
        conversa.tocar()
        return mensagem
    except openwa.OpenWAErro as e:
        mensagem.status, mensagem.erro = S.FALHOU, str(e)
        if e.status == 404 and mensagem.citada_id:
            mensagem.erro = "O WhatsApp não tem mais a mensagem citada. Envie sem citar."
        mensagem.save(update_fields=["status", "erro"])
        conversa.tocar()
        return mensagem
    return _confirmar_envio(mensagem, resposta["messageId"])


@transaction.atomic
def _confirmar_envio(mensagem, id_externo):
    Conversa.objects.select_for_update().filter(pk=mensagem.conversa_id).first()
    mensagem.refresh_from_db()
    # O aviso "message.sent" pode ter chegado antes desta resposta e criado uma cópia.
    copia = (
        Mensagem.objects.filter(conversa_id=mensagem.conversa_id, id_externo=id_externo)
        .exclude(pk=mensagem.pk)
        .first()
    )
    mensagem.status = _avancar(mensagem.status, S.ENVIADA)
    if copia:
        mensagem.status = _avancar(mensagem.status, copia.status)
        if copia.arquivo:
            transaction.on_commit(lambda: copia.arquivo.storage.delete(copia.arquivo.name))
        copia.delete()
    mensagem.id_externo = id_externo
    mensagem.save(update_fields=["status", "id_externo"])
    mensagem.conversa.tocar()
    return mensagem
