import secrets
import uuid
from datetime import timedelta

from django.conf import settings
from django.db import models
from django.utils import timezone


# Quedas curtas são normais: o OpenWA reconecta sozinho.
TOLERANCIA = timedelta(minutes=2)


def gerar_segredo():
    return secrets.token_hex(32)


class CanalQuerySet(models.QuerySet):
    def do_usuario(self, usuario):
        """Os números que a pessoa pode ver: o gestor vê todos; os outros, os liberados para eles."""
        return self if usuario.eh_gestor else self.filter(acessos=usuario)


class Canal(models.Model):
    """Um número de WhatsApp (uma sessão no OpenWA). O gestor conecta e libera para quem vai atender."""

    class Status(models.TextChoices):
        # Mesmos nomes usados pelo OpenWA.
        CRIADO = "created", "Criado"
        INICIANDO = "initializing", "Iniciando"
        QR = "qr_ready", "Aguardando leitura do QR code"
        AUTENTICANDO = "authenticating", "Autenticando"
        CONECTADO = "ready", "Conectado"
        ACAO = "action_required", "Precisa de atenção"
        DESCONECTADO = "disconnected", "Desconectado"
        FALHOU = "failed", "Falhou"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    nome = models.CharField(max_length=80, blank=True)
    # Quem vê as conversas deste número. O gestor vê todos os números.
    acessos = models.ManyToManyField(settings.AUTH_USER_MODEL, blank=True, related_name="canais")
    # Fora de uso: some da lista, mas as conversas continuam guardadas.
    arquivado = models.BooleanField(default=False)
    sessao_id = models.CharField(max_length=64, blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.CRIADO)
    telefone = models.CharField(max_length=20, blank=True)
    ultimo_erro = models.TextField(blank=True)
    # Ligado quando o número conecta; desligado quando o gestor desconecta de propósito.
    monitorar = models.BooleanField(default=False)
    caiu_em = models.DateTimeField(null=True, blank=True)
    verificado_em = models.DateTimeField(null=True, blank=True)
    webhook_segredo = models.CharField(max_length=64, default=gerar_segredo, editable=False)
    criado_em = models.DateTimeField(auto_now_add=True)

    objects = CanalQuerySet.as_manager()

    class Meta:
        verbose_name_plural = "canais"

    def __str__(self):
        return self.nome or self.telefone or "Número sem nome"

    def acessivel_por(self, usuario):
        return usuario.eh_gestor or self.acessos.filter(pk=usuario.pk).exists()

    def mudar_status(self, status, erro="", **campos):
        """Único caminho para trocar o status, para a hora da queda nunca ficar errada."""
        self.status, self.ultimo_erro = status, erro
        if status == self.Status.CONECTADO:
            self.monitorar, self.caiu_em = True, None
        elif self.monitorar and self.caiu_em is None:
            self.caiu_em = timezone.now()
        for campo, valor in campos.items():
            setattr(self, campo, valor)
        self.save(update_fields=["status", "ultimo_erro", "monitorar", "caiu_em", *campos])

    @property
    def fora_do_ar(self):
        return bool(
            self.monitorar and self.caiu_em and timezone.now() - self.caiu_em >= TOLERANCIA
        )

    @property
    def nome_sessao(self):
        return f"crm-{self.id}"


class EventoWebhook(models.Model):
    """Eventos já processados. O OpenWA repete entregas; a chave evita duplicar."""

    canal = models.ForeignKey(Canal, on_delete=models.CASCADE)
    evento = models.CharField(max_length=50)
    chave = models.CharField(max_length=255)
    recebido_em = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["canal", "evento", "chave"], name="evento_unico")
        ]
