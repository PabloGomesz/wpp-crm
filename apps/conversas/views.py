import re

from django.db import transaction
from django.db.models import Count, Exists, F, OuterRef, Q, Subquery
from django.http import FileResponse, StreamingHttpResponse
from django.shortcuts import get_object_or_404
from django.utils.cache import get_conditional_response
from rest_framework import mixins, viewsets
from rest_framework.decorators import action, api_view, renderer_classes
from rest_framework.exceptions import PermissionDenied
from rest_framework.parsers import MultiPartParser
from rest_framework.permissions import SAFE_METHODS
from rest_framework.renderers import JSONRenderer
from rest_framework.response import Response

from apps.canais.openwa import OpenWAErro
from apps.contatos.models import Contato
from apps.contatos.perfil import fila as perfis

from . import limpeza, midia, servicos, tempo_real
from .models import Conversa, Etiqueta, Mensagem
from .serializers import (
    AlterarConversaSerializer,
    ConversaSerializer,
    EnviarArquivoSerializer,
    EnviarSerializer,
    EtiquetaSerializer,
    MensagemSerializer,
    NovaConversaSerializer,
)

POR_PAGINA = 50


class ConversaViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    serializer_class = ConversaSerializer
    lookup_value_regex = r"\d+"

    def get_queryset(self):
        ultima = Mensagem.objects.filter(conversa=OuterRef("pk")).order_by("-enviada_em", "-id")
        return (
            Conversa.objects.visiveis_para(self.request.user)
            .select_related("contato", "dono", "canal")
            .prefetch_related("etiquetas")
            .annotate(
                previa_texto=Subquery(ultima.values("texto")[:1]),
                previa_tipo=Subquery(ultima.values("tipo")[:1]),
                previa_apagada=Subquery(ultima.values("apagada_em")[:1]),
                previa_direcao=Subquery(ultima.values("direcao")[:1]),
            )
            .order_by(F("ultima_mensagem_em").desc(nulls_last=True), "-id")
        )

    def filter_queryset(self, qs):
        if self.action != "list":
            return qs
        # ?lead=<id no CRM>: todas as conversas do lead, inclusive as que a pessoa só pode ler.
        lead = self.request.query_params.get("lead", "")
        if lead:
            return qs.filter(contato__crm_lead_id=lead) if lead.isdecimal() else qs.none()
        # A lista de atendimento mostra as conversas dos números liberados para a pessoa.
        qs = qs.da_lista(self.request.user)
        # ?canal=<id>[,<id>...]: um ou mais números.
        canal = self.request.query_params.get("canal", "")
        if canal:
            canais = canal.split(",")
            if not all(re.fullmatch(r"[0-9a-fA-F-]{32,36}", c) for c in canais):
                return qs.none()
            qs = qs.filter(canal_id__in=canais)
        # Filtros que se combinam: dentro do mesmo grupo vale qualquer um dos marcados; entre grupos, todos.
        # ?dono=eu,ninguem  ?leitura=lidas,nao_lidas  ?espera=atendente,contato
        usuario = self.request.user
        grupos = {
            "dono": {"eu": Q(dono=usuario), "ninguem": Q(dono=None)},
            "leitura": {"lidas": Q(nao_lidas=0), "nao_lidas": Q(nao_lidas__gt=0)},
            # Sem resposta do atendente: a última mensagem é do contato. Aguardando o contato: é nossa.
            "espera": {"atendente": Q(previa_direcao=Mensagem.Direcao.ENTRADA), "contato": Q(previa_direcao=Mensagem.Direcao.SAIDA)},
        }
        for nome, opcoes in grupos.items():
            marcados = [v for v in self.request.query_params.get(nome, "").split(",") if v]
            if not marcados:
                continue
            if any(v not in opcoes for v in marcados):
                return qs.none()
            condicao = Q()
            for v in marcados:
                condicao |= opcoes[v]
            qs = qs.filter(condicao)
        filtro = self.request.query_params.get("filtro", "todas")
        qs = qs.filter(arquivada=filtro == "arquivadas")
        if filtro == "nao_lidas":
            qs = qs.filter(nao_lidas__gt=0)
        elif filtro == "minhas":
            qs = qs.filter(dono=self.request.user)
        elif filtro == "sem_dono":
            qs = qs.filter(dono=None)
        etiqueta = self.request.query_params.get("etiqueta", "")
        if etiqueta.isdecimal():
            qs = qs.filter(etiquetas=int(etiqueta))
        busca = self.request.query_params.get("busca", "").strip()
        if busca:
            condicao = Q(contato__nome__icontains=busca)
            digitos = re.sub(r"\D", "", busca)
            if digitos:
                condicao |= Q(contato__telefone__contains=digitos)
            qs = qs.filter(condicao)
        return qs

    def paginate_queryset(self, queryset):
        pagina = super().paginate_queryset(queryset)
        perfis.pedir(pagina)
        return pagina

    def get_object_editavel(self):
        conversa = self.get_object()
        if not conversa.editavel_por(self.request.user):
            raise PermissionDenied("Esta conversa é atendida por outra pessoa: você pode ler, mas não responder nem alterar.")
        return conversa

    def get_object_para_responder(self):
        """Quem responde numa conversa sem dono passa a ser o dono (o gestor responde sem pegar)."""
        conversa = self.get_object_editavel()
        usuario = self.request.user
        if conversa.dono_id is None and not usuario.eh_gestor and not conversa.pegar(usuario):
            raise PermissionDenied(f"{conversa.dono.nome if conversa.dono else 'Outra pessoa'} pegou esta conversa antes de você.")
        return conversa

    def create(self, request):
        s = NovaConversaSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        try:
            conversa = servicos.iniciar_conversa(request.user, **s.validated_data)
        except servicos.NaoPodeEnviar as e:
            return Response({"erro": str(e)}, status=409)
        except OpenWAErro as e:
            return Response({"erro": str(e)}, status=502)
        visivel = self.get_queryset().editaveis_para(request.user).filter(pk=conversa.pk).first()
        if visivel is None:
            dono = conversa.dono.nome if conversa.dono else "outra pessoa"
            return Response({"erro": f"Este contato já está com {dono} neste número."}, status=409)
        return Response(self.get_serializer(visivel).data, status=201)

    @action(detail=True, methods=["post"])
    def pegar(self, request, pk=None):
        """Fica com uma conversa sem dono de um número liberado para a pessoa."""
        conversa = self.get_object()
        if not conversa.canal.acessivel_por(request.user):
            raise PermissionDenied("Este número não está liberado para você.")
        if not conversa.pegar(request.user):
            return Response({"erro": f"{conversa.dono.nome} pegou esta conversa antes de você."}, status=409)
        return Response(self.get_serializer(self.get_object()).data)

    def partial_update(self, request, pk=None):
        conversa = self.get_object_editavel()
        s = AlterarConversaSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        dados = s.validated_data
        if "dono" in dados and not request.user.eh_gestor:
            raise PermissionDenied("Só o gestor pode trocar o dono da conversa.")
        novo = dados.get("dono")
        if novo is not None and not conversa.canal.acessivel_por(novo):
            return Response({"erro": f"O número desta conversa não está liberado para {novo.nome}."}, status=400)
        campos = [c for c in ("arquivada", "dono") if c in dados]
        for campo in campos:
            setattr(conversa, campo, dados[campo])
        if campos:
            conversa.save(update_fields=campos)
        if "crm_lead_id" in dados:
            conversa.contato.crm_lead_id = dados["crm_lead_id"]
            conversa.contato.save(update_fields=["crm_lead_id"])
        conversa.tocar()
        return Response(self.get_serializer(self.get_object()).data)

    @action(detail=True, methods=["put", "delete"], url_path=r"etiquetas/(?P<etiqueta_id>\d+)")
    def etiqueta(self, request, pk=None, etiqueta_id=None):
        """Uma de cada vez: duas pessoas etiquetando juntas não desfazem o que a outra fez."""
        conversa, etiqueta = self.get_object_editavel(), get_object_or_404(Etiqueta, pk=etiqueta_id)
        if request.method == "PUT":
            conversa.etiquetas.add(etiqueta)
        else:
            conversa.etiquetas.remove(etiqueta)
        conversa.tocar()
        return Response(self.get_serializer(self.get_object()).data)

    @action(detail=True, methods=["post"])
    def lida(self, request, pk=None):
        conversa = self.get_object()
        # Quem só lê não zera as não lidas de quem atende.
        if conversa.editavel_por(request.user) and Conversa.objects.filter(pk=conversa.pk, nao_lidas__gt=0).update(nao_lidas=0):
            conversa.tocar()
        return Response(status=204)

    @action(detail=True, methods=["post"], parser_classes=[MultiPartParser])
    def arquivos(self, request, pk=None):
        conversa = self.get_object_para_responder()
        s = EnviarArquivoSerializer(data=request.data, context={"conversa": conversa})
        s.is_valid(raise_exception=True)
        d = s.validated_data
        conteudo, mimetype, nome = d["arquivo"].read(), d["mimetype"], d["arquivo"].name
        try:
            if d["tipo"] == "voice":
                conteudo, mimetype, nome = midia.converter_voz(conteudo, mimetype), "audio/ogg", ""
            mensagem = servicos.enviar_arquivo(
                conversa, request.user, d["tipo"], conteudo, mimetype, nome, d["texto"], d["citada"]
            )
        except midia.MidiaInvalida as e:
            return Response({"erro": str(e)}, status=400)
        except servicos.NaoPodeEnviar as e:
            return Response({"erro": str(e)}, status=409)
        return Response(MensagemSerializer(mensagem, context={"request": request}).data, status=201)

    @action(detail=True, methods=["get", "post"])
    def mensagens(self, request, pk=None):
        conversa = self.get_object_para_responder() if request.method == "POST" else self.get_object()
        if request.method == "POST":
            s = EnviarSerializer(data=request.data, context={"conversa": conversa})
            s.is_valid(raise_exception=True)
            try:
                mensagem = servicos.enviar_texto(conversa, request.user, **s.validated_data)
            except servicos.NaoPodeEnviar as e:
                return Response({"erro": str(e)}, status=409)
            return Response(MensagemSerializer(mensagem, context={"request": request}).data, status=201)

        # Da mais recente para trás: ?antes_de=<id> carrega as anteriores.
        qs = conversa.mensagens.select_related("autor", "citada").order_by("-enviada_em", "-id")
        antes_de = request.query_params.get("antes_de", "")
        if antes_de.isdecimal():
            ref = get_object_or_404(conversa.mensagens, pk=antes_de)
            qs = qs.filter(Q(enviada_em__lt=ref.enviada_em) | Q(enviada_em=ref.enviada_em, id__lt=ref.id))
        pagina = list(qs[: POR_PAGINA + 1])
        return Response(
            {
                "tem_anteriores": len(pagina) > POR_PAGINA,
                "mensagens": MensagemSerializer(
                    pagina[:POR_PAGINA][::-1], many=True, context={"request": request}
                ).data,
            }
        )


