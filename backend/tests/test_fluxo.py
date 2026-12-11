import os
import tempfile
from pathlib import Path

os.environ["ROUTING_PROVIDER"] = "haversine"
os.environ["ANTHROPIC_API_KEY"] = ""
os.environ["GEOCODER"] = "nominatim"

import pytest
from fastapi.testclient import TestClient

from app import config, db, geo, memory
from app.main import app

config.ROUTING_PROVIDER = "haversine"
config.ANTHROPIC_API_KEY = ""
EXEMPLO = (Path(__file__).resolve().parent.parent / "exemplos" / "romaneio_exemplo.txt").read_text()


@pytest.fixture()
def cli(monkeypatch):
    d = tempfile.mkdtemp()
    db.reset_for_tests(os.path.join(d, "t.db"))
    from scripts.seed_demo import main as seed
    seed()
    monkeypatch.setattr(geo, "_geo_nominatim", lambda e: None)  # sem rede nos testes
    return TestClient(app)


def importar(cli, turno="13:30"):
    r = cli.post("/api/planos/importar", data={"turno": turno, "texto": EXEMPLO, "usar_ia": "false"})
    assert r.status_code == 200, r.text
    return r.json()


def test_importa_separa_linha_agrupada_e_ignora_retirada(cli):
    p = importar(cli)
    ids = [i["id"] for i in p["itens"]]
    assert "3a" in ids and "3b" in ids
    item4 = next(i for i in p["itens"] if i["id"] == "4")
    assert item4["retirada"] and not item4["ativo"]
    item2 = next(i for i in p["itens"] if i["id"] == "2")
    assert item2["nao_adiantar"] and item2["janela_inicio"] == "16:00"
    item1 = next(i for i in p["itens"] if i["id"] == "1")
    assert item1["endereco"].startswith("Rua Santa Rita Durão, 321") and "apto 402" in item1["complemento"]


def test_benchmark_links_e_edicao(cli):
    p = importar(cli)
    p = cli.post(f"/api/planos/{p['id']}/roteirizar", json={}).json()
    b = p["benchmark"]
    assert {c["k"] for c in b["comparativo"]} == {1, 2, 3}
    assert b["combinacoes_testadas"] >= 3 and b["explicacao"]
    for r in p["rotas"]:
        assert r["metricas"]["km"] > 0 and r["links"]
        assert all("google.com/maps/dir/?api=1" in l["url"] for l in r["links"])
    # 22 paradas ativas (22 itens + 3b separado - retirada 4)
    assert sum(len(r["paradas"]) for r in p["rotas"]) == 22
    # forçar 2 motoristas e mover uma parada
    p = cli.post(f"/api/planos/{p['id']}/roteirizar", json={"motoristas": 2}).json()
    assert len(p["rotas"]) == 2
    item = p["rotas"][0]["paradas"][0]
    km_antes = p["rotas"][1]["metricas"]["km"]
    p = cli.post(f"/api/planos/{p['id']}/mover", json={"item": item, "para_motorista": 2, "posicao": 1}).json()
    assert p["rotas"][1]["paradas"][0] == item
    assert p["rotas"][1]["metricas"]["km"] != km_antes
    # reordenar
    ordem = list(reversed(p["rotas"][1]["paradas"]))
    p = cli.post(f"/api/planos/{p['id']}/reordenar", json={"motorista": 2, "ordem": ordem}).json()
    assert p["rotas"][1]["paradas"] == ordem


def test_espera_nao_adiantar(cli):
    p = importar(cli)
    p = cli.post(f"/api/planos/{p['id']}/filtros", json={"ate_item": 3}).json()
    p = cli.post(f"/api/planos/{p['id']}/roteirizar", json={"motoristas": 1}).json()
    r = p["rotas"][0]
    eta2 = r["etas"]["2"]
    assert eta2["inicio_atendimento"] >= "16:00"  # aguardou a janela


def test_filtros_e_chat_offline(cli):
    p = importar(cli)
    pid = p["id"]
    r = cli.post(f"/api/planos/{pid}/chat", json={"mensagem": "faz só até a 13 e divide por 2"}).json()
    p = r["plano"]
    assert all(not i["ativo"] for i in p["itens"] if (i["numero"] or 0) > 13)
    assert len(p["rotas"]) == 2
    r = cli.post(f"/api/planos/{pid}/chat", json={"mensagem": "tira o Santo Agostinho"}).json()
    assert not next(i for i in r["plano"]["itens"] if i["id"] == "5")["ativo"]


