"""Espaço em disco: apaga arquivos antigos das conversas e avisa quando falta espaço.

Só o arquivo é apagado. A mensagem, a legenda e o nome do arquivo ficam para sempre.
"""

import logging
import shutil
from datetime import timedelta

from django.conf import settings
from django.db.models import Q, Sum
from django.utils import timezone

from .models import Mensagem

log = logging.getLogger(__name__)
GB = 1024**3


def vencidos():
    """Mensagens cujo arquivo passou do prazo. Prazo 0 quer dizer guardar para sempre."""
    prazos = [
        (Q(tipo="document"), settings.DOCUMENTOS_DIAS),
        (~Q(tipo="document"), settings.MIDIA_DIAS),
    ]
    filtro = Q(pk__in=[])
    for tipo, dias in prazos:
        if dias > 0:
            filtro |= tipo & Q(enviada_em__lt=timezone.now() - timedelta(days=dias))
    return Mensagem.objects.filter(filtro).exclude(arquivo="")


def limpar(limite=1000):
    """Apaga até `limite` arquivos vencidos. Devolve (quantos, bytes)."""
    quantos = tamanho = 0
    for m in vencidos().order_by("enviada_em")[:limite]:
        try:
            m.arquivo.storage.delete(m.arquivo.name)
        except OSError as e:
            log.warning("Não consegui apagar o arquivo da mensagem %s: %s", m.pk, e)
            continue
        Mensagem.objects.filter(pk=m.pk).update(arquivo="", arquivo_expirado_em=timezone.now())
        quantos, tamanho = quantos + 1, tamanho + (m.tamanho or 0)
    return quantos, tamanho


def disco():
    pasta = settings.MEDIA_ROOT if settings.MEDIA_ROOT.exists() else settings.BASE_DIR
    uso = shutil.disk_usage(pasta)
    livre = uso.free / GB
    nivel = "critico" if livre < settings.DISCO_CRITICO_GB else "aviso" if livre < settings.DISCO_AVISO_GB else "ok"
    return {"nivel": nivel, "livre": uso.free, "total": uso.total}


def resumo():
    guardados = Mensagem.objects.exclude(arquivo="").aggregate(t=Sum("tamanho"))["t"] or 0
    return disco() | {
        "arquivos": guardados,
        "midia_dias": settings.MIDIA_DIAS,
        "documentos_dias": settings.DOCUMENTOS_DIAS,
    }
