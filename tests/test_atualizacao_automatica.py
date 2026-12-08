"""Versão dos dados: aumenta a cada alteração e é usada pelas telas para recarregar sozinhas."""
import unittest

from helpers import app, ADMIN, cliente_logado, criar_projeto, fase_id


class AtualizacaoAutomaticaTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.admin = cliente_logado(ADMIN)
        cls.revisao = fase_id("Revisão Ortográfica")

    def versao(self):
        return self.admin.get("/api/versao").get_json()["versao"]

    def test_alteracao_aumenta_a_versao(self):
        antes = self.versao()
        projeto = criar_projeto(self.admin, [{"nome": "V", "fase_id": self.revisao}])
        depois_criar = self.versao()
        self.assertGreater(depois_criar, antes)
        self.admin.post(f"/api/objetos/{projeto['objetos'][0]['id']}/comentarios", json={"texto": "oi"})
        self.assertGreater(self.versao(), depois_criar)

    def test_leitura_e_falha_nao_mudam_a_versao(self):
        antes = self.versao()
        self.admin.get("/api/kanban")
        self.admin.get("/api/prioridades")
        self.admin.post("/api/projetos", json={"os": ""})  # 400
        self.assertEqual(self.versao(), antes)

    def test_board_e_prioridades_informam_a_versao(self):
        v = str(self.versao())
        self.assertEqual(self.admin.get("/api/kanban").headers.get("X-Versao"), v)
        self.assertEqual(self.admin.get("/api/prioridades").headers.get("X-Versao"), v)

    def test_consulta_da_versao_exige_login(self):
        self.assertEqual(app.test_client().get("/api/versao").status_code, 401)
        self.assertEqual(cliente_logado("carol@mind.com.br").get("/api/versao").status_code, 200)


if __name__ == "__main__":
    unittest.main()