def test_memoria_aplicada_no_proximo_plano(cli):
    memory.salvar("ignorar_bairro", "No turno 13:30 nunca levar Santo Agostinho", {"bairro": "Santo Agostinho"},
                  "turno:13:30")
    memory.salvar("motoristas_padrao", "Tarde sai com 2 motoristas", {"n": 2}, "turno:13:30")
    memory.salvar("eixo_bairro", "Buritis e Diamante no mesmo eixo", {"bairro": "Buritis", "eixo": "Oeste/Sul"})
    memory.salvar("eixo_bairro", "Diamante eixo Oeste/Sul", {"bairro": "Diamante", "eixo": "Oeste/Sul"})
    p = importar(cli, "13:30")
    assert not next(i for i in p["itens"] if i["id"] == "5")["ativo"]
    assert len(p["memorias_aplicadas"]) == 4
    p = cli.post(f"/api/planos/{p['id']}/roteirizar", json={}).json()
    assert len(p["rotas"]) == 2
    dono = {x: r["motorista"] for r in p["rotas"] for x in r["paradas"]}
    assert dono["7"] == dono["21"]  # mesmo eixo, mesmo motorista
    # outro turno não é afetado pela regra de turno
    p2 = importar(cli, "06:00")
    assert next(i for i in p2["itens"] if i["id"] == "5")["ativo"]


def test_link_quebrado_em_partes():
    o = {"lat": -19.83, "lng": -43.96}
    paradas = [{"lat": -19.9 + i * 0.001, "lng": -43.9} for i in range(23)]
    links = geo.links_google_maps(o, paradas)
    assert len(links) == 3 and links[0]["ate"] == 10 and links[-1]["ate"] == 23


def test_acesso_por_link(cli, monkeypatch):
    monkeypatch.setattr(config, "ACESSO_CHAVE", "segredo123")
    c = TestClient(app)
    assert c.get("/api/config").status_code == 401
    assert c.get("/").status_code == 401
    assert c.get("/saude").status_code == 200
    r = c.get("/?chave=errada", follow_redirects=False)
    assert r.status_code == 401
    r = c.get("/?chave=segredo123", follow_redirects=False)
    assert r.status_code in (302, 307) and "dg_acesso" in r.headers["set-cookie"]
    c.cookies.set("dg_acesso", "segredo123")
    assert c.get("/api/config").status_code == 200


def test_importa_foto_com_ia(cli, monkeypatch):
    from app import agent
    capturado = {}

    def falso(texto=None, arquivos=None):
        capturado["tipos"] = [t for _, t in arquivos]
        return [{"id": "1", "numero": 1, "endereco_original": "Rua Pernambuco 1000 - Savassi", "bairro": "Savassi",
                 "cidade": "Belo Horizonte", "janela_inicio": None, "janela_fim": None, "nao_adiantar": False,
                 "retirada": False, "produtos": "", "observacoes": ""}]
    monkeypatch.setattr(agent, "extrair_itens_com_ia", falso)
    monkeypatch.setattr(config, "ANTHROPIC_API_KEY", "x")
    files = [("arquivos", ("pag1.jpg", b"\xff\xd8\xff fake", "image/jpeg")),
             ("arquivos", ("pag2.png", b"\x89PNG fake", "image/png"))]
    r = cli.post("/api/planos/importar", data={"turno": "06:00"}, files=files)
    assert r.status_code == 200, r.text
    assert capturado["tipos"] == ["image/jpeg", "image/png"] and r.json()["metodo_leitura"] == "ia"
    monkeypatch.setattr(config, "ANTHROPIC_API_KEY", "")
    r = cli.post("/api/planos/importar", data={"turno": "06:00"}, files=files)
    assert r.status_code == 400 and "chave" in r.json()["detail"]


def test_matriz_google_routes(monkeypatch):
    class R:
        def raise_for_status(self): pass
        def json(self):
            return [{"originIndex": 0, "destinationIndex": 1, "distanceMeters": 5000, "duration": "600s",
                     "condition": "ROUTE_EXISTS"},
                    {"originIndex": 1, "destinationIndex": 0, "distanceMeters": 5200, "duration": "660s",
                     "condition": "ROUTE_EXISTS"}]
    monkeypatch.setattr(geo.httpx, "post", lambda *a, **k: R())
    d, t = geo._matriz_google([(-19.8, -43.9), (-19.9, -43.95)])
    assert d[0][1] == 5000 and t[1][0] == 660
