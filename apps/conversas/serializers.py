from rest_framework import serializers

from apps.contatos.servicos import normalizar_telefone
from apps.core.models import Usuario

from .midia import TAMANHO_MAXIMO, TIPO_POR_MIMETYPE, limpar_mimetype
from .models import Conversa, Etiqueta, Mensagem

ROTULOS = {
    "image": "Foto",
    "video": "Vídeo",
    "audio": "Áudio",
    "voice": "Mensagem de voz",
    "document": "Documento",
    "sticker": "Figurinha",
    "location": "Localização",
    "contact": "Contato",
    "poll": "Enquete",
    "call": "Ligação",
}


class MensagemSerializer(serializers.ModelSerializer):
    autor = serializers.CharField(source="autor.nome", default=None)
    rotulo = serializers.SerializerMethodField()
    arquivo = serializers.SerializerMethodField()
    citada = serializers.SerializerMethodField()
    reacoes = serializers.SerializerMethodField()
    arquivo_expirado = serializers.BooleanField(source="arquivo_expirado_em")
    apagada = serializers.BooleanField(source="apagada_em")
    editada = serializers.BooleanField(source="editada_em")

    class Meta:
        model = Mensagem
        fields = [
            "id", "direcao", "autor", "tipo", "rotulo", "texto", "arquivo", "status", "erro",
            "enviada_em", "citada", "reacoes", "apagada", "editada", "texto_original", "arquivo_expirado",
        ]  # fmt: skip

    def _oculta(self, m):
        """Só o gestor vê o conteúdo de mensagens apagadas."""
        usuario = getattr(self.context.get("request"), "user", None)
        return bool(m.apagada_em) and not getattr(usuario, "eh_gestor", False)

    def to_representation(self, m):
        dados = super().to_representation(m)
        if self._oculta(m):
            dados |= {"texto": "", "texto_original": "", "arquivo": None, "citada": None, "reacoes": []}
        return dados

    def get_citada(self, m):
        if m.citada:
            c = m.citada
            if self._oculta(c):
                return {"id": c.pk, "direcao": c.direcao, "texto": "Mensagem apagada"}
            return {"id": c.pk, "direcao": c.direcao, "texto": c.texto[:200] or self.get_rotulo(c)}
        return {"id": None, "direcao": None, "texto": m.citada_texto[:200]} if m.citada_texto else None

    def get_reacoes(self, m):
        return list(m.reacoes.values())

    def get_rotulo(self, m):
        return ROTULOS.get(m.tipo, "Mensagem não suportada" if m.tipo != "text" else "")

    def get_arquivo(self, m):
        if m.tipo not in Mensagem.TIPOS_COM_ARQUIVO or m.arquivo_expirado_em:
            return None
        return {
            "url": f"/api/mensagens/{m.pk}/arquivo/",
            "mimetype": m.mimetype,
            "nome": m.nome_arquivo,
            "tamanho": m.tamanho,
        }


class EtiquetaSerializer(serializers.ModelSerializer):
    class Meta:
        model = Etiqueta
        fields = ["id", "nome", "cor"]

    def validate_nome(self, nome):
        if Etiqueta.objects.filter(nome__iexact=nome).exclude(pk=getattr(self.instance, "pk", None)).exists():
            raise serializers.ValidationError("Já existe uma etiqueta com este nome.")
        return nome


