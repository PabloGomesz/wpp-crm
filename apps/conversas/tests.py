import hashlib
import hmac
import json
from unittest.mock import patch

from django.test import TestCase
from rest_framework.test import APIClient

from apps.canais import openwa
from apps.canais.models import Canal
from apps.contatos.models import Contato
from apps.contatos.servicos import normalizar_telefone, obter_contato
from apps.core.models import Usuario

from .models import Conversa, Mensagem


class Base(TestCase):
    def setUp(self):
        self.ana = Usuario.objects.create_user("ana", password="x")
        self.bia = Usuario.objects.create_user("bia", password="x")
        self.gestor = Usuario.objects.create_user("gestor", password="x", papel="gestor")
        self.canal = Canal.objects.create(nome="Ana", sessao_id="s1", status="ready")
        self.canal.acessos.add(self.ana)
        self.api = self.logar(self.ana)
        # Nos testes nada vai para a thread que busca fotos e nomes.
        pedir = patch("apps.contatos.perfil.fila.pedir")
        self.pedir = pedir.start()
        self.addCleanup(pedir.stop)

    def logar(self, usuario):
        api = APIClient()
        api.force_authenticate(usuario)
        return api

    def webhook(self, evento, dados, chave="k1", segredo=None, sessao="s1"):
        corpo = json.dumps(
            {"event": evento, "sessionId": sessao, "idempotencyKey": chave, "data": dados}
        ).encode()
        ass = hmac.new((segredo or self.canal.webhook_segredo).encode(), corpo, hashlib.sha256)
        return self.client.post(
            f"/api/webhooks/openwa/{self.canal.id}/",
            corpo,
            content_type="application/json",
            headers={"X-OpenWA-Signature": "sha256=" + ass.hexdigest()},
        )

    def msg(self, id="m1", chat="5511987654321@c.us", **extra):
        return {
            "id": id, "chatId": chat, "from": chat, "body": "Quanto custa?", "type": "text",
            "timestamp": 1766000000, "fromMe": False, "isGroup": False,
            "contact": {"pushName": "Rogério"}, **extra,
        }


class WebhookTests(Base):
    def test_recebe_e_nao_duplica(self):
        for _ in range(2):
            self.assertEqual(self.webhook("message.received", self.msg()).status_code, 200)
        self.webhook("message.received", self.msg(), chave="outra")
        c = Conversa.objects.get()
        # Conversa nova chega sem dono: quem tem o número liberado pega.
        self.assertEqual((c.nao_lidas, c.dono, c.contato.nome), (1, None, "Rogério"))
        self.assertEqual(Mensagem.objects.get().texto, "Quanto custa?")

    def test_assinatura_invalida(self):
        self.assertEqual(self.webhook("message.received", self.msg(), segredo="z").status_code, 401)
        self.assertFalse(Mensagem.objects.exists())

    def test_ignora_grupo_status_e_sessao_antiga(self):
        self.webhook("message.received", self.msg(chat="1@g.us", isGroup=True), "a")
        self.webhook("message.received", self.msg(chat="status@broadcast"), "b")
        self.webhook("message.received", self.msg(), "c", sessao="velha")
        self.assertFalse(Conversa.objects.exists())

    def test_digitada_no_celular(self):
        self.webhook("message.received", self.msg())
        self.webhook("message.sent", self.msg("m2", fromMe=True, contact={"pushName": "Ana"}), "k2")
        c = Conversa.objects.get()
        m = c.mensagens.get(id_externo="m2")
        self.assertEqual((m.direcao, m.autor, c.nao_lidas, c.contato.nome), ("saida", None, 0, "Rogério"))

    def test_mensagem_nova_desarquiva(self):
        self.webhook("message.received", self.msg())
        Conversa.objects.update(arquivada=True)
        self.webhook("message.received", self.msg("m2"), "k2")
        self.assertFalse(Conversa.objects.get().arquivada)

    def test_confirmacoes_so_avancam_e_desconhecida_pede_repeticao(self):
        self.assertEqual(self.webhook("message.ack", {"id": "m1", "status": "read"}, "a").status_code, 409)
        self.webhook("message.sent", self.msg(fromMe=True), "b")
        # A mesma chave precisa funcionar na repetição.
        self.assertEqual(self.webhook("message.ack", {"id": "m1", "status": "read"}, "a").status_code, 200)
        self.webhook("message.ack", {"id": "m1", "status": "delivered"}, "c")
        self.webhook("message.failed", {"id": "m1", "status": "failed"}, "d")
        self.assertEqual(Mensagem.objects.get().status, "lida")

    def test_lid_usa_o_mesmo_contato_do_telefone(self):
        self.webhook("message.received", self.msg())
        self.webhook(
            "message.received", self.msg("m2", chat="99@lid", senderPhone="5511987654321"), "k2"
        )
        self.assertEqual(Conversa.objects.get().mensagens.count(), 2)

    def test_sessao(self):
        self.webhook("session.authenticated", {"phone": "5511900000000"})
        self.canal.refresh_from_db()
        self.assertEqual((self.canal.status, self.canal.telefone), ("ready", "5511900000000"))
        self.webhook("session.disconnected", {"reason": "logged out"}, "k2")
        self.canal.refresh_from_db()
        self.assertEqual((self.canal.status, self.canal.ultimo_erro), ("disconnected", "logged out"))


