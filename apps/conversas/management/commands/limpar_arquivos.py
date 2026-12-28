from django.core.management.base import BaseCommand
from django.db.models import Count, Sum

from apps.conversas import limpeza


class Command(BaseCommand):
    help = "Apaga os arquivos de conversas que passaram do prazo (MIDIA_DIAS e DOCUMENTOS_DIAS no .env)."

    def add_arguments(self, parser):
        parser.add_argument("--simular", action="store_true", help="só mostra o que seria apagado")

    def handle(self, *args, simular, **opcoes):
        if simular:
            r = limpeza.vencidos().aggregate(n=Count("id"), t=Sum("tamanho"))
            self.stdout.write(f"Seriam apagados {r['n']} arquivos ({(r['t'] or 0) / 1024**2:.1f} MB).")
            return
        total = bytes_ = 0
        while True:
            quantos, tamanho = limpeza.limpar()
            total, bytes_ = total + quantos, bytes_ + tamanho
            if not quantos:
                break
        self.stdout.write(f"{total} arquivos apagados ({bytes_ / 1024**2:.1f} MB).")
