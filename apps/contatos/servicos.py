import re

from django.db import transaction

from .models import Contato


def normalizar_telefone(valor):
    """Só dígitos, com 55 na frente quando vier apenas DDD + número."""
    digitos = re.sub(r"\D", "", valor or "").lstrip("0")
    if len(digitos) in (10, 11) and not (valor or "").strip().startswith("+"):
        digitos = "55" + digitos
    return digitos if 10 <= len(digitos) <= 15 else None


@transaction.atomic
def obter_contato(*, telefone=None, lid=None, nome="", origem=Contato.Origem.PERFIL):
    """Acha ou cria o contato, unindo os cadastros quando telefone e lid são a mesma pessoa."""
    if not telefone and not lid:
        raise ValueError("Informe telefone ou lid")
    por_telefone = Contato.objects.filter(telefone=telefone).first() if telefone else None
    por_lid = Contato.objects.filter(lid=lid).first() if lid else None

    contato = por_telefone or por_lid
    antes = _campos(contato) if contato else None
    if por_telefone and por_lid and por_telefone != por_lid:
        _unir(por_telefone, por_lid)
    if contato is None:
        filtro = {"telefone": telefone} if telefone else {"lid": lid}
        contato, _ = Contato.objects.get_or_create(**filtro, defaults={"lid": lid})

    contato.telefone = contato.telefone or telefone
    contato.lid = lid or contato.lid
    contato.dar_nome(nome, origem)
    # Só os campos daqui: a foto pode estar sendo trocada agora mesmo por outra thread.
    if _campos(contato) != antes:
        contato.save(update_fields=CAMPOS)
    return contato


CAMPOS = ["telefone", "lid", "nome", "nome_origem", "crm_lead_id"]


def _campos(contato):
    return [getattr(contato, c) for c in CAMPOS]


def _unir(principal, duplicado):
    from apps.conversas.models import Conversa

    for conversa in Conversa.objects.select_for_update().filter(contato=duplicado):
        destino = (
            Conversa.objects.select_for_update()
            .filter(contato=principal, canal_id=conversa.canal_id)
            .first()
        )
        if destino is None:
            conversa.contato = principal
            conversa.save(update_fields=["contato"])
            conversa.tocar()
            continue
        conversa.mensagens.update(conversa=destino)
        destino.etiquetas.add(*conversa.etiquetas.all())
        destino.nao_lidas += conversa.nao_lidas
        destino.arquivada = destino.arquivada and conversa.arquivada
        destino.ultima_mensagem_em = max(
            filter(None, [destino.ultima_mensagem_em, conversa.ultima_mensagem_em]), default=None
        )
        destino.save(update_fields=["nao_lidas", "arquivada", "ultima_mensagem_em"])
        destino.tocar()
        conversa.delete()
    principal.dar_nome(duplicado.nome, duplicado.nome_origem)
    principal.crm_lead_id = principal.crm_lead_id or duplicado.crm_lead_id
    foto = duplicado.foto
    duplicado.delete()
    if foto:
        transaction.on_commit(lambda: foto.storage.delete(foto.name))