class ContatoTests(Base):
    def test_normaliza_telefone(self):
        self.assertEqual(normalizar_telefone("(11) 98765-4321"), "5511987654321")
        self.assertEqual(normalizar_telefone("+1 415 555 2671"), "14155552671")
        self.assertIsNone(normalizar_telefone("123"))

    def test_une_cadastros_e_conversas(self):
        self.webhook("message.received", self.msg())
        with patch.object(openwa, "telefone_do_lid", return_value=None):
            self.webhook("message.received", self.msg("m2", chat="99@lid"), "k2")
        self.assertEqual(Conversa.objects.count(), 2)
        obter_contato(telefone="5511987654321", lid="99@lid")
        c = Conversa.objects.get()
        self.assertEqual((c.mensagens.count(), c.nao_lidas, Contato.objects.count()), (2, 2, 1))


class ApiTests(Base):
    def setUp(self):
        super().setUp()
        self.webhook("message.received", self.msg())
        self.c = Conversa.objects.get()
        self.url = f"/api/conversas/{self.c.id}/"

    def enviar(self, **mock):
        with patch.object(openwa, "enviar_texto", **mock):
            return self.api.post(self.url + "mensagens/", {"texto": "Oi"}, format="json")

    def test_exige_login(self):
        self.assertEqual(APIClient().get("/api/conversas/").status_code, 401)

    def test_visibilidade(self):
        bia, gestor = self.logar(self.bia), self.logar(self.gestor)
        self.assertEqual(bia.get("/api/conversas/").data["count"], 0)
        self.assertEqual(bia.get(self.url + "mensagens/").status_code, 404)
        self.assertEqual(bia.post(self.url + "mensagens/", {"texto": "x"}).status_code, 404)
        self.assertEqual(gestor.get("/api/conversas/").data["count"], 1)
        self.assertEqual(self.api.patch(self.url, {"dono": self.bia.id}, format="json").status_code, 403)
        # Só fica com a conversa quem tem o número liberado.
        self.assertEqual(gestor.patch(self.url, {"dono": self.bia.id}, format="json").status_code, 400)
        self.canal.acessos.add(self.bia)
        self.assertEqual(gestor.patch(self.url, {"dono": self.bia.id}, format="json").status_code, 200)
        self.assertEqual(bia.get("/api/conversas/").data["count"], 1)
        # A Ana continua vendo (o número é liberado para ela), mas não responde mais.
        self.assertEqual(self.api.get("/api/conversas/").data["results"][0]["somente_leitura"], True)
        self.assertEqual(self.api.post(self.url + "mensagens/", {"texto": "x"}).status_code, 403)

    def test_envia(self):
        r = self.enviar(return_value={"messageId": "x1"})
        self.assertEqual((r.status_code, r.data["status"], r.data["autor"]), (201, "enviada", "ana"))
        self.webhook("message.sent", self.msg("x1", fromMe=True), "k2")
        self.assertEqual(self.c.mensagens.count(), 2)

    def test_aviso_chega_antes_da_resposta(self):
        def corrida(*a, **k):
            self.webhook("message.sent", self.msg("x1", fromMe=True), "k2")
            self.webhook("message.ack", {"id": "x1", "status": "delivered"}, "k3")
            return {"messageId": "x1"}

        r = self.enviar(side_effect=corrida)
        self.assertEqual(r.data["status"], "entregue")
        self.assertEqual(self.c.mensagens.filter(direcao="saida").count(), 1)

    def test_erros_de_envio(self):
        self.assertEqual(self.enviar(side_effect=openwa.OpenWAErro("não")).data["status"], "falhou")
        r = self.enviar(side_effect=openwa.OpenWASemResposta("timeout"))
        self.assertEqual(r.data["status"], "pendente")
        Canal.objects.update(status="disconnected")
        self.assertEqual(self.enviar(return_value={}).status_code, 409)

    def test_filtros_busca_e_lida(self):
        def total(**p):
            return self.api.get("/api/conversas/", p).data["count"]

        self.assertEqual((total(filtro="nao_lidas"), total(filtro="sem_dono"), total(filtro="minhas")), (1, 1, 0))
        self.assertEqual((total(busca="98765-4321"), total(busca="rog"), total(busca="zz")), (1, 1, 0))
        self.api.post(self.url + "lida/")
        self.assertEqual(total(filtro="nao_lidas"), 0)
        self.api.patch(self.url, {"arquivada": True}, format="json")
        self.assertEqual((total(), total(filtro="arquivadas")), (0, 1))

    def test_filtros_combinados(self):
        def total(**p):
            return self.api.get("/api/conversas/", p).data["count"]

        self.webhook("message.received", self.msg("m2", chat="5521999990000@c.us"), "k2")
        c2 = Conversa.objects.exclude(pk=self.c.pk).get()
        with patch.object(openwa, "enviar_texto", return_value={"messageId": "x9"}):
            self.assertEqual(self.api.post(f"/api/conversas/{c2.id}/mensagens/", {"texto": "Oi"}, format="json").status_code, 201)
        self.api.post(self.url + "lida/")
        Conversa.objects.filter(pk=c2.pk).update(nao_lidas=3)
        # self.c: sem dono, lida, a última mensagem é do contato. c2: da Ana, não lida, a última é nossa.
        self.assertEqual((total(dono="eu"), total(dono="ninguem"), total(dono="eu,ninguem")), (1, 1, 2))
        self.assertEqual((total(espera="atendente"), total(espera="contato"), total(espera="atendente,contato")), (1, 1, 2))
        self.assertEqual((total(leitura="lidas"), total(leitura="nao_lidas")), (1, 1))
        # Entre grupos diferentes, valem todos ao mesmo tempo.
        self.assertEqual((total(dono="eu", espera="contato"), total(dono="eu", espera="atendente")), (1, 0))
        self.assertEqual(total(dono="ninguem", leitura="lidas", espera="atendente"), 1)
        # Um ou mais números.
        outro = Canal.objects.create(nome="Outro", sessao_id="s2", status="ready")
        outro.acessos.add(self.ana)
        Conversa.objects.filter(pk=c2.pk).update(canal=outro)
        self.assertEqual((total(canal=str(self.canal.id)), total(canal=f"{self.canal.id},{outro.id}")), (1, 2))
        # Valor desconhecido não mostra nada (em vez de ignorar o filtro).
        self.assertEqual((total(canal="xyz"), total(dono="outro"), total(espera="eu,contato")), (0, 0, 0))

    def test_paginacao_das_mensagens(self):
        for i in range(60):
            self.webhook("message.received", self.msg(f"p{i}"), f"p{i}")
        p1 = self.api.get(self.url + "mensagens/").data
        p2 = self.api.get(self.url + "mensagens/", {"antes_de": p1["mensagens"][0]["id"]}).data
        self.assertEqual((len(p1["mensagens"]), p1["tem_anteriores"]), (50, True))
        self.assertEqual((len(p2["mensagens"]), p2["tem_anteriores"]), (11, False))

    def test_nova_conversa(self):
        with (
            patch.object(openwa, "verificar_numero", side_effect=["551187654321", None]),
            patch.object(openwa, "lid_do_telefone", return_value=None),
        ):
            r = self.api.post("/api/conversas/", {"telefone": "11 98765-4321"}, format="json")
            self.assertEqual((r.status_code, r.data["contato"]["telefone"]), (201, "551187654321"))
            r = self.api.post("/api/conversas/", {"telefone": "11 98765-0000"}, format="json")
            self.assertEqual(r.status_code, 409)
