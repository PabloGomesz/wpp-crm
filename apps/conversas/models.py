import uuid

from django.apps import apps
from django.conf import settings
from django.core.validators import RegexValidator
from django.db import models
from django.db.models import F, Q
from django.db.models.functions import Lower
from django.utils import timezone


def _dos_numeros(usuario):
    """Conversas dos números liberados para a pessoa (subconsulta, para não repetir linhas)."""
    acessos = apps.get_model("canais", "Canal").acessos.through.objects.filter(usuario=usuario)
    return Q(canal_id__in=acessos.values("canal_id"))


class ConversaQuerySet(models.QuerySet):
    def da_lista(self, usuario):
        """A lista de atendimento: todas as conversas dos números liberados para a pessoa, e as que são dela."""
        if usuario.eh_gestor:
            return self
        return self.filter(_dos_numeros(usuario) | Q(dono=usuario))

    def visiveis_para(self, usuario):
        """O que a pessoa pode abrir: a lista de atendimento e, só para ler, as conversas dos leads
        que ela cuida no CRM (pré-venda, closer ou CS), para ter o contexto do lead."""
        if usuario.eh_gestor:
            return self
        regra = _dos_numeros(usuario) | Q(dono=usuario)
        leads = getattr(usuario, "crm_leads", ())
        if leads:
            regra |= Q(contato__crm_lead_id__in=leads)
        return self.filter(regra)

    def editaveis_para(self, usuario):
        """Onde a pessoa pode responder, etiquetar, arquivar e marcar como lida: nas suas e nas sem
        dono dos números liberados para ela. Quem responde numa sem dono passa a ser o dono."""
        if usuario.eh_gestor:
            return self
        return self.filter(Q(dono=usuario) | (Q(dono=None) & _dos_numeros(usuario)))

    def tocar(self):
        """Avisa as telas abertas de que algo mudou nestas conversas."""
        self.update(versao=F("versao") + 1, atualizada_em=timezone.now())


class Etiqueta(models.Model):
    """Lista única para toda a equipe: o gestor cria, o atendente marca nas conversas dele."""

    nome = models.CharField(max_length=40)
    cor = models.CharField(
        max_length=7, default="#d9001f", validators=[RegexValidator(r"^#[0-9a-fA-F]{6}\Z", "Use uma cor como #d9001f.")]
    )

    class Meta:
        ordering = [Lower("nome"), "id"]
        constraints = [
            models.UniqueConstraint(
                Lower("nome"), name="etiqueta_nome_unico", violation_error_message="Já existe uma etiqueta com este nome."
            )
        ]

    def __str__(self):
        return self.nome


class Conversa(models.Model):
    canal = models.ForeignKey("canais.Canal", on_delete=models.PROTECT, related_name="conversas")
    contato = models.ForeignKey("contatos.Contato", on_delete=models.PROTECT, related_name="conversas")
    dono = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="conversas"
    )
    etiquetas = models.ManyToManyField(Etiqueta, blank=True, related_name="conversas")
    arquivada = models.BooleanField(default=False)
    nao_lidas = models.PositiveIntegerField(default=0)
    ultima_mensagem_em = models.DateTimeField(null=True, blank=True, db_index=True)
    criada_em = models.DateTimeField(auto_now_add=True)
    # Mudam a cada novidade na conversa; é o que o tempo real observa.
    versao = models.PositiveBigIntegerField(default=0, editable=False)
    atualizada_em = models.DateTimeField(null=True, editable=False, db_index=True)

    objects = ConversaQuerySet.as_manager()

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["canal", "contato"], name="conversa_unica_por_canal")
        ]

    def __str__(self):
        return f"{self.contato} em {self.canal}"

    def tocar(self):
        Conversa.objects.filter(pk=self.pk).tocar()

    def editavel_por(self, usuario, liberados=None):
        """liberados: ids dos números liberados para a pessoa, quando já se sabe (evita uma consulta por conversa)."""
        if usuario.eh_gestor or self.dono_id == usuario.id:
            return True
        if self.dono_id is not None:
            return False
        if liberados is not None:
            return self.canal_id in liberados
        return self.canal.acessos.filter(pk=usuario.pk).exists()

    def pegar(self, usuario):
        """Fica com a conversa se ninguém pegou antes. Devolve se conseguiu (ou se já era dela)."""
        if self.dono_id == usuario.id:
            return True
        if Conversa.objects.filter(pk=self.pk, dono=None).update(dono=usuario):
            self.dono = usuario
            self.tocar()
            return True
        self.refresh_from_db(fields=["dono"])
        return self.dono_id == usuario.id


def caminho_arquivo(mensagem, nome):
    # Nome aleatório e sem extensão: nada do que o cliente mandou vira caminho no disco.
    return timezone.now().strftime("mensagens/%Y/%m/") + uuid.uuid4().hex


class Mensagem(models.Model):
    TIPOS_COM_ARQUIVO = {"image", "video", "audio", "voice", "document", "sticker"}

    class Direcao(models.TextChoices):
        ENTRADA = "entrada", "Recebida"
        SAIDA = "saida", "Enviada"

    class Status(models.TextChoices):
        PENDENTE = "pendente", "Pendente"
        ENVIADA = "enviada", "Enviada"
        ENTREGUE = "entregue", "Entregue"
        LIDA = "lida", "Lida"
        FALHOU = "falhou", "Falhou"
        RECEBIDA = "recebida", "Recebida"

    uuid = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    conversa = models.ForeignKey(Conversa, on_delete=models.CASCADE, related_name="mensagens")
    id_externo = models.CharField("ID no WhatsApp", max_length=255, null=True, blank=True)
    direcao = models.CharField(max_length=10, choices=Direcao.choices)
    # Vazio quando a mensagem foi digitada direto no celular.
    autor = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    tipo = models.CharField(max_length=30, default="text")
    texto = models.TextField(blank=True)
    arquivo = models.FileField(upload_to=caminho_arquivo, blank=True)
    mimetype = models.CharField(max_length=100, blank=True)
    nome_arquivo = models.CharField(max_length=255, blank=True)
    tamanho = models.PositiveBigIntegerField(null=True, blank=True)
    # Quando o arquivo foi apagado por ter passado do prazo. Não é baixado de novo.
    arquivo_expirado_em = models.DateTimeField(null=True, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices)
    citada = models.ForeignKey("self", on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    # Cópia do trecho citado, para quando a mensagem original não está no nosso banco.
    citada_texto = models.TextField(blank=True)
    editada_em = models.DateTimeField(null=True, blank=True)
    texto_original = models.TextField(blank=True)
    # O conteúdo é mantido, mas só o gestor o vê.
    apagada_em = models.DateTimeField(null=True, blank=True)
    reacoes = models.JSONField("reações por pessoa", default=dict, blank=True)
    erro = models.TextField(blank=True)
    enviada_em = models.DateTimeField()

    class Meta:
        verbose_name_plural = "mensagens"
        ordering = ["enviada_em", "id"]
        indexes = [models.Index(fields=["conversa", "enviada_em", "id"])]
        constraints = [
            models.UniqueConstraint(fields=["conversa", "id_externo"], name="mensagem_unica_por_conversa")
        ]
