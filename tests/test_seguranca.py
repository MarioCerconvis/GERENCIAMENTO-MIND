"""Nenhuma rota da API devolve dados sem login."""
import unittest

from helpers import app

# Rotas que podem ser acessadas sem login (e não devolvem dados do sistema)
PUBLICAS = {"/", "/login", "/logout", "/static/<path:filename>"}


class SegurancaTest(unittest.TestCase):

    def test_endpoint_de_debug_foi_removido(self):
        # Ele expunha a DATABASE_URL (com a senha do banco) sem pedir login
        self.assertEqual(app.test_client().get("/api/debug-db").status_code, 404)

    def test_rotas_da_api_exigem_login(self):
        cliente = app.test_client()
        for regra in app.url_map.iter_rules():
            if regra.rule in PUBLICAS:
                continue
            url = regra.rule
            for argumento in regra.arguments:
                url = url.replace(f"<int:{argumento}>", "1").replace(f"<{argumento}>", "1")
            for metodo in regra.methods - {"HEAD", "OPTIONS"}:
                with self.subTest(rota=regra.rule, metodo=metodo):
                    res = cliente.open(url, method=metodo, json={})
                    self.assertIn(res.status_code, (302, 401, 403),
                                  f"{metodo} {regra.rule} respondeu {res.status_code} sem login")


if __name__ == "__main__":
    unittest.main()
