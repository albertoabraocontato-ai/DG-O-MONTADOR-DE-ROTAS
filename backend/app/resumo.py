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
    if not texto:
        return None
    m = re.search(r"(?i)\bbairro\s*:?\s*([A-Za-zÀ-ú][A-Za-zÀ-ú ]{2,40}?)\s*(?:[,.;/\-–]|$)", texto)
    if m:
        return m.group(1).strip()
    # segmento logo antes da cidade: "..., Heliopolis, Belo Horizonte - MG"
    partes = [p.strip(" .") for p in re.split(r",", texto)]
    for i, p in enumerate(partes):
        if chave(p.split(" - ")[0]) in _CIDADES and i > 0:
            cand = partes[i - 1]
            if cand and not re.search(r"\d", cand) and len(cand) <= 40:
                return cand
    return None


def bairro(it: dict) -> str:
    fmt = it.get("endereco_formatado")
    if not fmt and it.get("endereco"):
        try:
            from . import db
            c = db.geocache_get(chave(it["endereco"]))
        except Exception:  # fora do servidor (robô) não há banco
            c = None
        fmt = (c or {}).get("endereco_formatado")
    b = _bairro_formatado(fmt or "")
    if not b:
        manual = (it.get("bairro") or "").strip()
        if manual and not re.search(r"\d", manual) and len(manual) <= 30:
            b = manual
    if not b:
        b = _bairro_texto(it.get("endereco_original") or "") or _bairro_texto(it.get("endereco") or "")
    b = (b or "Sem bairro").strip()
    if b.isupper() or b.islower():
        b = " ".join(w if len(w) <= 2 and w.islower() else w.capitalize() for w in b.lower().split())
    cidade = (it.get("cidade") or "").strip()
    if cidade and chave(cidade) not in ("belo horizonte", "bh", "") and chave(cidade) != chave(b):
        b = f"{b} ({cidade})"
    return b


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
    return f"{bairro(it)} {h}"


def resumo_rota(itens_por_id: dict, paradas: list) -> list[str]:
    return [linha(itens_por_id[p]) for p in paradas if p in itens_por_id]
