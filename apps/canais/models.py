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


class Canal(models.Model):
    """O número de WhatsApp de um atendente (uma sessão no OpenWA)."""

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
    atendente = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="canal"
    )
    sessao_id = models.CharField(max_length=64, blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.CRIADO)
    telefone = models.CharField(max_length=20, blank=True)
    ultimo_erro = models.TextField(blank=True)
    # Ligado quando o número conecta; desligado quando o atendente desconecta de propósito.
    monitorar = models.BooleanField(default=False)
    caiu_em = models.DateTimeField(null=True, blank=True)
    verificado_em = models.DateTimeField(null=True, blank=True)
    webhook_segredo = models.CharField(max_length=64, default=gerar_segredo, editable=False)
    criado_em = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name_plural = "canais"

    def __str__(self):
        return f"{self.atendente} ({self.telefone or 'sem número'})"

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
