"""Ordem de entrega resumida: uma linha por parada, "Bairro 14h às 16h"."""
from __future__ import annotations

import re

from .parsing import CIDADES_RMBH, chave

_CIDADES = {chave(c) for c in CIDADES_RMBH}


def hora_curta(h) -> str | None:
    """'06:00' -> '06h'; '13:30' -> '13h30'."""
    if not h:
        return None
    m = re.match(r"\s*(\d{1,2})\s*[:hH]?\s*(\d{2})?", str(h))
    if not m:
        return str(h)
    hh, mm = int(m.group(1)), m.group(2) or "00"
    return f"{hh:02d}h" + ("" if mm == "00" else mm)


def _bairro_formatado(fmt: str) -> str | None:
    """Endereço do Google: 'R. X, 370 - Heliópolis, Belo Horizonte - MG, 31741-000, Brasil'."""
    if not fmt:
        return None
    primeira = fmt.split(",")
    for i, parte in enumerate(primeira[:3]):
        m = re.search(r"\s[-–]\s*([^-–]+)$", parte.strip())
        if m and i < 2:
            b = m.group(1).strip()
            if chave(b) not in _CIDADES and not re.fullmatch(r"[A-Z]{2}", b):
                return b
    return None


def _bairro_texto(texto: str) -> str | None:
    """Só o que está escrito com clareza: 'bairro: X' / 'bairro X'."""
    if not texto:
        return None
    m = re.search(r"(?i)\bbairro\s*:?\s*([A-Za-zÀ-ú][A-Za-zÀ-ú ]{2,40}?)\s*(?:[,.;/\-–]|$)", texto)
    return m.group(1).strip() if m else None


def _bairro_nominatim(fmt: str) -> str | None:
    """display_name do OSM: '370, Rua X, Heliópolis, Regional Norte, Belo Horizonte, ...'."""
    partes = [p.strip() for p in (fmt or "").split(",")]
    for i, p in enumerate(partes):
        if i >= 2 and (p.lower().startswith("regional") or chave(p) in _CIDADES):
            cand = partes[i - 1]
            if not re.search(r"\d", cand) and not re.match(r"(?i)(rua|avenida|av\.|pra[cç]a|alameda|travessa|rodovia)\b", cand):
                return cand
    return None


def _formatado(it: dict) -> str:
    fmt = it.get("endereco_formatado")
    if not fmt and it.get("endereco"):
        try:
            from . import db
            fmt = (db.geocache_get(chave(it["endereco"])) or {}).get("endereco_formatado")
        except Exception:  # fora do servidor (robô) não há banco
            fmt = None
    return fmt or ""


def _bonito(b: str) -> str:
    b = b.strip(" .")
    if b.isupper() or b.islower():
        b = " ".join(w if len(w) <= 2 and w.islower() else w.capitalize() for w in b.lower().split())
    return b


# bairros de BH que o sistema já reconhece no texto, mesmo sem a palavra "bairro";
# a lista cresce sozinha com os bairros que o Google Maps já devolveu (geocache)
BAIRROS_BH = """Aarão Reis, Aeroporto, Alípio de Melo, Alto Barroca, Alto Caiçaras, Anchieta, Bandeirantes, Barreiro,
Barro Preto, Barroca, Belvedere, Betânia, Bonfim, Braúnas, Buritis, Cachoeirinha, Caiçaras, Caiçara, Calafate,
Carlos Prates, Carmo, Castelo, Céu Azul, Centro, Cidade Jardim, Cidade Nova, Concórdia, Copacabana,
Coração de Jesus, Coração Eucarístico, Cruzeiro, Dom Cabral, Dona Clara, Estoril, Etelvina Carneiro, Fernão Dias,
Floresta, Funcionários, Gameleira, Garças, Grajaú, Gutierrez, Havaí, Heliópolis, Horto, Ipiranga, Itapoã,
Itatiaia, Jaraguá, Jardim América, Jardim Atlântico, Juliana, Lagoinha, Liberdade, Lourdes, Luxemburgo, Manacás,
Mangabeiras, Mantiqueira, Minaslândia, Nova Floresta, Nova Granada, Nova Suíça, Ouro Preto, Padre Eustáquio,
Palmares, Pampulha, Paquetá, Planalto, Prado, Renascença, Sagrada Família, Santa Amélia, Santa Branca,
Santa Efigênia, Santa Helena, Santa Inês, Santa Lúcia, Santa Mônica, Santa Rosa, Santa Tereza, Santo Agostinho,
Santo Antônio, São Bento, São Francisco, São Gabriel, São José, São Lucas, São Luiz, São Pedro, Savassi, Serra,
Silveira, Sion, Tupi, União, Universitário, Venda Nova, Vila Clóris, Vila Paris""".replace("\n", " ")

_STOP = {"ap", "apto", "apartamento", "bloco", "bl", "casa", "loja", "sala", "fundos", "andar", "torre", "portaria",
         "condominio", "edificio", "predio", "proximo", "esquina", "referencia", "cep", "mg", "brasil", "cobertura"}
