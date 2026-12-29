from datetime import timedelta
from io import StringIO
from unittest.mock import patch

from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from apps.core.models import Usuario

from . import openwa, servicos
from .models import Canal


class DesconectarTests(TestCase):
    def desconectar(self, status_depois):
        gestor = Usuario.objects.create_user("gestor", papel="gestor")
        canal = Canal.objects.create(nome="Ana", sessao_id="s1", status="qr_ready")
        api = APIClient()
        api.force_authenticate(gestor)
        with (
            patch.object(openwa, "sair_da_sessao", side_effect=openwa.OpenWAErro("sem aparelho", 409)),
            patch.object(openwa, "obter_sessao", return_value={"id": "s1", "status": status_depois}),
        ):
            return api.post(f"/api/canais/{canal.id}/desconectar/")

    def test_com_qr_na_tela(self):
        r = self.desconectar("disconnected")
        self.assertEqual((r.status_code, r.data["status"]), (200, "disconnected"))

    def test_falha_de_verdade(self):
        self.assertEqual(self.desconectar("ready").status_code, 502)


class VerificacaoTests(TestCase):
    def setUp(self):
        self.ana = Usuario.objects.create_user("ana")
        self.gestor = Usuario.objects.create_user("gestor", papel="gestor")
        self.canal = Canal.objects.create(nome="Ana", sessao_id="s1", status="ready", monitorar=True)
        self.canal.acessos.add(self.ana)

    def verificar(self, minutos=0, **mock):
        with (
            patch.object(openwa, "listar_sessoes", **mock),
            patch.object(servicos, "_garantir_webhook"),
            patch("django.utils.timezone.now", return_value=self.inicio + timedelta(minutes=minutos)),
        ):
            call_command("verificar_canais", stdout=StringIO())
            self.canal.refresh_from_db()
            return self.canal.fora_do_ar

    inicio = timezone.now()
    ok = {"return_value": [{"id": "s1", "status": "ready"}]}
    caiu = {"return_value": [{"id": "s1", "status": "disconnected"}]}

    def test_avisa_so_depois_da_tolerancia_e_limpa_ao_voltar(self):
        self.assertFalse(self.verificar(0, **self.caiu))
        self.assertFalse(self.verificar(1, **self.caiu))
        self.assertTrue(self.verificar(2, **self.caiu))
        self.assertEqual(self.canal.caiu_em, self.inicio)
        self.assertFalse(self.verificar(3, **self.ok))
        self.assertIsNone(self.canal.caiu_em)

    def test_openwa_fora_do_ar_ou_sessao_apagada_contam_como_queda(self):
        fora, lento = openwa.OpenWAErro("fora do ar"), openwa.OpenWASemResposta("x")
        for mock in ({"side_effect": fora}, {"side_effect": lento}, {"return_value": []}):
            self.verificar(0, **mock)
            self.assertTrue(self.verificar(5, **mock), mock)
            Canal.objects.update(sessao_id="s1", status="ready", caiu_em=None)

    def test_desconectar_de_proposito_nao_avisa(self):
        self.canal.mudar_status("disconnected")
        with (
            patch.object(openwa, "sair_da_sessao"),
            patch.object(openwa, "obter_sessao", return_value=self.caiu["return_value"][0]),
        ):
            servicos.desconectar(self.canal)
        self.canal.refresh_from_db()
        self.assertEqual((self.canal.monitorar, self.canal.caiu_em), (False, None))
        self.canal.mudar_status("disconnected")
        self.assertIsNone(self.canal.caiu_em)

    def test_quem_ve_o_aviso(self):
        Canal.objects.update(status="disconnected", caiu_em=timezone.now() - timedelta(minutes=3))
        bia = Usuario.objects.create_user("bia")
        for usuario, esperado in ((self.ana, [True]), (self.gestor, [True]), (bia, [])):
            api = APIClient()
            api.force_authenticate(usuario)
            self.assertEqual([c["fora_do_ar"] for c in api.get("/api/canais/").data], esperado)

    def test_limite_de_consultas_nao_e_queda(self):
        limite = {"side_effect": openwa.OpenWALimite("x", 429)}
        self.verificar(0, **limite)
        self.assertFalse(self.verificar(5, **limite))
        self.assertEqual((self.canal.status, self.canal.caiu_em), ("ready", None))
        with patch("requests.request") as r:
            r.return_value.status_code = 429
            with self.assertRaises(openwa.OpenWALimite):
                openwa.listar_sessoes()

    def test_tela_nao_consulta_o_openwa_toda_hora(self):
        api = APIClient()
        api.force_authenticate(self.gestor)
        url = f"/api/canais/{self.canal.id}/"
        with patch.object(openwa, "obter_sessao", return_value={"id": "s1", "status": "ready"}) as obter:
            for _ in range(5):
                self.assertTrue(api.get(url).data["ativo"])
            obter.assert_called_once()
        Canal.objects.update(verificado_em=None)
        with patch.object(openwa, "obter_sessao", side_effect=openwa.OpenWALimite("x", 429)):
            self.assertEqual(api.get(url).status_code, 200)