class EtiquetaViewSet(viewsets.ModelViewSet):
    serializer_class = EtiquetaSerializer
    queryset = Etiqueta.objects.all()
    pagination_class = None
    lookup_value_regex = r"\d+"
    http_method_names = ["get", "post", "patch", "delete", "head", "options"]

    def check_permissions(self, request):
        super().check_permissions(request)
        if request.method not in SAFE_METHODS and not request.user.eh_gestor:
            raise PermissionDenied("Só o gestor pode criar, alterar ou excluir etiquetas.")

    def list(self, request):
        # Quantas conversas usam cada uma, entre as da lista de atendimento da pessoa.
        visiveis = Conversa.objects.da_lista(request.user)
        usos = dict(
            visiveis.filter(etiquetas__isnull=False)
            .order_by()
            .values_list("etiquetas")
            .annotate(Count("pk", distinct=True))
        )
        dados = self.get_serializer(self.get_queryset(), many=True).data
        return Response([d | {"conversas": usos.get(d["id"], 0)} for d in dados])

    @transaction.atomic
    def perform_update(self, serializer):
        serializer.save().conversas.all().tocar()

    @transaction.atomic
    def perform_destroy(self, etiqueta):
        etiqueta.conversas.all().tocar()
        etiqueta.delete()


@api_view(["GET"])
def arquivo(request, pk):
    mensagem = get_object_or_404(
        Mensagem.objects.select_related("conversa__canal", "conversa__contato"),
        pk=pk,
        conversa__in=Conversa.objects.visiveis_para(request.user),
    )
    if mensagem.apagada_em and not request.user.eh_gestor:
        return Response({"erro": "Esta mensagem foi apagada."}, status=404)
    # O navegador guarda o arquivo, mas sempre confirma aqui se ainda pode mostrar.
    etag = f'"{mensagem.uuid.hex}"'
    if mensagem.arquivo and (igual := get_conditional_response(request, etag=etag)):
        return igual
    try:
        disponivel = midia.garantir_arquivo(mensagem)
    except OpenWAErro as e:
        return Response({"erro": str(e)}, status=502)
    if not disponivel:
        return Response({"erro": "Este arquivo não está mais disponível."}, status=404)
    resposta = midia.resposta_do_arquivo(request, mensagem)
    resposta["ETag"] = etag
    return resposta


