from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework import serializers
from rest_framework.decorators import api_view
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response

from apps.core.models import Usuario

from . import openwa, servicos
from .models import Canal


def dados_canal(canal, qr=None):
    return {
        "id": canal.id,
        "nome": canal.nome,
        "status": canal.status,
        "status_texto": canal.get_status_display(),
        "telefone": canal.telefone,
        "erro": canal.ultimo_erro,
        "ativo": canal.status == Canal.Status.CONECTADO,
        "fora_do_ar": canal.fora_do_ar,
        "caiu_em": canal.caiu_em,
        "verificado_em": canal.verificado_em,
        "arquivado": canal.arquivado,
        # id = id do usuário no CRM, que é como a tela do CRM conhece as pessoas
        "acessos": [{"id": u.crm_id, "nome": u.nome} for u in canal.acessos.all() if u.crm_id],
        "qr": qr,
    }


def responder(canal, status=200):
    qr = openwa.obter_qr(canal.sessao_id) if canal.status == Canal.Status.QR and canal.sessao_id else None
    return Response(dados_canal(canal, qr), status=status)


def com_openwa(funcao):
    try:
        return funcao()
    except openwa.OpenWAErro as e:
        return Response({"erro": str(e)}, status=502)


def so_gestor(request):
    if not request.user.eh_gestor:
        raise PermissionDenied("Só o admin ou o líder pode mexer nos números.")


class PessoaSerializer(serializers.Serializer):
    id = serializers.IntegerField(min_value=1)
    nome = serializers.CharField(max_length=150)


class CanalSerializer(serializers.Serializer):
    nome = serializers.CharField(max_length=80, required=False, allow_blank=True)
    arquivado = serializers.BooleanField(required=False)
    # Lista completa de quem tem acesso, como o CRM conhece cada pessoa (id e nome).
    acessos = PessoaSerializer(many=True, required=False)
    # Para onde vão as conversas de quem perdeu o acesso: {"id no CRM": "id no CRM" ou null (sem dono)}.
    transferir = serializers.DictField(child=serializers.IntegerField(allow_null=True), required=False)


def pessoa_do_crm(id, nome):
    """A pessoa pode ainda não ter entrado nas conversas: fica cadastrada e é reconhecida no primeiro acesso."""
    usuario, criado = Usuario.objects.get_or_create(
        crm_id=str(id), defaults={"username": f"crm-{id}", "password": "!", "first_name": nome[:150]}
    )
    if not criado and not usuario.first_name:
        usuario.first_name = nome[:150]
        usuario.save(update_fields=["first_name"])
    return usuario


@api_view(["GET", "POST"])
def lista(request):
    if request.method == "POST":
        so_gestor(request)
        s = CanalSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        nome = s.validated_data.get("nome", "").strip()
        if not nome:
            return Response({"erro": "Dê um nome ao número, por exemplo 54 99999-0000 - Bruna."}, status=400)
        with transaction.atomic():
            canal = Canal.objects.create(nome=nome)
            canal.acessos.set([pessoa_do_crm(**p) for p in s.validated_data.get("acessos", [])])
        return Response(dados_canal(canal), status=201)
    canais = Canal.objects.do_usuario(request.user).prefetch_related("acessos").order_by("criado_em")
    if not (request.user.eh_gestor and request.query_params.get("arquivados") == "1"):
        canais = canais.filter(arquivado=False)
    return Response([dados_canal(c) for c in canais])


@api_view(["GET", "PATCH"])
def detalhe(request, canal_id):
    canal = get_object_or_404(Canal.objects.do_usuario(request.user), pk=canal_id)
    if request.method == "GET":
        if not request.user.eh_gestor:
            return Response(dados_canal(canal))  # o QR code é só para quem conecta
        return com_openwa(lambda: responder(servicos.sincronizar_para_tela(canal)))
    so_gestor(request)
    s = CanalSerializer(data=request.data, partial=True)
    s.is_valid(raise_exception=True)
    d = s.validated_data
    with transaction.atomic():
        if "nome" in d and d["nome"].strip():
            canal.nome = d["nome"].strip()
            canal.save(update_fields=["nome"])
        if "acessos" in d:
            erro = trocar_acessos(canal, [pessoa_do_crm(**p) for p in d["acessos"]], d.get("transferir", {}))
            if erro:
                transaction.set_rollback(True)
                return Response({"erro": erro}, status=400)
    if d.get("arquivado") is True and not canal.arquivado:
        try:
            servicos.desconectar(canal)  # arquivado não fica ligado recebendo mensagens
        except openwa.OpenWAErro as e:
            return Response({"erro": str(e)}, status=502)
        canal.arquivado = True
        canal.save(update_fields=["arquivado"])
    elif d.get("arquivado") is False and canal.arquivado:
        canal.arquivado = False
        canal.save(update_fields=["arquivado"])
    canal.refresh_from_db()
    return Response(dados_canal(canal))


def trocar_acessos(canal, novos, transferir):
    """Quem perde o acesso deixa as conversas dele neste número com quem o gestor escolher (ou sem dono)."""
    from apps.conversas.models import Conversa

    antes = {u.pk: u for u in canal.acessos.all()}
    ficam = {u.pk for u in novos}
    destinos = {}
    for crm_id, destino in transferir.items():
        if destino is None:
            destinos[str(crm_id)] = None
            continue
        alvo = Usuario.objects.filter(crm_id=str(destino), is_active=True).first()
        if alvo is None or not (alvo.pk in ficam or alvo.eh_gestor):
            return "Só dá para passar as conversas para alguém que continua com acesso a este número."
        destinos[str(crm_id)] = alvo
    canal.acessos.set(novos)
    for pk, usuario in antes.items():
        if pk in ficam:
            continue
        conversas = Conversa.objects.filter(canal=canal, dono=usuario)
        ids = list(conversas.values_list("pk", flat=True))
        if ids:
            Conversa.objects.filter(pk__in=ids).update(dono=destinos.get(usuario.crm_id))
            Conversa.objects.filter(pk__in=ids).tocar()
    return None


@api_view(["POST"])
def conectar(request, canal_id):
    so_gestor(request)
    canal = get_object_or_404(Canal, pk=canal_id, arquivado=False)
    return com_openwa(lambda: responder(servicos.conectar(canal)))


@api_view(["POST"])
def desconectar(request, canal_id):
    so_gestor(request)
    canal = get_object_or_404(Canal, pk=canal_id)
    return com_openwa(lambda: responder(servicos.desconectar(canal)))
