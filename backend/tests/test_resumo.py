from app import resumo


def test_linha_bairro_e_horario(monkeypatch):
    from app import db
    monkeypatch.setattr(db, "geocache_get", lambda k: None)
    fmt = "R. A, 10 - Caiçara, Belo Horizonte - MG, Brasil"
    # bairro escrito no pedido: sem asterisco
    assert resumo.linha({"endereco_original": "Rua A 10 caiçara", "endereco_formatado": fmt,
                         "janela_inicio": "06:00", "janela_fim": "09:00"}) == "Caiçara 06h às 09h"
    # bairro só no Google Maps: asterisco para conferir
    assert resumo.linha({"endereco_original": "Rua A 10", "endereco_formatado": fmt,
                         "janela_inicio": "06:00", "janela_fim": "09:00"}) == "*Caiçara 06h às 09h"
    it = {"endereco_original": "Rua B 5, bairro: castelo.", "janela_inicio": "07:00", "janela_fim": "10:30"}
    assert resumo.linha(it) == "Castelo 07h às 10h30"
