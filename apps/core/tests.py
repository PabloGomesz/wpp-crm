import base64
import hashlib
import hmac
import json
import os
import time
from io import StringIO
from unittest.mock import patch

from django.core.management import call_command
from django.test import Client, TestCase, override_settings

from .models import Usuario

SEGREDO = "s" * 32
CRM = "https://crm.exemplo.com"


def passe(segredo=SEGREDO, **mudar):
    """Igual ao que o api.php gera: json, base64 sem '=' e assinatura em hexadecimal."""
    dados = {"para": "conversas", "id": 7, "nome": "João Ávila", "email": "j@x.com", "papel": "sdr", "exp": int(time.time()) + 60}
    corpo = base64.b64encode(json.dumps(dados | mudar).encode()).decode()
    corpo = corpo.replace("+", "-").replace("/", "_").rstrip("=")
    return f"{corpo}.{hmac.new(segredo.encode(), corpo.encode(), hashlib.sha256).hexdigest()}"


@override_settings(CRM_SEGREDO=SEGREDO, CRM_ORIGENS=[CRM], CSRF_TRUSTED_ORIGINS=[CRM], ALLOWED_HOSTS=["*"])
class LoginPeloCrmTests(TestCase):
    def setUp(self):
        self.navegador = Client(enforce_csrf_checks=True, headers={"origin": CRM})

    def entrar(self, valor):
        return self.navegador.post("/api/entrar/", {"passe": valor}, content_type="application/json")

    def test_entra_cria_o_usuario_e_usa_a_api(self):
        self.assertEqual(self.navegador.get("/api/eu/").status_code, 401)
        r = self.entrar(passe())
        self.assertEqual((r.status_code, r.json()["usuario"]["nome"], r.json()["usuario"]["papel"]), (200, "João Ávila", "atendente"))
        self.assertEqual(self.navegador.get("/api/eu/").json()["nome"], "João Ávila")
        self.assertLessEqual(self.navegador.session.get_expiry_age(), 1800)
        self.assertEqual(self.navegador.post("/api/sair/").status_code, 403)  # sem o CSRF
        self.assertEqual(self.navegador.post("/api/sair/", headers={"X-CSRFToken": r.json()["csrf"]}).status_code, 204)
        self.assertEqual(self.navegador.get("/api/eu/").status_code, 401)
        self.assertFalse(Usuario.objects.get().has_usable_password())

    def test_papel_e_nome_acompanham_o_crm(self):
        for papel, esperado in (("admin", True), ("sdr", False), ("lider", True), ("closer", False), ("novo", False)):
            self.entrar(passe(papel=papel, nome=papel))
            u = Usuario.objects.get()
            self.assertEqual((u.eh_gestor, u.nome, u.is_staff), (esperado, papel, False))

    def test_recusa_passe_ruim(self):
        bom = passe()
        corpo, assinatura = bom.split(".")
        outro = passe(id=1, papel="admin").split(".")[0]
        ruins = [
            "", "x", "é.é", corpo, corpo + ".", outro + "." + assinatura, passe("z" * 32),
            passe(exp=int(time.time()) - 120), passe(exp=int(time.time()) + 9999), passe(para="outro"),
            passe(id=None), passe(exp="x"),
        ]  # fmt: skip
        for ruim in ruins:
            self.assertEqual(self.entrar(ruim).status_code, 403, ruim)
        for corpo in ("[]", '{"passe": 1}', "null"):
            r = self.navegador.post("/api/entrar/", corpo, content_type="application/json")
            self.assertEqual(r.status_code, 403)
        with self.settings(CRM_SEGREDO=""):
            self.assertEqual(self.entrar(passe("")).status_code, 403)
        self.assertFalse(Usuario.objects.exists())

    def test_nao_abre_conta_de_administrador_nem_desativada(self):
        Usuario.objects.create_superuser("dono", password="x", crm_id="7")
        self.assertEqual(self.entrar(passe()).status_code, 403)
        Usuario.objects.create_user("saiu", crm_id="8", is_active=False)
        self.assertEqual(self.entrar(passe(id=8)).status_code, 403)

    def test_cors_so_para_o_crm(self):
        def previa(origem, caminho="/api/conversas/"):
            return Client().options(caminho, headers={"origin": origem, "access-control-request-method": "PUT"})

        r = previa(CRM)
        self.assertEqual((r.status_code, r["Access-Control-Allow-Origin"], r["Access-Control-Allow-Credentials"]), (204, CRM, "true"))
        for r in (previa("https://mau.com"), previa("null"), previa(CRM, "/admin/")):
            self.assertNotIn("Access-Control-Allow-Origin", r)
        self.assertEqual(self.navegador.get("/api/eu/")["Access-Control-Allow-Origin"], CRM)


class CriarAdminTests(TestCase):
    def criar(self, usuario, senha):
        with patch.dict(os.environ, ADMIN_USUARIO=usuario, ADMIN_SENHA=senha):
            call_command("criar_admin", stdout=StringIO(), stderr=StringIO())

    def test_cria_uma_vez_so(self):
        self.criar("", "")
        self.criar("dono", "curta")
        self.assertFalse(Usuario.objects.exists())
        self.criar("dono", "senha-bem-longa")
        self.criar("outro", "senha-bem-longa")
        u = Usuario.objects.get()
        self.assertEqual((u.username, u.is_superuser, u.check_password("senha-bem-longa")), ("dono", True, True))
