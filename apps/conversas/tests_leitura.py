"""Quem cuida do lead no CRM (pré-venda, closer, CS) lê as conversas do lead atendidas por outra pessoa."""

from django.test import Client, override_settings
from rest_framework.test import APIClient

from apps.core.models import Usuario
from apps.core.tests import CRM, SEGREDO, passe

from . import tempo_real
from .models import Conversa
from .tests import Base


class LeituraDoLeadTests(Base):
    def setUp(self):
        super().setUp()
        self.webhook("message.received", self.msg())
        self.c = Conversa.objects.get()
        self.url = f"/api/conversas/{self.c.id}/"
        self.c.contato.crm_lead_id = "42"
        self.c.contato.save()

    def cuidando(self, usuario, *leads):
        usuario.crm_leads = leads
        api = APIClient()
        api.force_authenticate(usuario)
        return api

    def test_sem_o_lead_nao_ve_nada(self):
        bia = self.cuidando(self.bia, "7")
        self.assertEqual(bia.get("/api/conversas/", {"lead": "42"}).data["count"], 0)
        self.assertEqual(bia.get(self.url + "mensagens/").status_code, 404)

    def test_le_mas_nao_responde(self):
        bia = self.cuidando(self.bia, "42")
        # A lista de atendimento não muda: o histórico aparece só ao pedir pelo lead.
        self.assertEqual(bia.get("/api/conversas/").data["count"], 0)
        r = bia.get("/api/conversas/", {"lead": "42"})
        self.assertEqual((r.data["count"], r.data["results"][0]["somente_leitura"]), (1, True))
        self.assertEqual(r.data["results"][0]["previa_direcao"], "entrada")
        self.assertEqual(bia.get(self.url).status_code, 200)
        self.assertEqual(len(bia.get(self.url + "mensagens/").data["mensagens"]), 1)
        self.assertEqual(bia.post(self.url + "mensagens/", {"texto": "x"}, format="json").status_code, 403)
        self.assertEqual(bia.post(self.url + "arquivos/", {}, format="multipart").status_code, 403)
        self.assertEqual(bia.patch(self.url, {"arquivada": True}, format="json").status_code, 403)
        etiqueta = self.logar(self.gestor).post("/api/etiquetas/", {"nome": "Quente"}, format="json").data["id"]
        self.assertEqual(bia.put(f"{self.url}etiquetas/{etiqueta}/").status_code, 403)
        # Ler o histórico não zera as não lidas de quem atende.
        self.assertEqual(bia.post(self.url + "lida/").status_code, 204)
        self.c.refresh_from_db()
        self.assertEqual((self.c.nao_lidas, self.c.arquivada, self.c.etiquetas.count()), (1, False, 0))
        # Quem atende continua podendo tudo.
        r = self.api.get("/api/conversas/", {"lead": "42"})
        self.assertFalse(r.data["results"][0]["somente_leitura"])
        self.assertEqual(self.api.get("/api/conversas/").data["count"], 1)

    def test_lead_invalido_e_arquivada(self):
        bia = self.cuidando(self.bia, "42")
        self.api.patch(self.url, {"arquivada": True}, format="json")
        self.assertEqual(bia.get("/api/conversas/", {"lead": "42"}).data["count"], 1)
        self.assertEqual(bia.get("/api/conversas/", {"lead": "x"}).data["count"], 0)

    def test_tempo_real_avisa_quem_le(self):
        self.bia.crm_leads = ("42",)
        eventos = tempo_real.visiveis(self.bia, {self.c.id}, set())
        self.assertEqual(len(eventos), 1)
        self.bia.crm_leads = ()
        self.assertEqual(tempo_real.visiveis(self.bia, {self.c.id}, set()), [])


@override_settings(CRM_SEGREDO=SEGREDO, CRM_ORIGENS=[CRM], CSRF_TRUSTED_ORIGINS=[CRM], ALLOWED_HOSTS=["*"])
class LeadsNoPasseTests(Base):
    def setUp(self):
        super().setUp()
        self.webhook("message.received", self.msg())
        self.c = Conversa.objects.get()
        self.c.contato.crm_lead_id = "42"
        self.c.contato.save()
        self.navegador = Client(enforce_csrf_checks=True, headers={"origin": CRM})

    def entrar(self, **dados):
        return self.navegador.post("/api/entrar/", {"passe": passe(**dados)}, content_type="application/json")

    def test_leads_do_passe_valem_na_sessao(self):
        self.assertEqual(self.entrar(id=9, leads=[42, "x", True, "43"]).status_code, 200)
        r = self.navegador.get("/api/conversas/", {"lead": "42"})
        self.assertEqual((r.json()["count"], r.json()["results"][0]["somente_leitura"]), (1, True))
        self.assertEqual(self.navegador.session["crm_leads"], ["42", "43"])
        # Um passe novo atualiza a lista.
        self.entrar(id=9, leads=[])
        self.assertEqual(self.navegador.get("/api/conversas/", {"lead": "42"}).json()["count"], 0)

    def test_sem_leads_continua_funcionando(self):
        self.assertEqual(self.entrar(id=9).status_code, 200)
        self.assertEqual(self.navegador.get("/api/conversas/", {"lead": "42"}).json()["count"], 0)

    def test_recusa_lista_ruim(self):
        for ruim in ({"a": 1}, "42", list(range(5001))):
            self.assertEqual(self.entrar(id=9, leads=ruim).status_code, 403)
        self.assertFalse(Usuario.objects.filter(crm_id="9").exists())
