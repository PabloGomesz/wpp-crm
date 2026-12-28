from rest_framework.decorators import api_view
from rest_framework.response import Response

from . import openwa, servicos
from .models import Canal


def dados_canal(canal, qr=None):
    return {
        "id": canal.id,
        "atendente": canal.atendente.nome,
        "status": canal.status,
        "status_texto": canal.get_status_display(),
        "telefone": canal.telefone,
        "erro": canal.ultimo_erro,
        "ativo": canal.status == Canal.Status.CONECTADO,
        "fora_do_ar": canal.fora_do_ar,
        "caiu_em": canal.caiu_em,
        "verificado_em": canal.verificado_em,
        "qr": qr,
    }


def responder(canal):
    qr = openwa.obter_qr(canal.sessao_id) if canal.status == Canal.Status.QR else None
    return Response(dados_canal(canal, qr))


def com_openwa(funcao):
    try:
        return funcao()
    except openwa.OpenWAErro as e:
        return Response({"erro": str(e)}, status=502)


@api_view(["GET"])
def lista(request):
    canais = Canal.objects.select_related("atendente").order_by("criado_em")
    if not request.user.eh_gestor:
        canais = canais.filter(atendente=request.user)
    return Response([dados_canal(c) for c in canais])


@api_view(["GET"])
def meu(request):
    canal = Canal.objects.filter(atendente=request.user).first()
    if canal is None:
        return Response({"status": None, "status_texto": "Nenhum número conectado", "qr": None})
    return com_openwa(lambda: responder(servicos.sincronizar_para_tela(canal)))


@api_view(["POST"])
def conectar(request):
    return com_openwa(lambda: responder(servicos.conectar(request.user)))


@api_view(["POST"])
def desconectar(request):
    canal = Canal.objects.filter(atendente=request.user).first()
    if canal is None:
        return Response({"erro": "Você ainda não conectou um número."}, status=404)
    return com_openwa(lambda: responder(servicos.desconectar(canal)))
