import json
import queue
from unittest.mock import patch

from apps.canais import openwa, servicos
from apps.canais.models import Canal

from . import tempo_real
from .models import Conversa, Mensagem
from .tests import Base

CHAT = "5511987654321@c.us"


class RecursosBase(Base):
    def setUp(self):
        super().setUp()
        self.webhook("message.received", self.msg())
        self.c = Conversa.objects.get()
        self.url = f"/api/conversas/{self.c.id}/mensagens/"

    def tela(self):
        return self.api.get(self.url).data["mensagens"]

    def enviar(self, corpo, **mock):
        mock = mock or {"return_value": {"messageId": "x1"}}
        with patch.object(openwa, "enviar_texto", **mock) as e:
            return self.api.post(self.url, corpo, format="json"), e


class CitacaoTests(RecursosBase):
    def test_responde_citando(self):
        original = Mensagem.objects.get()
        r, e = self.enviar({"texto": "Custa 10", "citada": original.id})
        self.assertEqual(e.call_args.kwargs["citada"], "m1")
        self.assertEqual(r.data["citada"], {"id": original.id, "direcao": "entrada", "texto": "Quanto custa?"})

    def test_nao_cita_de_outra_conversa_nem_apagada(self):
        self.webhook("message.received", self.msg("o1", chat="5511900001111@c.us"), "o1")
        outra = Mensagem.objects.get(id_externo="o1")
        self.assertEqual(self.enviar({"texto": "x", "citada": outra.id})[0].status_code, 400)
        self.webhook("message.revoked", {"id": "m1", "chatId": CHAT}, "r1")
        minha = Mensagem.objects.get(id_externo="m1")
        self.assertEqual(self.enviar({"texto": "x", "citada": minha.id})[0].status_code, 400)

    def test_citada_que_o_whatsapp_esqueceu(self):
        erro = openwa.OpenWAErro("not found", 404)
        r, _ = self.enviar({"texto": "x", "citada": Mensagem.objects.get().id}, side_effect=erro)
        self.assertEqual((r.data["status"], "sem citar" in r.data["erro"]), ("falhou", True))

    def test_recebe_citacao_conhecida_e_desconhecida(self):
        self.webhook("message.received", self.msg("m2", quotedMessage={"id": "m1", "body": "Quanto"}), "a")
        self.webhook("message.received", self.msg("m3", quotedMessage={"id": "velha", "body": "Antiga"}), "b")
        _, m2, m3 = self.tela()
        self.assertEqual((m2["citada"]["id"] is not None, m2["citada"]["texto"]), (True, "Quanto custa?"))
        self.assertEqual((m3["citada"]["id"], m3["citada"]["texto"]), (None, "Antiga"))


class MudancasTests(RecursosBase):
    def editar(self, texto, quando, chave):
        dados = {"messageId": "m1", "chatId": CHAT, "body": texto, "timestamp": quando}
        return self.webhook("message.edited", dados, chave)

    def test_edicao_guarda_o_original_e_ignora_atrasada(self):
        self.editar("Qual o preço?", 1766000100, "a")
        self.editar("Preço?", 1766000200, "b")
        self.editar("atrasada", 1766000150, "c")
        m = self.tela()[0]
        self.assertEqual((m["texto"], m["texto_original"], m["editada"]), ("Preço?", "Quanto custa?", True))

    def test_so_o_gestor_ve_o_conteudo_da_apagada(self):
        self.editar("Segredo", 1766000100, "e")
        self.webhook("message.received", self.msg("m2", body="Oi", quotedMessage={"id": "m1", "body": "Segredo"}), "q")
        self.webhook("message.revoked", {"id": "aviso", "revokedId": "m1", "chatId": CHAT}, "a")
        r = self.api.get(self.url)
        m, resposta = r.data["mensagens"]
        self.assertEqual((m["apagada"], m["texto"], m["texto_original"]), (True, "", ""))
        self.assertEqual(resposta["citada"]["texto"], "Mensagem apagada")
        self.assertNotIn("Segredo", r.content.decode())
        self.assertNotIn("Quanto custa?", r.content.decode())
        m, resposta = self.logar(self.gestor).get(self.url).data["mensagens"]
        self.assertEqual((m["texto"], m["texto_original"]), ("Segredo", "Quanto custa?"))
        self.assertEqual(resposta["citada"]["texto"], "Segredo")
        self.webhook("message.revoked", {"id": "m2", "chatId": CHAT}, "b")
        self.assertEqual(self.api.get("/api/conversas/").data["results"][0]["previa"], "Mensagem apagada")

    def test_reacoes(self):
        def reagir(chave, **d):
            self.webhook("message.reaction", {"messageId": "m1", "chatId": CHAT, "senderId": "a", **d}, chave)
            return self.tela()[0]["reacoes"]

        self.assertEqual(reagir("1", reaction="👍", reactions={"a": "👍", "b": "❤️"}), ["👍", "❤️"])
        self.assertEqual(reagir("2", reaction="😂"), ["😂", "❤️"])
        self.assertEqual(reagir("3", reaction=""), ["❤️"])
        self.assertEqual(reagir("4", reaction="", reactions={}), [])

    def test_mensagem_antiga_nao_fica_repetindo(self):
        dados = {"id": "nunca-vi", "chatId": CHAT}
        self.assertEqual(self.webhook("message.revoked", dados, "a").status_code, 409)
        with patch.object(self.client, "post", wraps=self.client.post) as post:
            post.side_effect = lambda *a, headers, **k: type(self.client).post(
                self.client, *a, headers={**headers, "X-OpenWA-Retry-Count": "2"}, **k
            )
            self.assertEqual(self.webhook("message.revoked", dados, "a").status_code, 200)

    def test_copia_em_hd_nao_duplica_a_foto(self):
        self.webhook("message.received", self.msg("m2", hdCopyOf="m1"), "a")
        self.assertEqual(Mensagem.objects.count(), 1)

    def test_webhook_antigo_ganha_os_eventos_novos(self):
        Canal.objects.update(monitorar=True)
        with (
            patch.object(openwa, "listar_sessoes", return_value=[{"id": "s1", "status": "ready"}]),
            patch.object(openwa, "listar_webhooks") as listar,
            patch.object(openwa, "atualizar_webhook") as atualizar,
        ):
            url = f"http://localhost:8000/api/webhooks/openwa/{self.canal.id}/"
            listar.return_value = [{"id": "w1", "url": url, "active": True, "events": ["message.received"]}]
            with self.settings(WEBHOOK_BASE_URL="http://localhost:8000"):
                servicos.verificar_todos()
            atualizar.assert_called_once_with("s1", "w1", servicos.EVENTOS)


