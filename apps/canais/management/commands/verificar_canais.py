import time

from django.core.management.base import BaseCommand
from django.db import DatabaseError, close_old_connections
from django.utils import timezone

from apps.canais.servicos import verificar_todos
from apps.conversas import limpeza


class Command(BaseCommand):
    help = "Confere se os números continuam ativos; de hora em hora, limpa arquivos antigos e olha o disco."

    def add_arguments(self, parser):
        parser.add_argument("--continuo", action="store_true", help="repete até ser interrompido")
        parser.add_argument("--intervalo", type=int, default=60, help="segundos (padrão: 60)")

    def handle(self, *args, continuo, intervalo, **opcoes):
        anteriores, rodada, proxima_limpeza = {}, 0, 0
        while True:
            try:
                if continuo:
                    close_old_connections()  # reconecta se o banco tiver reiniciado
                for canal in verificar_todos(conferir_webhooks=rodada % 30 == 0):
                    # No modo contínuo, só escreve quando algo muda.
                    if anteriores.get(canal.pk) != canal.status:
                        anteriores[canal.pk] = canal.status
                        agora = timezone.localtime().strftime("%d/%m %H:%M:%S")
                        self.stdout.write(
                            f"{agora} {canal}: {canal.get_status_display()} {canal.ultimo_erro}".rstrip()
                        )
                if time.monotonic() >= proxima_limpeza:
                    proxima_limpeza = time.monotonic() + 3600
                    self._cuidar_do_disco()
            except DatabaseError as e:
                if not continuo:
                    raise
                self.stderr.write(f"Banco indisponível, tento de novo: {e}")
            if not continuo:
                return
            rodada += 1
            try:
                time.sleep(max(intervalo, 5))
            except KeyboardInterrupt:
                return

    def _cuidar_do_disco(self):
        quantos, tamanho = limpeza.limpar()
        if quantos:
            self.stdout.write(f"{quantos} arquivos antigos apagados ({tamanho / 1024**2:.1f} MB).")
        disco = limpeza.disco()
        if disco["nivel"] != "ok":
            self.stderr.write(f"Pouco espaço em disco: {disco['livre'] / limpeza.GB:.1f} GB livres.")