class ConversaSerializer(serializers.ModelSerializer):
    contato = serializers.SerializerMethodField()
    dono = serializers.SerializerMethodField()
    canal = serializers.SerializerMethodField()
    previa = serializers.SerializerMethodField()
    # De quem foi a última mensagem ("entrada" ou "saida"): a tela do CRM separa quem precisa de resposta.
    previa_direcao = serializers.CharField(read_only=True, default=None)
    etiquetas = EtiquetaSerializer(many=True)
    somente_leitura = serializers.SerializerMethodField()
    # Sem dono e num número liberado para a pessoa: ela pode pegar (ou responder, o que também pega).
    pode_pegar = serializers.SerializerMethodField()

    class Meta:
        model = Conversa
        fields = [
            "id", "contato", "dono", "canal", "arquivada", "nao_lidas", "ultima_mensagem_em", "previa",
            "previa_direcao", "etiquetas", "somente_leitura", "pode_pegar",
        ]  # fmt: skip

    def _usuario(self):
        return getattr(self.context.get("request"), "user", None)

    def _pode_editar(self, c):
        usuario = self._usuario()
        if not usuario or not usuario.is_authenticated:
            return False
        if not hasattr(self, "_liberados"):  # uma consulta por lista, não uma por conversa
            self._liberados = set(usuario.canais.values_list("id", flat=True))
        return c.editavel_por(usuario, self._liberados)

    def get_somente_leitura(self, c):
        """Conversa de outra pessoa: dá para ler (e ter o contexto), não para responder."""
        return not self._pode_editar(c)

    def get_pode_pegar(self, c):
        return c.dono_id is None and self._pode_editar(c)

    def get_contato(self, c):
        return {
            "id": c.contato_id,
            "nome": str(c.contato),
            "telefone": c.contato.telefone,
            # O endereço muda quando a foto muda, então o navegador pode guardá-la.
            "foto": f"/api/contatos/{c.contato_id}/foto/?v={c.contato.foto.name[-8:]}" if c.contato.foto else None,
            "crm_lead_id": c.contato.crm_lead_id,
        }

    def get_dono(self, c):
        return {"id": c.dono_id, "nome": c.dono.nome} if c.dono else None

    def get_canal(self, c):
        return {"id": str(c.canal_id), "nome": c.canal.nome, "telefone": c.canal.telefone, "status": c.canal.status}

    def get_previa(self, c):
        tipo = getattr(c, "previa_tipo", None)
        if not tipo:
            return ""
        if c.previa_apagada:
            return "Mensagem apagada"
        rotulo = ROTULOS.get(tipo, "")
        return ": ".join(filter(None, [rotulo, c.previa_texto]))[:120] or "Mensagem não suportada"


class NovaConversaSerializer(serializers.Serializer):
    telefone = serializers.CharField(max_length=30)
    nome = serializers.CharField(max_length=255, required=False, allow_blank=True, default="")
    # Por qual número sai. Pode ficar vazio quando a pessoa tem um só número liberado.
    canal = serializers.UUIDField(required=False, allow_null=True, default=None)

    def validate_telefone(self, valor):
        telefone = normalizar_telefone(valor)
        if telefone is None:
            raise serializers.ValidationError("Informe DDD e número, por exemplo 11 98765-4321.")
        return telefone


class AlterarConversaSerializer(serializers.Serializer):
    arquivada = serializers.BooleanField(required=False)
    dono = serializers.PrimaryKeyRelatedField(
        queryset=Usuario.objects.filter(is_active=True), required=False, allow_null=True
    )
    crm_lead_id = serializers.CharField(max_length=64, required=False, allow_blank=True)


class CitadaField(serializers.PrimaryKeyRelatedField):
    """Só mensagens desta conversa, já enviadas e não apagadas."""

    default_error_messages = {"does_not_exist": "Não é possível citar esta mensagem."}

    def __init__(self, **kwargs):
        opcoes = {"queryset": Mensagem.objects.none(), "required": False, "allow_null": True}
        super().__init__(**{**opcoes, "default": None, **kwargs})

    def get_queryset(self):
        return self.context["conversa"].mensagens.filter(id_externo__isnull=False, apagada_em=None)


class EnviarSerializer(serializers.Serializer):
    citada = CitadaField()
    texto = serializers.CharField(max_length=4096, trim_whitespace=False)

    def validate_texto(self, valor):
        if not valor.strip():
            raise serializers.ValidationError("Escreva uma mensagem.")
        return valor


class EnviarArquivoSerializer(serializers.Serializer):
    arquivo = serializers.FileField(max_length=255)
    texto = serializers.CharField(max_length=1024, required=False, allow_blank=True, default="")
    citada = CitadaField()
    voz = serializers.BooleanField(required=False, default=False)

    def validate_arquivo(self, arquivo):
        if arquivo.size > TAMANHO_MAXIMO:
            raise serializers.ValidationError("O arquivo pode ter no máximo 16 MB.")
        return arquivo

    def validate(self, dados):
        dados["mimetype"] = limpar_mimetype(dados["arquivo"].content_type)
        tipo = "voice" if dados["voz"] else TIPO_POR_MIMETYPE.get(dados["mimetype"], "document")
        dados["tipo"] = tipo
        if tipo in ("audio", "voice") and dados["texto"].strip():
            raise serializers.ValidationError("Áudio não aceita legenda. Envie o texto separado.")
        return dados