class TempoRealTests(RecursosBase):
    def setUp(self):
        super().setUp()
        self.vigia = tempo_real.Vigia()
        self.vigia.ler()

    def test_tudo_que_muda_na_tela_gera_aviso(self):
        acoes = {
            "recebida": lambda: self.webhook("message.received", self.msg("m2"), "a"),
            "lida": lambda: self.api.post(f"/api/conversas/{self.c.id}/lida/"),
            "enviada": lambda: self.enviar({"texto": "oi"}),
            "status": lambda: self.webhook("message.ack", {"id": "x1", "status": "read"}, "b"),
            "editada": lambda: self.webhook(
                "message.edited", {"messageId": "m2", "chatId": CHAT, "body": "z", "timestamp": 1766000100}, "c"
            ),
            "reação": lambda: self.webhook(
                "message.reaction", {"messageId": "m2", "chatId": CHAT, "senderId": "a", "reaction": "👍"}, "d"
            ),
            "apagada": lambda: self.webhook("message.revoked", {"id": "m2", "chatId": CHAT}, "e"),
            "arquivada": lambda: self.api.patch(f"/api/conversas/{self.c.id}/", {"arquivada": True}, format="json"),
        }
        for nome, acao in acoes.items():
            with self.subTest(nome):
                acao()
                self.assertEqual(self.vigia.ler()[0], {self.c.id})
                self.assertEqual(self.vigia.ler(), (set(), set()))

    def test_canal_que_cai_gera_aviso(self):
        self.canal.mudar_status("disconnected")
        self.assertEqual(self.vigia.ler()[1], {self.canal.id})

    def test_so_avisa_quem_pode_ver(self):
        ver = lambda u: "".join(tempo_real.visiveis(u, {self.c.id}, {self.canal.id}))  # noqa: E731
        self.assertIn(json.dumps({"ids": [self.c.id]}), ver(self.ana))
        self.assertIn("event: canais", ver(self.gestor))
        self.assertEqual(ver(self.bia), "")

    def test_transmissao(self):
        fila = queue.SimpleQueue()
        fila.put(({self.c.id}, set()))
        t = tempo_real.transmitir(self.ana, fila)
        self.assertIn("event: ola", next(t))
        self.assertIn("event: conversas", next(t))
        with patch.object(tempo_real, "MANTER_VIVO", 0.01):
            self.assertEqual(next(t), ": vivo\n\n")
        t.close()

    def test_exige_login_e_limita_telas(self):
        aceita = {"Accept": "text/event-stream"}
        self.assertEqual(self.client.get("/api/eventos/", headers=aceita).status_code, 401)
        with patch.object(tempo_real, "MAXIMO_POR_PROCESSO", 0):
            self.assertEqual(self.api.get("/api/eventos/", headers=aceita).status_code, 503)
        self.assertEqual(Canal.objects.count(), 1)
