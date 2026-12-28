"""Arquivos das mensagens: baixar do OpenWA, preparar envio e entregar ao navegador."""

import logging
import mimetypes
import re
import subprocess
import tempfile
from pathlib import Path

from django.core.files.base import ContentFile
from django.http import FileResponse, HttpResponse

from apps.canais import openwa

from .models import Mensagem

log = logging.getLogger(__name__)

# O envio vai em base64 e o OpenWA aceita pedidos de até 25 MB (cerca de 18 MB de arquivo).
TAMANHO_MAXIMO = 16 * 1024 * 1024

TIPO_POR_MIMETYPE = {
    "image/jpeg": "image",
    "image/png": "image",
    "image/webp": "image",
    "video/mp4": "video",
    "video/3gpp": "video",
    "audio/mpeg": "audio",
    "audio/mp4": "audio",
    "audio/aac": "audio",
    "audio/ogg": "audio",
}
# Só estes abrem dentro do navegador. O resto (HTML, SVG...) é sempre baixado.
ABRE_NO_NAVEGADOR = set(TIPO_POR_MIMETYPE) | {
    "image/gif", "video/webm", "audio/webm", "audio/wav", "application/pdf",
}  # fmt: skip
# Formato informado ao ffmpeg, para ele nunca adivinhar o conteúdo.
GRAVACAO = {"audio/webm": "matroska", "video/webm": "matroska", "audio/ogg": "ogg", "audio/mp4": "mov"}
PEDACO = 1024 * 1024


class MidiaInvalida(Exception):
    pass


def limpar_mimetype(valor):
    valor = (valor or "").split(";")[0].strip().lower()
    return valor if re.fullmatch(r"[\w.+-]+/[\w.+-]+", valor) else "application/octet-stream"


def converter_voz(conteudo, mimetype):
    """O WhatsApp só toca mensagem de voz em OGG/Opus; cada navegador grava num formato."""
    formato = GRAVACAO.get(limpar_mimetype(mimetype))
    if formato is None:
        raise MidiaInvalida("Formato de gravação não suportado.")
    with tempfile.TemporaryDirectory() as pasta:
        entrada, saida = Path(pasta, "entrada"), Path(pasta, "saida.ogg")
        entrada.write_bytes(conteudo)
        comando = [
            "ffmpeg", "-v", "error", "-nostdin", "-protocol_whitelist", "file", "-f", formato,
            "-i", str(entrada), "-vn", "-map_metadata", "-1",
            # O navegador grava com início um pouco antes do zero. Sem zerar, o OGG sai inválido:
            # toca no computador, mas o WhatsApp do celular recusa.
            "-af", "aresample=async=1:first_pts=0",
            "-ac", "1", "-ar", "48000", "-c:a", "libopus", "-application", "voip", "-b:a", "32k",
            str(saida),
        ]  # fmt: skip
        try:
            subprocess.run(comando, check=True, capture_output=True, timeout=30)
        except FileNotFoundError as e:
            raise MidiaInvalida("O servidor está sem o ffmpeg, necessário para áudio gravado.") from e
        except subprocess.SubprocessError as e:
            log.warning("ffmpeg falhou: %s", getattr(e, "stderr", e))
            raise MidiaInvalida("Não foi possível converter a gravação.") from e
        return saida.read_bytes()


def garantir_arquivo(mensagem, timeout=20):
    """Baixa o arquivo do OpenWA se ainda não estiver aqui. Devolve se ele está disponível."""
    if mensagem.arquivo:
        return True
    if mensagem.arquivo_expirado_em or mensagem.tipo not in Mensagem.TIPOS_COM_ARQUIVO or not mensagem.id_externo:
        return False
    canal, contato = mensagem.conversa.canal, mensagem.conversa.contato
    if not canal.sessao_id:
        return False
    baixado = openwa.baixar_midia(canal.sessao_id, contato.chat_id, mensagem.id_externo, timeout)
    if baixado is None:
        return False
    conteudo, mimetype = baixado
    # Quem recebe vence: outra requisição pode ter baixado, ou a mensagem ter sido unida a outra.
    mensagem.arquivo.save("", ContentFile(conteudo), save=False)
    mensagem.mimetype = mensagem.mimetype or limpar_mimetype(mimetype)
    mensagem.tamanho = len(conteudo)
    gravou = Mensagem.objects.filter(pk=mensagem.pk, arquivo="").update(
        arquivo=mensagem.arquivo.name, mimetype=mensagem.mimetype, tamanho=mensagem.tamanho
    )
    if not gravou:
        mensagem.arquivo.delete(save=False)
        atual = Mensagem.objects.filter(pk=mensagem.pk).first()
        if atual is None:
            return False
        mensagem.arquivo = atual.arquivo
    return True


def resposta_do_arquivo(request, mensagem):
    seguro = mensagem.mimetype in ABRE_NO_NAVEGADOR
    tipo = mensagem.mimetype if seguro else "application/octet-stream"
    arquivo = mensagem.arquivo
    faixa = re.fullmatch(r"bytes=(\d+)-(\d*)", request.headers.get("Range", ""))
    if faixa and seguro:
        # Safari só toca áudio e vídeo assim, e os outros precisam disto para avançar.
        total, inicio = arquivo.size, int(faixa[1])
        if inicio >= total:
            resposta = HttpResponse(status=416, headers={"Content-Range": f"bytes */{total}"})
        else:
            fim = min(int(faixa[2] or total - 1), inicio + PEDACO - 1, total - 1)
            with arquivo.open("rb") as f:
                f.seek(inicio)
                resposta = HttpResponse(f.read(max(fim - inicio + 1, 0)), status=206, content_type=tipo)
            resposta["Content-Range"] = f"bytes {inicio}-{fim}/{total}"
    else:
        resposta = FileResponse(
            arquivo.open("rb"),
            content_type=tipo,
            as_attachment=not seguro or "baixar" in request.GET,
            filename=mensagem.nome_arquivo
            or f"arquivo-{mensagem.pk}{mimetypes.guess_extension(mensagem.mimetype) or ''}",
        )
    resposta["Accept-Ranges"] = "bytes"
    resposta["X-Content-Type-Options"] = "nosniff"
    resposta["Cache-Control"] = "private, no-cache"
    return resposta
