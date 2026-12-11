"""Testa o laço de ferramentas do agente com um cliente Claude simulado (sem rede)."""
import os
import tempfile
from types import SimpleNamespace as NS

os.environ["ROUTING_PROVIDER"] = "haversine"
from app import agent, config, db, geo, memory, planner
from app.parsing import interpretar_texto


class FakeMessages:
    def __init__(self):
        self.chamadas = 0

    def create(self, **kw):
        self.chamadas += 1
        assert kw["model"] == config.CLAUDE_MODEL and kw["tools"]
        if self.chamadas == 1:
            return NS(stop_reason="tool_use", content=[
                NS(type="tool_use", id="t1", name="filtrar", input={"ignorar_bairros": ["Santo Agostinho"]}),
                NS(type="tool_use", id="t2", name="lembrar", input={
                    "tipo": "ignorar_bairro", "conteudo": "Turno 13:30 nunca leva Santo Agostinho",
                    "dados": {"bairro": "Santo Agostinho"}, "escopo": "turno:13:30"}),
                NS(type="tool_use", id="t3", name="roteirizar", input={"motoristas": 0})])
        last = kw["messages"][-1]["content"]
        assert all(r["type"] == "tool_result" for r in last) and len(last) == 3
        return NS(stop_reason="end_turn", content=[NS(type="text", text="Pronto. 📌 Memorizei: ...")])


def test_laco_de_ferramentas(monkeypatch):
    db.reset_for_tests(os.path.join(tempfile.mkdtemp(), "t.db"))
    from scripts.seed_demo import main
    main()
    monkeypatch.setattr(geo, "_geo_nominatim", lambda e: None)
    monkeypatch.setattr(config, "ANTHROPIC_API_KEY", "x")
    monkeypatch.setattr(config, "ROUTING_PROVIDER", "haversine")
    fake = NS(beta=NS(messages=FakeMessages()))
    monkeypatch.setattr(agent, "_cliente", lambda: fake)
    texto = open(os.path.join(os.path.dirname(__file__), "..", "exemplos", "romaneio_exemplo.txt")).read()
    p = planner.novo_plano("13:30", interpretar_texto(texto))
    r = agent.conversar(p, "tira o Santo Agostinho, e no turno da tarde nunca mais")
    assert "Memorizei" in r["resposta"]
    assert r["plano"]["benchmark"] and not next(i for i in r["plano"]["itens"] if i["id"] == "5")["ativo"]
    assert any(m["tipo"] == "ignorar_bairro" for m in memory.listar())
    # próximo plano do mesmo turno já vem sem Santo Agostinho
    p2 = planner.novo_plano("13:30", interpretar_texto(texto))
    assert not next(i for i in p2["itens"] if i["id"] == "5")["ativo"]