@api_view(["GET"])
def armazenamento(request):
    if not request.user.eh_gestor:
        raise PermissionDenied("Só o gestor vê o armazenamento.")
    return Response(limpeza.resumo())


@api_view(["GET"])
def foto(request, pk):
    contato = get_object_or_404(
        Contato.objects.exclude(foto=""),
        Exists(Conversa.objects.visiveis_para(request.user).filter(contato=OuterRef("pk"))),
        pk=pk,
    )
    try:
        resposta = FileResponse(contato.foto.open("rb"), content_type="image/jpeg")
    except FileNotFoundError:
        return Response({"erro": "Foto indisponível."}, status=404)
    resposta["X-Content-Type-Options"] = "nosniff"
    resposta["Cache-Control"] = "private, max-age=86400"
    return resposta


class EventStreamRenderer(JSONRenderer):
    """Aceita o cabeçalho que o EventSource envia; só os erros passam por aqui, em JSON."""

    media_type = "text/event-stream"
    format = "sse"


@api_view(["GET"])
@renderer_classes([EventStreamRenderer, JSONRenderer])
def eventos(request):
    try:
        fila = tempo_real.vigia.entrar()
    except tempo_real.Lotado:
        return Response({"erro": "Muitas telas abertas. A tela segue atualizando mais devagar."}, status=503)
    resposta = StreamingHttpResponse(
        tempo_real.transmitir(request.user, fila), content_type="text/event-stream"
    )
    resposta["Cache-Control"] = "no-cache"
    resposta["X-Accel-Buffering"] = "no"  # o nginx não pode segurar os avisos
    return resposta
