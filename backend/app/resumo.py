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


def bairro_info(it: dict) -> tuple[str, bool]:
    """(bairro, conferir). conferir=True quando o bairro não está escrito no endereço do pedido
    e veio do Google Maps (ou não foi achado): sai com * na frente para a equipe conferir."""
    texto = " ".join(x for x in (it.get("endereco_original"), it.get("endereco")) if x)
    explicito = _bairro_texto(texto)
    if explicito:
        return _bonito(explicito), False
    fmt = _formatado(it)
    b = _bairro_formatado(fmt) or _bairro_nominatim(fmt)
    if not b and it.get("lat") is not None:
        try:
            from . import geo
            b = _bairro_formatado(geo.reverso(it["lat"], it["lng"]) or "")
        except Exception:
            b = None
    if b:
        return _bonito(b), chave(b) not in chave(texto)
    manual = (it.get("bairro") or "").strip()
    if manual and not re.search(r"\d", manual) and len(manual) <= 30 and chave(manual) not in _CIDADES:
        return _bonito(manual), False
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
