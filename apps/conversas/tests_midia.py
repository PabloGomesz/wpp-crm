import shutil
import subprocess
import tempfile
from pathlib import Path
from unittest import skipUnless
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings

from apps.canais import openwa

from . import midia
from .models import Conversa, Mensagem
from .tests import Base


class MidiaTests(Base):
    def setUp(self):
        super().setUp()
        self.pasta = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.pasta)
        ajuste = override_settings(MEDIA_ROOT=self.pasta)
        ajuste.enable()
        self.addCleanup(ajuste.disable)

    def receber(self, tipo="image", baixar=None, **media):
        media = {"mimetype": "image/jpeg", "omitted": True, "sizeBytes": 5} | media
        with patch.object(openwa, "baixar_midia", **(baixar or {"return_value": (b"01234", "x/y")})) as b:
            r = self.webhook("message.received", self.msg(type=tipo, body="", media=media))
        self.assertEqual(r.status_code, 200)
        return Mensagem.objects.get(), b

    def arquivos(self):
        return [p for p in Path(self.pasta).rglob("*") if p.is_file()]

    def enviar(self, nome, conteudo, mimetype, mock=None, **campos):
        if not Conversa.objects.exists():
            self.webhook("message.received", self.msg("m0"), "k0")
        url = f"/api/conversas/{Conversa.objects.get().id}/arquivos/"
        with patch.object(openwa, "enviar_arquivo", **(mock or {"return_value": {"messageId": "x1"}})) as e:
            r = self.api.post(
                url, {"arquivo": SimpleUploadedFile(nome, conteudo, mimetype), **campos}, format="multipart"
            )
        return r, e

    def test_recebe_e_mostra(self):
        m, _ = self.receber()
        r = self.api.get(f"/api/mensagens/{m.pk}/arquivo/")
        self.assertEqual((r.status_code, r["Content-Type"], b"".join(r)), (200, "image/jpeg", b"01234"))
        lista = self.api.get("/api/conversas/").data["results"]
        self.assertEqual(lista[0]["previa"], "Foto")

    def test_so_quem_ve_a_conversa_baixa(self):
        m, _ = self.receber()
        self.assertEqual(self.logar(self.bia).get(f"/api/mensagens/{m.pk}/arquivo/").status_code, 404)
        self.assertEqual(self.client.get(f"/api/mensagens/{m.pk}/arquivo/").status_code, 401)

    def test_arquivo_apagado_so_para_o_gestor(self):
        m, _ = self.receber()
        url = f"/api/mensagens/{m.pk}/arquivo/"
        r = self.api.get(url)
        guardado = {"If-None-Match": r["ETag"]}
        b"".join(r)
        self.assertEqual(r["Cache-Control"], "private, no-cache")
        self.assertEqual(self.api.get(url, headers=guardado).status_code, 304)
        self.webhook("message.revoked", {"id": "m1", "chatId": "5511987654321@c.us"}, "r")
        self.assertEqual(self.api.get(url, headers=guardado).status_code, 404)
        lista = f"/api/conversas/{m.conversa_id}/mensagens/"
        self.assertIsNone(self.api.get(lista).data["mensagens"][0]["arquivo"])
        gestor = self.logar(self.gestor)
        self.assertEqual(b"".join(gestor.get(url)), b"01234")
        self.assertIsNotNone(gestor.get(lista).data["mensagens"][0]["arquivo"])

    def test_falha_ao_receber_baixa_depois(self):
        m, _ = self.receber(baixar={"side_effect": openwa.OpenWASemResposta("lento")})
        self.assertFalse(m.arquivo)
        url = f"/api/mensagens/{m.pk}/arquivo/"
        with patch.object(openwa, "baixar_midia", return_value=None):
            self.assertEqual(self.api.get(url).status_code, 404)
        with patch.object(openwa, "baixar_midia", return_value=(b"abc", "image/jpeg")) as b:
            self.assertEqual(b"".join(self.api.get(url)), b"abc")
            b"".join(self.api.get(url))
            b.assert_called_once()

    def test_html_e_svg_nunca_abrem_no_navegador(self):
        m, _ = self.receber("document", mimetype="text/html", filename="../../a.html")
        r = self.api.get(f"/api/mensagens/{m.pk}/arquivo/")
        self.assertEqual(r["Content-Type"], "application/octet-stream")
        self.assertIn("attachment", r["Content-Disposition"])
        self.assertEqual(r["X-Content-Type-Options"], "nosniff")
        b"".join(r)
        self.assertTrue(self.arquivos()[0].is_relative_to(Path(self.pasta, "mensagens")))

    def test_pdf_abre_e_foto_pode_ser_baixada(self):
        m, _ = self.receber("document", mimetype="application/pdf", filename="a.pdf")
        url = f"/api/mensagens/{m.pk}/arquivo/"
        r = self.api.get(url)
        self.assertEqual(r["Content-Type"], "application/pdf")
        self.assertTrue(r["Content-Disposition"].startswith("inline"))
        b"".join(r)
        r = self.api.get(url + "?baixar=1")
        self.assertTrue(r["Content-Disposition"].startswith("attachment"))
        b"".join(r)

    def test_faixas(self):
        m, _ = self.receber("video", mimetype="video/mp4")
        url = f"/api/mensagens/{m.pk}/arquivo/"
        r = self.api.get(url, headers={"Range": "bytes=1-2"})
        self.assertEqual((r.status_code, r.content, r["Content-Range"]), (206, b"12", "bytes 1-2/5"))
        self.assertEqual(self.api.get(url, headers={"Range": "bytes=3-"}).content, b"34")
        self.assertEqual(self.api.get(url, headers={"Range": "bytes=9-"}).status_code, 416)

    def test_envia_foto_e_documento(self):
        r, e = self.enviar("a.png", b"png", "image/png", texto="Olha")
        self.assertEqual((r.status_code, r.data["tipo"], r.data["status"]), (201, "image", "enviada"))
        self.assertEqual(e.call_args.args[2:5], ("image", b"png", "image/png"))
        self.assertEqual(e.call_args.kwargs, {"nome": "a.png", "legenda": "Olha", "citada": None})
        r, _ = self.enviar("p.pdf", b"pdf", "application/pdf", {"return_value": {"messageId": "x2"}})
        self.assertEqual((r.data["tipo"], r.data["arquivo"]["nome"]), ("document", "p.pdf"))

    def test_recusas(self):
        with patch("apps.conversas.serializers.TAMANHO_MAXIMO", 2):
            self.assertEqual(self.enviar("a.png", b"123", "image/png")[0].status_code, 400)
        self.assertEqual(self.enviar("a.mp3", b"1", "audio/mpeg", texto="oi")[0].status_code, 400)
        self.assertEqual(self.enviar("a.txt", b"1", "text/plain", voz="true")[0].status_code, 400)
        self.assertFalse(Mensagem.objects.filter(direcao="saida").exists())

    def test_copia_do_aviso_nao_deixa_arquivo_orfao(self):
        def corrida(*a, **k):
            with patch.object(openwa, "baixar_midia", return_value=(b"copia", "image/png")):
                self.webhook(
                    "message.sent",
                    self.msg("x1", fromMe=True, type="image", media={"mimetype": "image/png"}),
                    "k2",
                )
            return {"messageId": "x1"}

        with self.captureOnCommitCallbacks(execute=True):
            r, _ = self.enviar("a.png", b"original", "image/png", {"side_effect": corrida})
        self.assertEqual(r.status_code, 201)
        self.assertEqual(Mensagem.objects.filter(direcao="saida").count(), 1)
        self.assertEqual([p.read_bytes() for p in self.arquivos()], [b"original"])

    @skipUnless(shutil.which("ffmpeg"), "precisa do ffmpeg")
    def test_voz_e_convertida(self):
        webm = subprocess.run(
            "ffmpeg -v error -f lavfi -i sine=d=3 -c:a libopus -f webm -".split(), capture_output=True, check=True
        ).stdout
        executar = subprocess.run

        def com_desvio(comando, **k):
            # Microfones reais entregam o início alguns milissegundos antes do zero.
            if comando[0] == "ffmpeg":
                comando = [*comando[:1], "-itsoffset", "-0.0065", *comando[1:]]
            return executar(comando, **k)

        with patch.object(midia.subprocess, "run", com_desvio):
            r, e = self.enviar("gravacao", webm, "audio/webm;codecs=opus", voz="true")
        self.assertEqual((r.status_code, r.data["tipo"]), (201, "voice"))
        ogg = e.call_args.args[3]
        # Início negativo = OGG inválido, que o WhatsApp do celular se recusa a tocar.
        Path(self.pasta, "voz.ogg").write_bytes(ogg)
        inicio = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=start_time", "-of", "csv=p=0",
             str(Path(self.pasta, "voz.ogg"))], capture_output=True, check=True, text=True,
        ).stdout  # fmt: skip
        self.assertTrue(ogg.startswith(b"OggS"))
        self.assertEqual(float(inicio), 0)
        with self.assertRaises(midia.MidiaInvalida):
            midia.converter_voz(b"lixo", "audio/webm")
