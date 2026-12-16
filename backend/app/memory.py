"""Camada de memória do agente.

Cada memória tem:
  - conteudo: frase legível que a IA lê no prompt (e o usuário vê/edita)
  - tipo + dados: forma estruturada que o MOTOR aplica de forma determinística
    (assim a regra vale mesmo sem chamar a IA)

Tipos estruturados aplicados automaticamente pelo motor:
  ignorar_bairro         {"bairro": "Santo Agostinho"}          (escopo pode ser turno:16:30)
  ignorar_retiradas      {"valor": true}
  eixo_bairro            {"bairro": "Buritis", "eixo": "Oeste/Sul"}
  motoristas_padrao      {"n": 2}                                (normalmente com escopo de turno)
  max_minutos_rota       {"min": 210}
  tempo_servico_min      {"min": 7}
  nao_adiantar_aguardar  {"valor": true}  -> itens 'não pode adiantar' aguardam no local
  janela_inicio_rigida   {"valor": false}
  retorno_base           {"valor": false}
  correcao_endereco      {"de": "R Pe Eustaquio 1200", "para": "Rua Padre Eustáquio, 1200 - Carlos Prates"}
  nao_adiantar_endereco  {"trecho": "Rua X, 100"}  -> sempre marcar como não pode adiantar
  nao_adiantar_apos      {"hora": "16:00"}  -> janela que começa nesse horário ou depois: não pode adiantar
  tolerancia_adiantar    {"min": 20, "trecho": "Heliópolis"} -> item "não pode adiantar" pode ser entregue até
                         N min antes do início da janela (sem trecho: vale para todos)
Tipo livre (só contexto para a IA):
  preferencia            {}  ("prefiro que o motorista 1 pegue a Pampulha")
"""
from __future__ import annotations

import json
import time

from . import db
from .parsing import chave

TIPOS_ESTRUTURADOS = {
    "ignorar_bairro", "ignorar_retiradas", "eixo_bairro", "motoristas_padrao", "max_minutos_rota",
    "tempo_servico_min", "nao_adiantar_aguardar", "janela_inicio_rigida", "retorno_base",
    "correcao_endereco", "nao_adiantar_endereco", "nao_adiantar_apos", "tolerancia_adiantar",
}
TIPOS = sorted(TIPOS_ESTRUTURADOS | {"preferencia"})


def _row(r):
    d = dict(r)
    d["dados"] = json.loads(d["dados"] or "{}")
    d["ativo"] = bool(d["ativo"])
    return d


def listar(incluir_inativas=True):
    q = "SELECT * FROM memorias" + ("" if incluir_inativas else " WHERE ativo=1") + " ORDER BY tipo, atualizado_em DESC"
    return [_row(r) for r in db.conn().execute(q).fetchall()]


def obter(mid):
    r = db.conn().execute("SELECT * FROM memorias WHERE id=?", (mid,)).fetchone()
    return _row(r) if r else None


def salvar(tipo: str, conteudo: str, dados: dict | None = None, escopo: str = "global", origem="chat"):
    """Cria ou atualiza (dedupe por tipo+escopo+chave dos dados)."""
    if tipo not in TIPOS:
        tipo = "preferencia"
    dados = dados or {}
    agora = time.time()
    existente = _achar_equivalente(tipo, escopo, dados, conteudo)
    with db.tx() as c:
        if existente:
            c.execute("UPDATE memorias SET conteudo=?, dados=?, ativo=1, origem=?, atualizado_em=? WHERE id=?",
                      (conteudo, json.dumps(dados, ensure_ascii=False), origem, agora, existente["id"]))
            mid = existente["id"]
        else:
            mid = db.new_id()
            c.execute("INSERT INTO memorias(id,tipo,escopo,conteudo,dados,ativo,origem,criado_em,atualizado_em) "
                      "VALUES(?,?,?,?,?,1,?,?,?)",
                      (mid, tipo, escopo or "global", conteudo, json.dumps(dados, ensure_ascii=False), origem,
                       agora, agora))
    return obter(mid)


def _achar_equivalente(tipo, escopo, dados, conteudo):
    for m in listar():
        if m["tipo"] != tipo or m["escopo"] != (escopo or "global"):
            continue
        if tipo in ("ignorar_bairro", "eixo_bairro") and chave(m["dados"].get("bairro", "")) == chave(dados.get("bairro", "")):
            return m
        if tipo in ("ignorar_retiradas", "motoristas_padrao", "max_minutos_rota", "tempo_servico_min",
                    "nao_adiantar_aguardar", "janela_inicio_rigida", "retorno_base"):
            return m
        if tipo == "correcao_endereco" and chave(m["dados"].get("de", "")) == chave(dados.get("de", "")):
            return m
        if tipo in ("nao_adiantar_endereco", "tolerancia_adiantar") and \
                chave(m["dados"].get("trecho", "")) == chave(dados.get("trecho", "")):
            return m
        if tipo == "preferencia" and chave(m["conteudo"]) == chave(conteudo):
            return m
    return None