_conhecidos_cache = {"t": 0.0, "d": {}}


def _conhecidos() -> dict:
    import time
    if time.time() - _conhecidos_cache["t"] < 600 and _conhecidos_cache["d"]:
        return _conhecidos_cache["d"]
    d = {chave(b): b.strip() for b in BAIRROS_BH.split(",") if b.strip()}
    try:
        from . import db
        for r in db.conn().execute("SELECT endereco_formatado FROM geocache WHERE endereco_formatado IS NOT NULL"):
            fmt = r[0] if not isinstance(r, dict) else r.get("endereco_formatado")
            b = _bairro_formatado(fmt or "")
            if b:
                d.setdefault(chave(b), b)
    except Exception:
        pass
    _conhecidos_cache.update(t=time.time(), d=d)
    return d


def _depois_do_numero(texto: str) -> str:
    """Parte do endereço depois do número da casa (onde fica o bairro), para não confundir com o nome da rua."""
    k = chave(texto)
    m = re.search(r"\b\d+\b", k)
    if m:
        return k[m.end():]
    return " ".join(k.split(" ")[1:]) if "," in texto else ""


def _escrito(texto: str) -> str | None:
    """Bairro que está escrito no endereço do pedido (com ou sem a palavra 'bairro')."""
    conhecidos = _conhecidos()
    explicito = _bairro_texto(texto)
    if explicito:
        return conhecidos.get(chave(explicito), explicito)
    cauda = f" {_depois_do_numero(texto)} "
    achados = [(cauda.find(f" {k} "), -len(k), nome) for k, nome in conhecidos.items() if k and f" {k} " in cauda]
    if achados:
        return min(achados)[2]
    return None


def _candidato_texto(texto: str) -> str | None:
    """Bairro escrito sem a palavra 'bairro' e fora da lista: o trecho logo após o número
    ('Rua X 55 São Geraldo Santa Luzia MG' -> 'São Geraldo (Santa Luzia)')."""
    from .parsing import CIDADES_RMBH, RE_CEP, RE_COMPLEMENTO
    m = re.search(r"\d+[.,]?\s*(.*)$", texto or "")
    if not m:
        return None
    cauda = RE_COMPLEMENTO.sub(" ", RE_CEP.sub(" ", m.group(1)))
    cauda = re.split(r"[,;/]|\s[-–]\s", cauda)
    cauda = next((c.strip(" .-–") for c in cauda if re.search(r"[A-Za-zÀ-ú]{3}", c)), "")
    cauda = re.sub(r"(?i)[\s,\-–]*\b(mg|minas gerais|brasil)\.?$", "", cauda).strip(" .-–")
    cidade = None
    for c in sorted(CIDADES_RMBH, key=len, reverse=True):
        mm = re.search(rf"(?i)[\s,\-–]+{re.escape(c)}$", cauda)
        if mm:
            cidade, cauda = c, cauda[:mm.start()].strip(" .-–")
            break
    palavras = chave(cauda).split()
    if not palavras or any(p in _STOP for p in palavras) or chave(cauda) in _CIDADES or len(palavras) > 4:
        return None
    if len(palavras) == 1 and len(palavras[0]) < 5:
        return None
    if re.search(r"\d", cauda):
        return None
    if cidade and chave(cidade) not in ("belo horizonte",):
        return f"{_bonito(cauda)} ({cidade})"
    return cauda


def bairro_info(it: dict) -> tuple[str, bool]:
    """(bairro, conferir). Primeiro reconhece o que está ESCRITO no pedido; só quando não há bairro escrito
    busca no Google Maps, e aí sai com * na frente para a equipe conferir."""
    texto = it.get("endereco_original") or it.get("endereco") or ""
    escrito = _escrito(texto) or _candidato_texto(texto)
    if escrito:
        return _bonito(escrito), False
    manual = (it.get("bairro") or "").strip()
    if manual and not re.search(r"\d", manual) and len(manual) <= 30 and chave(manual) not in _CIDADES:
        return _bonito(manual), False
    fmt = _formatado(it)
    b = _bairro_formatado(fmt) or _bairro_nominatim(fmt)
    if not b and it.get("lat") is not None:
        try:
            from . import geo
            b = _bairro_formatado(geo.reverso(it["lat"], it["lng"]) or "")
        except Exception:
            b = None
    if b:
        return _bonito(b), True
    return "Bairro não encontrado", True


def bairro(it: dict) -> str:
    return bairro_info(it)[0]


def linha(it: dict) -> str:
    ini, fim = hora_curta(it.get("janela_inicio")), hora_curta(it.get("janela_fim"))
    if ini and fim:
        h = f"{ini} às {fim}"
    elif ini:
        h = f"a partir das {ini}"
    elif fim:
        h = f"até {fim}"
    else:
        h = "sem horário"
    b, conferir = bairro_info(it)
    return f"{'*' if conferir else ''}{b} {h}"


def resumo_rota(itens_por_id: dict, paradas: list) -> list[str]:
    return [linha(itens_por_id[p]) for p in paradas if p in itens_por_id]
