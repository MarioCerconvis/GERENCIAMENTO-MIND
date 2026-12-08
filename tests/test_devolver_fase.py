"""Devolver o card para a fase anterior com motivo obrigatório."""
import unittest

from helpers import app, db, ADMIN, cliente_logado, criar_projeto, funcionario_id, fase_id
from models import Comentario, EmailPendente


class DevolverFaseTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.admin = cliente_logado(ADMIN)
        cls.layout = fase_id("Criação de Layout e Diagramação")
        cls.revisao = fase_id("Revisão Ortográfica")
        cls.envio = fase_id("Envio ao Cliente")
        cls.juliana = funcionario_id("Juliana")  # diagramação
        cls.renato = funcionario_id("Renato")    # revisão

    def card_na_revisao(self):
        """Roadmap Layout (Juliana) → Revisão (Renato) → Envio; card já na Revisão."""
        projeto = criar_projeto(self.admin, [{
            "nome": "Devolução", "fase_id": self.layout, "funcionario_id": self.juliana,
            "etapas_pre_definidas": [
                {"fase_id": self.layout},
                {"fase_id": self.revisao, "funcionario_id": self.renato},
                {"fase_id": self.envio},
            ],
        }])
        oid = projeto["objetos"][0]["id"]
        self.admin.post(f"/api/objetos/{oid}/concluir-fase")
        return oid

    def card(self, oid):
        return self.admin.get(f"/api/objetos/{oid}").get_json()

    def fila(self, func_id):
        return [i["objeto_id"] for i in self.admin.get(f"/api/prioridades/{func_id}").get_json()["itens"]]

    def test_card_informa_para_onde_volta(self):
        oid = self.card_na_revisao()
        anterior = self.card(oid)["fase_anterior"]
        self.assertEqual(anterior["fase_id"], self.layout)
        self.assertEqual(anterior["equipe"], ["Juliana"])

    def test_quem_esta_na_fase_devolve_com_motivo(self):
        oid = self.card_na_revisao()
        renato = cliente_logado("renato@mind.com.br")
        res = renato.post(f"/api/objetos/{oid}/devolver",
                          json={"motivo": "Faltou a legenda da figura 3.", "data_limite": "2030-05-10"})
        self.assertEqual(res.status_code, 200, res.get_json())
        c = self.card(oid)
        self.assertEqual(c["fase_atual_id"], self.layout)
        self.assertEqual([f["id"] for f in c["funcionarios_fase_atual"]], [self.juliana])
        self.assertEqual(c["sla_fase"]["data_limite"], "2030-05-10")
        self.assertIn(oid, self.fila(self.juliana))
        self.assertNotIn(oid, self.fila(self.renato))
        with app.app_context():
            comentario = Comentario.query.filter_by(objeto_id=oid).order_by(Comentario.id.desc()).first()
            self.assertIn("Faltou a legenda da figura 3.", comentario.texto)
            self.assertIn("Devolvido de «Revisão Ortográfica» para «Criação de Layout e Diagramação»", comentario.texto)
            self.assertTrue(EmailPendente.query.filter_by(destinatario="juliana@mind.com.br", tipo="devolucao").count())

    def test_depois_de_corrigir_o_card_segue_o_roadmap(self):
        oid = self.card_na_revisao()
        self.admin.post(f"/api/objetos/{oid}/devolver", json={"motivo": "Refazer capa."})
        self.admin.post(f"/api/objetos/{oid}/concluir-fase")  # Juliana corrigiu
        c = self.card(oid)
        self.assertEqual(c["fase_atual_id"], self.revisao)
        self.assertEqual([f["id"] for f in c["funcionarios_fase_atual"]], [self.renato])

    def test_depois_da_devolucao_nao_oferece_devolver_para_a_fase_seguinte(self):
        oid = self.card_na_revisao()
        self.admin.post(f"/api/objetos/{oid}/devolver", json={"motivo": "Refazer capa."})
        # De volta ao Layout (1ª etapa): não há fase anterior; a Revisão é a próxima
        self.assertIsNone(self.card(oid)["fase_anterior"])

    def test_card_fora_do_roadmap_volta_pelo_historico(self):
        projeto = criar_projeto(self.admin, [{"nome": "Sem roadmap", "fase_id": self.layout, "funcionario_id": self.juliana}])
        oid = projeto["objetos"][0]["id"]
        self.admin.post(f"/api/objetos/{oid}/mover-fase", json={"fase_id": self.revisao})  # fora do roadmap
        anterior = self.card(oid)["fase_anterior"]
        self.assertEqual((anterior["fase_id"], anterior["equipe"]), (self.layout, ["Juliana"]))

    def test_roadmap_com_fase_repetida_volta_para_a_etapa_certa(self):
        projeto = criar_projeto(self.admin, [{
            "nome": "Repetida", "fase_id": self.revisao, "funcionario_id": self.renato,
            "etapas_pre_definidas": [
                {"fase_id": self.revisao}, {"fase_id": self.layout, "funcionario_id": self.juliana},
                {"fase_id": self.revisao, "funcionario_id": self.renato}, {"fase_id": self.envio},
            ],
        }])
        oid = projeto["objetos"][0]["id"]
        self.admin.post(f"/api/objetos/{oid}/concluir-fase")  # Layout
        self.admin.post(f"/api/objetos/{oid}/concluir-fase")  # Revisão (2ª vez)
        self.assertEqual(self.card(oid)["fase_anterior"]["fase_id"], self.layout)
        self.admin.post(f"/api/objetos/{oid}/devolver", json={"motivo": "Ajustar tabela."})
        self.assertEqual(self.card(oid)["fase_anterior"]["fase_id"], self.revisao)  # etapa 1 do roadmap

    def test_motivo_e_obrigatorio(self):
        oid = self.card_na_revisao()
        res = self.admin.post(f"/api/objetos/{oid}/devolver", json={"motivo": "   "})
        self.assertEqual(res.status_code, 400)
        self.assertEqual(self.card(oid)["fase_atual_id"], self.revisao)

    def test_funcionario_fora_da_fase_nao_devolve(self):
        oid = self.card_na_revisao()
        juliana = cliente_logado("juliana@mind.com.br")  # está no histórico, não na fase atual
        self.assertEqual(juliana.post(f"/api/objetos/{oid}/devolver", json={"motivo": "x"}).status_code, 403)

    def test_primeira_fase_nao_tem_para_onde_voltar(self):
        projeto = criar_projeto(self.admin, [{"nome": "Início", "fase_id": self.layout, "funcionario_id": self.juliana}])
        oid = projeto["objetos"][0]["id"]
        self.assertIsNone(self.card(oid)["fase_anterior"])
        self.assertEqual(self.admin.post(f"/api/objetos/{oid}/devolver", json={"motivo": "x"}).status_code, 400)

    def test_aprovacoes_da_fase_anterior_sao_zeradas(self):
        oid = self.card_na_revisao()
        self.admin.post(f"/api/objetos/{oid}/devolver", json={"motivo": "Corrigir."})
        aprovacoes = self.card(oid)["aprovacao_funcionarios"]
        self.assertEqual([a["aprovado_em"] for a in aprovacoes], [None])

    def test_modulo_concluido_nao_e_devolvido(self):
        oid = self.card_na_revisao()
        self.admin.post(f"/api/objetos/{oid}/concluir-fase")  # Envio
        self.admin.post(f"/api/objetos/{oid}/concluir-fase")  # conclui o módulo
        self.assertEqual(self.admin.post(f"/api/objetos/{oid}/devolver", json={"motivo": "x"}).status_code, 400)


if __name__ == "__main__":
    unittest.main()
