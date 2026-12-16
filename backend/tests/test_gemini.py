"""Provedor Gemini com a API simulada (sem rede)."""
import os
import tempfile

os.environ["ROUTING_PROVIDER"] = "haversine"
from fastapi.testclient import TestClient

from app import config, db, gemini, geo, memory
from app.main import app

EXEMPLO = open(os.path.join(os.path.dirname(__file__), "..", "exemplos", "romaneio_exemplo.txt")).read()


class Resp:
    def __init__(self, data, status=200):
        self._d, self.status_code, self.text = data, status, str(data)

    def json(self):
        return self._d


def _setup(monkeypatch):
    db.reset_for_tests(os.path.join(tempfile.mkdtemp(), "t.db"))
    from scripts.seed_demo import main
    main()
    monkeypatch.setattr(geo, "_geo_nominatim", lambda e: None)
    monkeypatch.setattr(config, "ROUTING_PROVIDER", "haversine")
    monkeypatch.setattr(config, "ANTHROPIC_API_KEY", "")
    monkeypatch.setattr(config, "GEMINI_API_KEY", "g-key")
    monkeypatch.setattr(config, "IA_PROVEDOR", "auto")


def test_um_clique_foto_gemini_gera_rotas(monkeypatch):
    _setup(monkeypatch)
    enviados = {}

    def post(url, json=None, headers=None, timeout=None):
        enviados["corpo"] = json
        itens = [{"numero": 1, "endereco": "Rua Pernambuco 1000 - Savassi", "bairro": "Savassi",
                  "cidade": "Belo Horizonte", "nao_adiantar": False, "retirada": False},
                 {"numero": 2, "endereco": "Av. Cristiano Machado 4000 - Cidade Nova", "bairro": "Cidade Nova",
                  "cidade": "Belo Horizonte", "janela_inicio": "16:00", "janela_fim": "18:00",
                  "nao_adiantar": True, "retirada": False}]
        import json as js
        return Resp({"candidates": [{"content": {"role": "model", "parts": [{"text": js.dumps({"itens": itens})}]}}]})
    monkeypatch.setattr(gemini.httpx, "post", post)
    c = TestClient(app)
    assert c.get("/api/config").json()["ia_provedor"] == "gemini"
    r = c.post("/api/planos/importar", data={"turno": "13:30", "roteirizar": "true"},
               files=[("arquivos", ("romaneio.jpg", b"\xff\xd8\xff fake", "image/jpeg"))])
    assert r.status_code == 200, r.text
    p = r.json()
    assert p["metodo_leitura"] == "ia" and p["rotas"] and p["benchmark"]
    assert all(l["url"].startswith("https://www.google.com/maps/dir/") for rt in p["rotas"] for l in rt["links"])
    partes = enviados["corpo"]["contents"][0]["parts"]
    assert partes[0]["inline_data"]["mime_type"] == "image/jpeg"


def test_chat_gemini_ferramentas_e_memoria(monkeypatch):
    _setup(monkeypatch)
    c = TestClient(app)
    p = c.post("/api/planos/importar", data={"turno": "13:30", "texto": EXEMPLO}).json()
    chamadas = []

    def post(url, json=None, headers=None, timeout=None):
        chamadas.append(json)
        if len(chamadas) == 1:
            assert json["tools"][0]["functionDeclarations"]
            return Resp({"candidates": [{"content": {"role": "model", "parts": [
                {"functionCall": {"name": "filtrar", "args": {"ignorar_bairros": ["Santo Agostinho"]}},
                 "thoughtSignature": "abc"},
                {"functionCall": {"name": "lembrar", "args": {
                    "tipo": "ignorar_bairro", "conteudo": "Tarde nunca leva Santo Agostinho",
                    "dados": "{\"bairro\": \"Santo Agostinho\"}", "escopo": "turno:13:30"}}},
                {"functionCall": {"name": "roteirizar", "args": {"motoristas": 2}}}]}}]})
        # assinatura de raciocínio devolvida intacta
        assert json["contents"][-2]["parts"][0]["thoughtSignature"] == "abc"
        assert len(json["contents"][-1]["parts"]) == 3
        return Resp({"candidates": [{"content": {"role": "model", "parts": [{"text": "Pronto. 📌 Memorizei."}]}}]})
    monkeypatch.setattr(gemini.httpx, "post", post)
    r = c.post(f"/api/planos/{p['id']}/chat", json={"mensagem": "tira o santo agostinho, na tarde sempre"}).json()
    assert "Memorizei" in r["resposta"] and len(r["plano"]["rotas"]) == 2
    m = [x for x in memory.listar() if x["tipo"] == "ignorar_bairro"]
    assert m and m[0]["dados"]["bairro"] == "Santo Agostinho"


def test_esquema_gemini_sem_objeto_vazio():
    from app.agent import TOOLS
    decl = gemini.ferramentas(TOOLS)[0]["functionDeclarations"]
    lembrar = next(d for d in decl if d["name"] == "lembrar")
    assert lembrar["parameters"]["properties"]["dados"]["type"] == "string"
    assert next(d for d in decl if d["name"] == "ver_plano").get("parameters") is None


def test_sobrecarga_passa_para_modelo_reserva(monkeypatch):
    _setup(monkeypatch)
    monkeypatch.setattr(gemini.time, "sleep", lambda s: None)
    monkeypatch.setattr(config, "GEMINI_MODEL", "principal")
    monkeypatch.setattr(config, "GEMINI_MODEL_RESERVA", "inexistente,reserva")
    chamados = []

    def post(url, json=None, headers=None, timeout=None):
        modelo = url.split("/models/")[1].split(":")[0]
        chamados.append(modelo)
        if modelo == "principal":
            return Resp({"error": "overloaded"}, 503)
        if modelo == "inexistente":
            return Resp({"error": "not found"}, 404)
        return Resp({"candidates": [{"content": {"role": "model", "parts": [{"text": "ok"}]}}]})
    monkeypatch.setattr(gemini.httpx, "post", post)
    assert gemini.conversar("sys", [], [], "oi", lambda n, a: "") == "ok"
    assert chamados.count("principal") == 4 and chamados[-1] == "reserva"


def test_tolerancia_adiantar_por_trecho(monkeypatch):
    _setup(monkeypatch)
    from app import planner
    memory.salvar("tolerancia_adiantar", "Heliópolis: a partir das 16h, pode entregar 15h40", {"min": 20, "trecho": "Heliópolis"})
    plano = {"turno": "13:30", "filtros": {"ignorar_bairros": [], "ignorar_retiradas": False},
             "itens": [{"endereco": "Rua A, 1 - Heliópolis", "bairro": "Heliópolis", "janela_inicio": "16:00",
                        "nao_adiantar": True},
                       {"endereco": "Rua B, 2 - Centro", "bairro": "Centro", "janela_inicio": "16:00",
                        "nao_adiantar": True}]}
    monkeypatch.setattr(planner, "aplicar_filtros", lambda itens, **f: None)
    planner.aplicar_memorias(plano)
    assert planner._inicio_efetivo(plano["itens"][0]) == 15 * 60 + 40
    assert planner._inicio_efetivo(plano["itens"][1]) == 16 * 60
