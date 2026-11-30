"""Dois cards da mesma OS na mesma fase: quem atua e quem vê é decidido por card, não pela OS."""
import unittest

from helpers import ADMIN, cliente_logado, criar_projeto, funcionario_id, fase_id, fase_ativa_id


class IsolamentoEntreCardsTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.admin = cliente_logado(ADMIN)
        cls.revisao = fase_id("Revisão Ortográfica")
        cls.envio = fase_id("Envio ao Cliente")
        cls.renato = funcionario_id("Renato")  # card A, fase atual
        cls.lucas = funcionario_id("Lucas")    # card B, fase atual
        cls.luiza = funcionario_id("Luiza")    # card A, etapa futura
        projeto = criar_projeto(cls.admin, [
            {"nome": "Card A", "fase_id": cls.revisao, "funcionario_id": cls.renato,
             "etapas_pre_definidas": [{"fase_id": cls.revisao}, {"fase_id": cls.envio, "funcionario_id": cls.luiza}]},
            {"nome": "Card B", "fase_id": cls.revisao, "funcionario_id": cls.lucas,
             "etapas_pre_definidas": [{"fase_id": cls.revisao}, {"fase_id": cls.envio}]},
        ])
        cls.a, cls.b = (o["id"] for o in projeto["objetos"])

    def board(self, email):
        res = cliente_logado(email).get("/api/kanban")
        return {o["id"]: o["relacao_funcionario"] for col in res.get_json() for o in col["objetos"]}

    def test_cada_um_ve_so_o_proprio_card(self):
        self.assertEqual(self.board("renato@mind.com.br").get(self.a), ["pendente"])
        self.assertNotIn(self.b, self.board("renato@mind.com.br"))
        self.assertEqual(self.board("lucas@mind.com.br").get(self.b), ["pendente"])
        self.assertNotIn(self.a, self.board("lucas@mind.com.br"))
        # Luiza só está no roadmap do card A
        self.assertEqual(self.board("luiza@mind.com.br").get(self.a), ["futuro"])
        self.assertNotIn(self.b, self.board("luiza@mind.com.br"))

    def test_funcionario_nao_conclui_card_em_que_nao_esta_na_fase(self):
        renato = cliente_logado("renato@mind.com.br")
        luiza = cliente_logado("luiza@mind.com.br")
        # Renato está na mesma fase, mas no outro card
        self.assertEqual(renato.post(f"/api/objetos/{self.b}/concluir-fase").status_code, 403)
        self.assertEqual(renato.post(f"/api/objeto-fase/{fase_ativa_id(self.admin, self.b)}/aprovar").status_code, 403)
        # Luiza está no roadmap do card A, mas não na fase atual
        self.assertEqual(luiza.post(f"/api/objetos/{self.a}/concluir-fase").status_code, 403)
        # Nada mudou
        for oid in (self.a, self.b):
            self.assertEqual(self.admin.get(f"/api/objetos/{oid}").get_json()["fase_atual_id"], self.revisao)


if __name__ == "__main__":
    unittest.main()
