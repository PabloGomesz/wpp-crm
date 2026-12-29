"""Vários números: o gestor conecta, libera para quem vai atender, e quem tem acesso pega as conversas."""

from unittest.mock import patch

from rest_framework.test import APIClient

from apps.conversas.models import Conversa
from apps.conversas.tests import Base
from apps.core.models import Usuario

from . import openwa
from .models import Canal


class NumerosTests(Base):
    def setUp(self):
        super().setUp()
        self.ana.crm_id, self.bia.crm_id, self.gestor.crm_id = "10", "11", "1"
        for u in (self.ana, self.bia, self.gestor):
            u.save()
        self.adm = self.logar(self.gestor)
        self.bi = self.logar(self.bia)
        self.webhook("message.received", self.msg())
        self.c = Conversa.objects.get()
        self.url = f"/api/conversas/{self.c.id}/"

    def acessos(self, *pessoas, transferir=None, canal=None):
        corpo = {"acessos": [{"id": int(p.crm_id), "nome": p.nome} for p in pessoas]}
        if transferir is not None:
            corpo["transferir"] = transferir
        return self.adm.patch(f"/api/canais/{(canal or self.canal).id}/", corpo, format="json")

    def test_so_o_gestor_cria_e_libera_numeros(self):
        self.assertEqual(self.api.post("/api/canais/", {"nome": "Novo"}, format="json").status_code, 403)
        self.assertEqual(self.api.patch(f"/api/canais/{self.canal.id}/", {"nome": "x"}, format="json").status_code, 403)
        self.assertEqual(self.api.post(f"/api/canais/{self.canal.id}/conectar/").status_code, 403)
        self.assertEqual(self.adm.post("/api/canais/", {"nome": " "}, format="json").status_code, 400)
        r = self.adm.post("/api/canais/", {"nome": "54 99999-0000 - Bruna", "acessos": [{"id": 20, "nome": "Bruna"}]}, format="json")
        self.assertEqual((r.status_code, r.data["nome"], r.data["acessos"]), (201, "54 99999-0000 - Bruna", [{"id": "20", "nome": "Bruna"}]))
        # A Bruna ainda não tinha entrado nas conversas: fica cadastrada e é reconhecida no primeiro acesso.
        self.assertTrue(Usuario.objects.filter(crm_id="20", first_name="Bruna").exists())

    def test_cada_um_ve_os_numeros_liberados_para_ele(self):
        Canal.objects.create(nome="Outro")
        self.assertEqual([c["nome"] for c in self.api.get("/api/canais/").data], ["Ana"])
        self.assertEqual(self.bi.get("/api/canais/").data, [])
        self.assertEqual(len(self.adm.get("/api/canais/").data), 2)
        # Só quem conecta (o gestor) vê o QR code.
        Canal.objects.filter(pk=self.canal.pk).update(status="qr_ready")
        with patch.object(openwa, "obter_qr", return_value="data:image/png;base64,x") as qr:
            self.assertIsNone(self.api.get(f"/api/canais/{self.canal.id}/").data["qr"])
            qr.assert_not_called()

    def test_quem_tem_acesso_ve_e_pega_a_conversa_sem_dono(self):
        self.assertEqual(self.bi.get("/api/conversas/").data["count"], 0)
        self.assertEqual(self.bi.post(self.url + "pegar/").status_code, 404)
        self.acessos(self.ana, self.bia)
        lista = self.bi.get("/api/conversas/").data["results"]
        self.assertEqual((lista[0]["pode_pegar"], lista[0]["somente_leitura"]), (True, False))
        r = self.bi.post(self.url + "pegar/")
        self.assertEqual((r.status_code, r.data["dono"]["nome"], r.data["pode_pegar"]), (200, "bia", False))
        # A Ana chegou depois: vê a conversa, mas não pega nem responde.
        self.assertEqual(self.api.post(self.url + "pegar/").status_code, 409)
        ana = self.api.get("/api/conversas/").data["results"][0]
        self.assertEqual((ana["somente_leitura"], ana["pode_pegar"]), (True, False))
        self.assertEqual(self.api.post(self.url + "mensagens/", {"texto": "x"}).status_code, 403)

    def test_responder_uma_conversa_sem_dono_pega_ela(self):
        with patch.object(openwa, "enviar_texto", return_value={"messageId": "x1"}):
            self.assertEqual(self.api.post(self.url + "mensagens/", {"texto": "Oi"}, format="json").status_code, 201)
        self.c.refresh_from_db()
        self.assertEqual(self.c.dono, self.ana)

    def test_gestor_troca_o_dono_so_para_quem_tem_acesso(self):
        self.assertEqual(self.adm.patch(self.url, {"dono": self.bia.id}, format="json").status_code, 400)
        self.acessos(self.ana, self.bia)
        self.assertEqual(self.adm.patch(self.url, {"dono": self.bia.id}, format="json").status_code, 200)
        opcoes = self.adm.get("/api/usuarios/", {"canal": str(self.canal.id)}).data
        self.assertEqual(sorted(o["nome"] for o in opcoes), ["ana", "bia", "gestor"])
        self.assertEqual(self.adm.get("/api/usuarios/", {"canal": "x"}).data, [])

    def test_quem_perde_o_acesso_passa_as_conversas_adiante(self):
        self.c.pegar(self.ana)
        self.acessos(self.bia)  # sem dizer para quem: ficam sem dono
        self.c.refresh_from_db()
        self.assertIsNone(self.c.dono)
        self.acessos(self.ana, self.bia)
        self.c.pegar(self.ana)
        r = self.acessos(self.bia, transferir={"10": 11})
        self.assertEqual(r.status_code, 200)
        self.c.refresh_from_db()
        self.assertEqual(self.c.dono, self.bia)
        self.assertEqual(self.api.get("/api/conversas/").data["count"], 0)
        # Só dá para passar para quem continua no número; nada muda se não der.
        r = self.acessos(transferir={"11": 10})
        self.assertEqual(r.status_code, 400)
        self.assertEqual(list(self.canal.acessos.all()), [self.bia])

    def test_arquivar_desconecta_e_esconde(self):
        with patch.object(openwa, "sair_da_sessao") as sair, patch.object(openwa, "obter_sessao", return_value={"id": "s1", "status": "disconnected"}):
            r = self.adm.patch(f"/api/canais/{self.canal.id}/", {"arquivado": True}, format="json")
        self.assertEqual((r.status_code, r.data["arquivado"]), (200, True))
        sair.assert_called_once()
        self.assertEqual(self.adm.get("/api/canais/").data, [])
        self.assertEqual(len(self.adm.get("/api/canais/", {"arquivados": "1"}).data), 1)
        # O histórico continua lá.
        self.assertEqual(self.api.get("/api/conversas/").data["count"], 1)

    def test_nova_conversa_escolhe_o_numero_e_fica_com_quem_abriu(self):
        outro = Canal.objects.create(nome="Ana 2", sessao_id="s2", status="ready")
        outro.acessos.add(self.ana)
        verificar = patch.object(openwa, "verificar_numero", return_value="5511911112222")
        lid = patch.object(openwa, "lid_do_telefone", return_value=None)
        with verificar, lid:
            r = self.api.post("/api/conversas/", {"telefone": "11 91111-2222"}, format="json")
            self.assertEqual((r.status_code, r.data["erro"]), (409, "Escolha por qual número a conversa vai sair."))
            r = self.api.post("/api/conversas/", {"telefone": "11 91111-2222", "canal": str(outro.id)}, format="json")
            self.assertEqual((r.status_code, r.data["canal"]["nome"], r.data["dono"]["nome"]), (201, "Ana 2", "ana"))
            r = self.bi.post("/api/conversas/", {"telefone": "11 91111-2222", "canal": str(outro.id)}, format="json")
            self.assertEqual((r.status_code, r.data["erro"]), (409, "Este número não está liberado para você."))
            r = self.bi.post("/api/conversas/", {"telefone": "11 91111-2222"}, format="json")
            self.assertEqual(r.status_code, 409)

    def test_ninguem_ve_o_numero_dos_outros_pelo_tempo_real(self):
        from apps.conversas.tempo_real import visiveis

        self.assertEqual(visiveis(self.bia, [self.c.id], [self.canal.id]), [])
        self.assertEqual(len(visiveis(self.ana, [self.c.id], [self.canal.id])), 2)

    def test_quem_ainda_nao_entrou_ja_pode_ser_liberado(self):
        self.acessos(self.ana, Usuario(crm_id="30", first_name="Carla"))
        carla = Usuario.objects.get(crm_id="30")
        self.assertEqual(list(carla.canais.all()), [self.canal])
        self.assertEqual(APIClient().get("/api/canais/").status_code, 401)
