from apps.contatos.servicos import obter_contato

from .models import Conversa, Etiqueta
from .tests import Base


class EtiquetaTests(Base):
    def setUp(self):
        super().setUp()
        self.webhook("message.received", self.msg())
        self.c = Conversa.objects.get()
        self.chefe = self.logar(self.gestor)
        self.e = self.criar("Reunião confirmada").data["id"]
        self.url = f"/api/conversas/{self.c.id}/etiquetas/{self.e}/"

    def criar(self, nome, cor="#00aa55", api=None):
        return (api or self.chefe).post("/api/etiquetas/", {"nome": nome, "cor": cor}, format="json")

    def versao(self):
        return Conversa.objects.get(pk=self.c.pk).versao

    def lista(self, api=None, **filtros):
        return (api or self.api).get("/api/conversas/", filtros).data["results"]

    def test_so_o_gestor_mexe_na_lista(self):
        um = f"/api/etiquetas/{self.e}/"
        self.assertEqual(self.criar("X", api=self.api).status_code, 403)
        self.assertEqual(self.api.patch(um, {"nome": "X"}, format="json").status_code, 403)
        self.assertEqual(self.api.delete(um).status_code, 403)
        self.assertEqual([e["nome"] for e in self.api.get("/api/etiquetas/").data], ["Reunião confirmada"])
        self.assertEqual(self.client.get("/api/etiquetas/").status_code, 401)

    def test_recusa_nome_repetido_e_cor_invalida(self):
        self.criar("Quente")
        for nome, cor in (("QUENTE", "#000000"), ("  quente ", "#000000"), (" ", "#000000"), ("Y", "red;x"), ("Y", "#000000\n0")):
            self.assertEqual(self.criar(nome, cor).status_code, 400, (nome, cor))
        self.assertEqual(self.chefe.patch(f"/api/etiquetas/{self.e}/", {"nome": "quente"}, format="json").status_code, 400)

    def test_atendente_marca_filtra_e_desmarca(self):
        antes = self.versao()
        for _ in range(2):
            r = self.api.put(self.url)
        self.assertEqual(r.data["etiquetas"], [{"id": self.e, "nome": "Reunião confirmada", "cor": "#00aa55"}])
        self.assertGreater(self.versao(), antes)
        outra = self.criar("Outra").data["id"]
        self.assertEqual((len(self.lista(etiqueta=self.e)), len(self.lista(etiqueta=outra))), (1, 0))
        self.assertEqual(self.api.delete(self.url).data["etiquetas"], [])
        self.assertEqual(self.lista(etiqueta=self.e), [])

    def test_nao_marca_conversa_dos_outros_nem_conta(self):
        bia = self.logar(self.bia)
        self.assertEqual(bia.put(self.url).status_code, 404)
        self.api.put(self.url)
        usos = [api.get("/api/etiquetas/").data[0]["conversas"] for api in (bia, self.api, self.chefe)]
        self.assertEqual(usos, [0, 1, 1])

    def test_renomear_e_excluir_avisam_as_telas(self):
        self.api.put(self.url)
        antes = self.versao()
        self.chefe.patch(f"/api/etiquetas/{self.e}/", {"nome": "Fechou"}, format="json")
        self.assertEqual((self.lista()[0]["etiquetas"][0]["nome"], self.versao()), ("Fechou", antes + 1))
        self.assertEqual(self.chefe.delete(f"/api/etiquetas/{self.e}/").status_code, 204)
        self.assertEqual((self.lista()[0]["etiquetas"], self.versao()), ([], antes + 2))

    def test_unir_contatos_junta_as_etiquetas(self):
        self.webhook("message.received", self.msg("o1", chat="99@lid"), "k2")
        duplicada = Conversa.objects.exclude(pk=self.c.pk).get()
        duplicada.etiquetas.add(self.e)
        obter_contato(telefone="5511987654321", lid="99@lid")
        self.assertEqual(list(Conversa.objects.get().etiquetas.all()), [Etiqueta.objects.get()])

    def test_lista_nao_faz_uma_consulta_por_conversa(self):
        self.api.put(self.url)
        with self.assertNumQueries(4):  # contagem, conversas, etiquetas e os números liberados
            self.lista()
