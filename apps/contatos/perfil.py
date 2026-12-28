"""Foto e nome dos contatos, buscados no WhatsApp.

A lista de conversas pede os contatos vencidos e segue sem esperar. Uma única thread por processo
busca um de cada vez, para não encher o WhatsApp de consultas, e avisa as telas pelo tempo real.
"""

import logging
import queue
import threading
import uuid
from datetime import timedelta

from django.core.files.base import ContentFile
from django.db import DatabaseError, close_old_connections, transaction
from django.db.models import Q
from django.utils import timezone

from apps.canais import openwa
from apps.canais.models import Canal

from .models import Contato

log = logging.getLogger(__name__)

VALIDADE = timedelta(days=1)
NOVA_TENTATIVA = timedelta(minutes=10)


def vencido(contato):
    return contato.perfil_em is None or contato.perfil_em < timezone.now() - VALIDADE


def atualizar(contato_id, sessao_id):
    agora = timezone.now()
    # Só um processo ganha a vez de atualizar cada contato.
    vez = Contato.objects.filter(Q(perfil_em=None) | Q(perfil_em__lt=agora - VALIDADE), pk=contato_id)
    if not vez.update(perfil_em=agora):
        return
    contato = Contato.objects.get(pk=contato_id)
    try:
        dados = openwa.obter_contato(sessao_id, [contato.lid, contato.chat_id])
        url = openwa.foto_do_contato(sessao_id, contato.chat_id)
        foto = openwa.baixar_foto(url) if url else None
    except openwa.OpenWAErro as e:
        log.info("Foto e nome do contato %s ficam para depois: %s", contato_id, e)
        Contato.objects.filter(pk=contato_id).update(perfil_em=agora - VALIDADE + NOVA_TENTATIVA)
        return
    _gravar(contato_id, dados, foto)


def _gravar(contato_id, dados, foto):
    gravada, antiga = None, None
    try:
        with transaction.atomic():
            contato = Contato.objects.select_for_update().filter(pk=contato_id).first()
            if contato is None:  # foi unido a outro enquanto buscávamos
                return
            mudou = contato.dar_nome(dados.get("name"), Contato.Origem.AGENDA) or contato.dar_nome(
                dados.get("pushName"), Contato.Origem.PERFIL
            )
            if foto != _ler(contato):
                mudou, antiga = True, contato.foto.name
                contato.foto = ""
                if foto:
                    contato.foto.save(uuid.uuid4().hex, ContentFile(foto), save=False)
                    gravada = contato.foto.name
            if mudou:
                contato.save(update_fields=["nome", "nome_origem", "foto"])
                for conversa in contato.conversas.all():
                    conversa.tocar()
    except Exception:
        if gravada:
            Contato.foto.field.storage.delete(gravada)
        raise
    if antiga:
        Contato.foto.field.storage.delete(antiga)


def _ler(contato):
    if not contato.foto:
        return None
    try:
        with contato.foto.open("rb") as f:
            return f.read()
    except FileNotFoundError:
        return b""


class Fila:
    def __init__(self):
        self.trava = threading.Lock()
        self.itens = queue.SimpleQueue()
        self.esperando = set()
        self.rodando = False

    def pedir(self, conversas):
        """Agenda os contatos vencidos destas conversas. Não espera nem falha."""
        for c in conversas:
            if c.canal.status != Canal.Status.CONECTADO or not c.canal.sessao_id or not vencido(c.contato):
                continue
            with self.trava:
                if c.contato_id in self.esperando:
                    continue
                self.esperando.add(c.contato_id)
                self.itens.put((c.contato_id, c.canal.sessao_id))
                if not self.rodando:
                    self.rodando = True
                    threading.Thread(target=self._trabalhar, name="perfis", daemon=True).start()

    def _trabalhar(self):
        while True:
            contato_id, sessao_id = self.itens.get()
            try:
                close_old_connections()
                atualizar(contato_id, sessao_id)
            except DatabaseError as e:
                log.warning("Banco indisponível ao atualizar um contato: %s", e)
            except Exception:
                log.exception("Falha ao atualizar o contato %s", contato_id)
            finally:
                with self.trava:
                    self.esperando.discard(contato_id)
                close_old_connections()


fila = Fila()