def atualizar(mid, **campos):
    m = obter(mid)
    if not m:
        return None
    for k in ("conteudo", "tipo", "escopo", "dados", "ativo"):
        if k in campos and campos[k] is not None:
            m[k] = campos[k]
    with db.tx() as c:
        c.execute("UPDATE memorias SET conteudo=?, tipo=?, escopo=?, dados=?, ativo=?, origem='edicao', "
                  "atualizado_em=? WHERE id=?",
                  (m["conteudo"], m["tipo"], m["escopo"], json.dumps(m["dados"], ensure_ascii=False),
                   int(bool(m["ativo"])), time.time(), mid))
    return obter(mid)


def apagar(mid):
    with db.tx() as c:
        c.execute("DELETE FROM memorias WHERE id=?", (mid,))


def marcar_aplicada(ids):
    if not ids:
        return
    with db.tx() as c:
        c.executemany("UPDATE memorias SET vezes_aplicada=vezes_aplicada+1 WHERE id=?", [(i,) for i in ids])


def vigentes(turno: str | None):
    """Memórias ativas que valem para este turno (globais + específicas do turno)."""
    out = []
    for m in listar(incluir_inativas=False):
        esc = m["escopo"] or "global"
        if esc == "global" or (turno and esc == f"turno:{turno}") or not esc.startswith("turno:"):
            out.append(m)
    # específicas do turno têm prioridade sobre globais do mesmo tipo
    out.sort(key=lambda m: 0 if m["escopo"].startswith("turno:") else 1)
    return out


def regras_para_motor(turno: str | None):
    """Converte memórias em parâmetros concretos para o motor. Retorna (regras, ids_usados)."""
    regras = {"ignorar_bairros": [], "eixos": {}, "motoristas": None, "max_minutos_rota": None,
              "tempo_servico_min": None, "ignorar_retiradas": None, "nao_adiantar_aguardar": None,
              "janela_inicio_rigida": None, "retorno_base": None, "correcoes": [], "nao_adiantar_trechos": [],
              "nao_adiantar_apos": None, "tolerancias": []}
    usados = {}
    escalar = {"motoristas_padrao": ("motoristas", "n"), "max_minutos_rota": ("max_minutos_rota", "min"),
               "tempo_servico_min": ("tempo_servico_min", "min"), "ignorar_retiradas": ("ignorar_retiradas", "valor"),
               "nao_adiantar_aguardar": ("nao_adiantar_aguardar", "valor"),
               "janela_inicio_rigida": ("janela_inicio_rigida", "valor"), "retorno_base": ("retorno_base", "valor")}
    for m in vigentes(turno):
        t, d = m["tipo"], m["dados"]
        if t in escalar:
            campo, k = escalar[t]
            if regras[campo] is None and k in d:
                regras[campo] = d[k]
                usados[m["id"]] = m
        elif t == "ignorar_bairro" and d.get("bairro"):
            regras["ignorar_bairros"].append(d["bairro"])
            usados[m["id"]] = m
        elif t == "eixo_bairro" and d.get("bairro") and d.get("eixo"):
            regras["eixos"][chave(d["bairro"])] = d["eixo"]
            usados[m["id"]] = m
        elif t == "correcao_endereco" and d.get("de") and d.get("para"):
            regras["correcoes"].append((chave(d["de"]), d["para"], m["id"]))
        elif t == "nao_adiantar_endereco" and d.get("trecho"):
            regras["nao_adiantar_trechos"].append((chave(d["trecho"]), m["id"]))
        elif t == "tolerancia_adiantar" and d.get("min") is not None:
            try:
                regras["tolerancias"].append((chave(d.get("trecho") or ""), float(d["min"]), m["id"]))
            except (TypeError, ValueError):
                pass
        elif t == "nao_adiantar_apos" and d.get("hora") and regras["nao_adiantar_apos"] is None:
            import re
            mh = re.match(r"\s*(\d{1,2})\s*(?:[:h]\s*(\d{2}))?", str(d["hora"]))
            if mh:
                regras["nao_adiantar_apos"] = (f"{int(mh.group(1)):02d}:{mh.group(2) or '00'}", m["id"])
    return regras, usados


def texto_para_prompt(turno: str | None):
    linhas = []
    for m in vigentes(turno):
        esc = "" if m["escopo"] == "global" else f" [{m['escopo']}]"
        linhas.append(f"- ({m['id']}) {m['tipo']}{esc}: {m['conteudo']}")
    return "\n".join(linhas) or "(nenhuma memória salva ainda)"
