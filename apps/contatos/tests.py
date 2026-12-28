import shutil
import tempfile
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase, override_settings
from django.utils import timezone

from apps.canais import openwa
from apps.conversas.models import Conversa
from apps.conversas.tests import Base

from . import perfil
from .models import Contato
from .servicos import obter_contato

JPEG = b"\xff\xd8\xff"


class PerfilTests(Base):
    def setUp(self):
        super().setUp()
        pasta = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, pasta)
        ajuste = override_settings(MEDIA_ROOT=pasta)
        ajuste.enable()
        self.addCleanup(ajuste.disable)
        self.pasta = Path(pasta)
        self.webhook("message.received", self.msg())
        self.contato = Contato.objects.get()

    def buscar(self, foto=JPEG, vencer=True, erro=None, **dados):
        if vencer:
            Contato.objects.update(perfil_em=None)
        with (
            patch.object(openwa, "obter_contato", return_value=dados, side_effect=erro) as o,
            patch.object(openwa, "foto_do_contato", return_value=foto and "https://x"),
            patch.object(openwa, "baixar_foto", return_value=foto),
        ):
            perfil.atualizar(self.contato.pk, "s1")
        self.contato.refresh_from_db()
        return o

    def na_lista(self, api=None):
        return (api or self.api).get("/api/conversas/").data["results"][0]["contato"]

    def fotos(self):
        return [p for p in self.pasta.rglob("*") if p.is_file()]

    def test_foto_e_nome_da_agenda(self):
        antes = Conversa.objects.get().versao
        self.buscar(name="Rogério Oficina")
        c = self.na_lista()
        self.assertEqual(c["nome"], "Rogério Oficina")
        self.assertGreater(Conversa.objects.get().versao, antes)
        r = self.api.get(c["foto"])
        self.assertEqual((r.status_code, r["Content-Type"], b"".join(r)), (200, "image/jpeg", JPEG))
        self.assertEqual(self.logar(self.bia).get(c["foto"]).status_code, 404)
        self.assertEqual(self.client.get(c["foto"]).status_code, 401)

    def test_foto_trocada_e_removida(self):
        self.buscar()
        antiga, versao = self.na_lista()["foto"], Conversa.objects.get().versao
        self.buscar()
        self.assertEqual((self.na_lista()["foto"], Conversa.objects.get().versao), (antiga, versao))
        self.buscar(foto=JPEG + b"2")
        self.assertNotEqual(self.na_lista()["foto"], antiga)
        self.assertEqual(len(self.fotos()), 1)
        self.buscar(foto=None)
        self.assertEqual((self.na_lista()["foto"], self.fotos()), (None, []))

    def test_busca_uma_vez_por_dia_e_tenta_de_novo_se_falhar(self):
        self.assertTrue(self.buscar().called)
        self.assertFalse(self.buscar(vencer=False).called)
        self.buscar(erro=openwa.OpenWALimite("x", 429))
        self.assertTrue(self.contato.foto)
        self.assertFalse(perfil.vencido(self.contato))
        self.contato.perfil_em -= timedelta(minutes=11)
        self.assertTrue(perfil.vencido(self.contato))

    def test_qual_nome_vence(self):
        self.buscar(name="Da agenda")
        self.webhook("message.received", self.msg("m2"), "k2")
        self.assertEqual(self.na_lista()["nome"], "Da agenda")
        obter_contato(telefone=self.contato.telefone, nome="Digitado", origem=Contato.Origem.MANUAL)
        self.buscar(name="Da agenda")
        self.assertEqual(self.contato.nome, "Digitado")

    def test_unir_contatos_nao_deixa_foto_orfa(self):
        self.buscar()
        with self.captureOnCommitCallbacks(execute=True):
            obter_contato(lid="99@lid")
            Contato.objects.filter(lid="99@lid").update(foto="contatos/x")
            (self.pasta / "contatos/x").write_bytes(JPEG)
            obter_contato(telefone=self.contato.telefone, lid="99@lid")
        self.contato.refresh_from_db()
        self.assertEqual((self.contato.lid, len(self.fotos())), ("99@lid", 1))
        self.assertTrue(self.contato.foto)

    def test_a_lista_pede_e_a_fila_so_aceita_vencidos_de_numero_conectado(self):
        self.na_lista()
        conversa = self.pedir.call_args.args[0][0]
        fila = perfil.Fila()
        fila.rodando = True  # sem iniciar a thread
        fila.pedir([conversa, conversa])
        self.assertEqual((fila.itens.qsize(), fila.itens.get()), (1, (self.contato.pk, "s1")))
        fila.esperando.clear()
        conversa.canal.status = "disconnected"
        fila.pedir([conversa])
        conversa.canal.status, conversa.contato.perfil_em = "ready", timezone.now()
        fila.pedir([conversa])
        self.assertTrue(fila.itens.empty())


class OpenWATests(SimpleTestCase):
    def test_tenta_o_telefone_quando_nao_conhece_o_lid(self):
        with patch.object(openwa, "_chamar", side_effect=[openwa.OpenWAErro("x", 404), {"name": "A"}]) as c:
            self.assertEqual(openwa.obter_contato("s1", ["1@lid", "2@c.us"]), {"name": "A"})
        self.assertEqual(c.call_count, 2)

    def test_so_baixa_jpeg_do_whatsapp(self):
        for url in ("http://pps.whatsapp.net/a", "https://localhost/a", "https://xwhatsapp.net/a"):
            with patch.object(openwa.requests, "get") as g, self.assertRaises(openwa.OpenWAErro):
                openwa.baixar_foto(url)
            g.assert_not_called()
        with patch.object(openwa.requests, "get") as g:
            g.return_value.__enter__.return_value = SimpleNamespace(
                status_code=200, raw=SimpleNamespace(read=lambda n: b"<html>")
            )
            with self.assertRaises(openwa.OpenWAErro):
                openwa.baixar_foto("https://pps.whatsapp.net/a")
