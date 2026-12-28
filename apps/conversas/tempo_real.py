"""Avisos em tempo real por SSE (o navegador usa EventSource).

Um vigia por processo consulta o banco uma vez por segundo e avisa todas as telas abertas nele.
Pelo banco, funciona com vários processos e com o verificador, sem precisar de Redis.
O aviso só diz *o que* mudou; a tela busca os dados pela API, que confere a permissão.
"""

import json
import logging
import queue
import threading
import time
from datetime import timedelta

from django.db import DatabaseError, connection
from django.utils import timezone

from apps.canais.models import Canal

from .models import Conversa

log = logging.getLogger(__name__)

INTERVALO = 1
JANELA = timedelta(seconds=60)  # bem maior que qualquer transação nossa
MANTER_VIVO = 15
DURACAO = 600  # o navegador reconecta sozinho; assim a permissão é conferida de novo
MAXIMO_POR_PROCESSO = 50  # sobra thread para as requisições normais (veja o Dockerfile)


class Lotado(Exception):
    pass


def liberar_conexao():
    """Uma tela aberta fica parada quase o tempo todo: não deve prender conexão com o banco."""
    if not connection.in_atomic_block:
        connection.close()


class Vigia:
    def __init__(self):
        self.trava = threading.Lock()
        self.telas = set()
        self.rodando = False
        self.versoes, self.canais = {}, {}

    def ler(self):
        """Devolve (conversas, canais) que mudaram desde a última leitura."""
        versoes = dict(
            Conversa.objects.filter(atualizada_em__gte=timezone.now() - JANELA).values_list("id", "versao")
        )
        canais = {c[0]: c for c in Canal.objects.values_list("id", "status", "telefone", "caiu_em", "ultimo_erro")}
        mudaram = {i for i, v in versoes.items() if self.versoes.get(i) != v}
        canais_mudaram = {i for i, c in canais.items() if self.canais.get(i) != c}
        self.versoes, self.canais = versoes, canais
        return mudaram, canais_mudaram

    def entrar(self):
        fila = queue.SimpleQueue()
        with self.trava:
            if len(self.telas) >= MAXIMO_POR_PROCESSO:
                raise Lotado
            if not self.rodando:
                self.ler()  # ponto de partida, antes de a tela carregar os dados
                self.rodando = True
                threading.Thread(target=self.vigiar, name="vigia-conversas", daemon=True).start()
            self.telas.add(fila)
        return fila

    def sair(self, fila):
        with self.trava:
            self.telas.discard(fila)

    def vigiar(self):
        while True:
            time.sleep(INTERVALO)
            with self.trava:
                if not self.telas:
                    self.rodando = False
                    connection.close()
                    return
                try:
                    novidades = self.ler()
                except DatabaseError as e:
                    log.warning("Tempo real: banco indisponível, tento de novo: %s", e)
                    connection.close()
                    continue
                if any(novidades):
                    for fila in self.telas:
                        fila.put(novidades)


vigia = Vigia()


def evento(nome, dados):
    return f"event: {nome}\ndata: {json.dumps(dados)}\n\n"


def visiveis(usuario, conversas, canais):
    """Só avisa o usuário sobre o que ele pode ver."""
    eventos = []
    if conversas:
        ids = list(
            Conversa.objects.visiveis_para(usuario).filter(id__in=conversas).values_list("id", flat=True)
        )
        if ids:
            eventos.append(evento("conversas", {"ids": ids}))
    if canais:
        qs = Canal.objects.filter(id__in=canais)
        if usuario.eh_gestor or qs.filter(atendente=usuario).exists():
            eventos.append(evento("canais", {}))
    liberar_conexao()
    return eventos


def transmitir(usuario, fila):
    fim = time.monotonic() + DURACAO
    try:
        # "ola" manda a tela carregar tudo: cobre o que mudou enquanto ela estava desconectada.
        yield "retry: 3000\n" + evento("ola", {})
        while time.monotonic() < fim:
            try:
                conversas, canais = fila.get(timeout=MANTER_VIVO)
            except queue.Empty:
                yield ": vivo\n\n"
                continue
            yield from visiveis(usuario, conversas, canais)
    finally:
        vigia.sair(fila)
