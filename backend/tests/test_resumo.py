from app import resumo


def test_linha_bairro_e_horario(monkeypatch):
    from app import db
    monkeypatch.setattr(db, "geocache_get", lambda k: None)
    it = {"endereco_formatado": "R. A, 10 - Caiçara, Belo Horizonte - MG, Brasil",
          "janela_inicio": "06:00", "janela_fim": "09:00"}
    assert resumo.linha(it) == "Caiçara 06h às 09h"
    it = {"endereco_original": "Rua B 5, bairro: castelo.", "janela_inicio": "07:00", "janela_fim": "10:30"}
    assert resumo.linha(it) == "Castelo 07h às 10h30"
    assert resumo.linha({"bairro": "Savassi"}) == "Savassi sem horário"
