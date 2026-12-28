import shutil
import tempfile
from collections import namedtuple
from datetime import timedelta
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from django.core.files.base import ContentFile
from django.core.management import call_command
from django.test import override_settings
from django.utils import timezone

from apps.canais import openwa

from . import limpeza
from .models import Conversa, Mensagem
from .tests import Base

Uso = namedtuple("Uso", "total used free")


class LimpezaTests(Base):
    def setUp(self):
        super().setUp()
        self.pasta = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.pasta)
        ajuste = override_settings(MEDIA_ROOT=self.pasta, MIDIA_DIAS=365, DOCUMENTOS_DIAS=0)
        ajuste.enable()
        self.addCleanup(ajuste.disable)
        self.webhook("message.received", self.msg())
        self.c = Conversa.objects.get()

    def criar(self, id, tipo, dias):
        m = Mensagem.objects.create(
            conversa=self.c, id_externo=id, direcao="entrada", status="recebida", tipo=tipo, texto="legenda",
            mimetype="image/jpeg", tamanho=3, enviada_em=timezone.now() - timedelta(days=dias),
        )  # fmt: skip
        m.arquivo.save("", ContentFile(b"abc"))
        return m

    def arquivos(self):
        return len([p for p in self.pasta.rglob("*") if p.is_file()])

    def test_apaga_so_o_arquivo_vencido(self):
        velha, nova = self.criar("v", "image", 366), self.criar("n", "image", 364)
        contrato = self.criar("d", "document", 3000)
        self.assertEqual((limpeza.limpar(), limpeza.limpar()), ((1, 3), (0, 0)))
        for m in (velha, nova, contrato):
            m.refresh_from_db()
        self.assertEqual((bool(velha.arquivo), bool(nova.arquivo), bool(contrato.arquivo)), (False, True, True))
        self.assertEqual(self.arquivos(), 2)
        tela = {m["id"]: m for m in self.api.get(f"/api/conversas/{self.c.id}/mensagens/").data["mensagens"]}
        m = tela[velha.pk]
        self.assertEqual((m["texto"], m["arquivo"], m["arquivo_expirado"]), ("legenda", None, True))
        self.assertFalse(tela[nova.pk]["arquivo_expirado"])
        with patch.object(openwa, "baixar_midia") as b:
            self.assertEqual(self.api.get(f"/api/mensagens/{velha.pk}/arquivo/").status_code, 404)
        b.assert_not_called()

    def test_prazos(self):
        self.criar("v", "video", 400)
        self.criar("d", "document", 400)
        for midia, documentos, esperado in ((0, 0, 0), (365, 0, 1), (0, 365, 1), (365, 365, 2), (500, 500, 0)):
            with self.settings(MIDIA_DIAS=midia, DOCUMENTOS_DIAS=documentos):
                self.assertEqual(limpeza.vencidos().count(), esperado)

    def test_simular_nao_apaga(self):
        self.criar("v", "image", 400)
        saida = StringIO()
        call_command("limpar_arquivos", "--simular", stdout=saida)
        self.assertEqual((self.arquivos(), "1 arquivos" in saida.getvalue()), (1, True))
        call_command("limpar_arquivos", stdout=saida)
        self.assertEqual(self.arquivos(), 0)

    def test_um_arquivo_com_problema_nao_impede_os_outros(self):
        a, b = self.criar("a", "image", 401), self.criar("b", "image", 400)
        apagar = a.arquivo.storage.delete

        def falhar(nome):
            if nome == a.arquivo.name:
                raise PermissionError("x")
            apagar(nome)

        with patch("django.core.files.storage.FileSystemStorage.delete", side_effect=falhar):
            self.assertEqual(limpeza.limpar(), (1, 3))
        a.refresh_from_db()
        self.assertTrue(a.arquivo)

    def test_verificador_limpa_e_avisa_do_disco(self):
        self.criar("v", "image", 400)
        erro = StringIO()
        with patch.object(limpeza.shutil, "disk_usage", return_value=Uso(100 * limpeza.GB, 0, limpeza.GB)):
            call_command("verificar_canais", stdout=StringIO(), stderr=erro)
        self.assertEqual((self.arquivos(), "Pouco espaço" in erro.getvalue()), (0, True))

    def test_niveis_e_permissao(self):
        gestor = self.logar(self.gestor)
        self.assertEqual(self.api.get("/api/armazenamento/").status_code, 403)
        for livre, nivel in ((50, "ok"), (9, "aviso"), (1, "critico")):
            with patch.object(limpeza.shutil, "disk_usage", return_value=Uso(100, 0, livre * limpeza.GB)):
                self.assertEqual(gestor.get("/api/armazenamento/").data["nivel"], nivel)

    def test_disco_cheio_nao_perde_a_mensagem(self):
        media = {"mimetype": "image/jpeg", "omitted": True}
        with patch.object(openwa, "baixar_midia", return_value=(b"1", "x/y")), patch(
            "django.core.files.storage.FileSystemStorage.save", side_effect=OSError(28, "No space left")
        ):
            r = self.webhook("message.received", self.msg("f", type="image", media=media), "k2")
        self.assertEqual((r.status_code, Mensagem.objects.filter(id_externo="f").count()), (200, 1))
