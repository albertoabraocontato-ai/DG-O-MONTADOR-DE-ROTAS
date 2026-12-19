"""Orquestra um plano de turno: itens -> memórias -> geocodificação -> benchmark -> rotas -> links.

Também concentra as operações de edição manual (todas recalculam km, tempo e links na hora).
"""
from __future__ import annotations

import datetime as dt

from . import config, db, geo, memory, optimizer, resumo
from .parsing import aplicar_filtros, chave, preparar_item

CORES = optimizer.CORES


# ------------------------------------------------------------------ criação

def novo_plano(turno: str, itens: list[dict], data: str | None = None, origem: dict | None = None):
    if turno not in config.TURNOS:
        raise ValueError(f"Turno inválido: {turno}. Use 06:00, 13:30 ou 16:30.")
    plano = {
        "id": db.new_id(),
        "data": data or dt.date.today().isoformat(),
        "turno": turno,
        "turno_nome": config.TURNOS[turno],
        "origem": origem or origem_padrao(),
        "itens": [preparar_item(dict(i)) for i in itens],
        "filtros": {"ate_item": None, "ignorar": None, "ignorar_bairros": [], "ignorar_retiradas": True,
                    "remover_ids": []},
        "rotas": [],
        "benchmark": None,
        "memorias_aplicadas": [],
        "avisos": [],
        "parametros": {},
    }
    aplicar_memorias(plano)
    db.salvar_plano(plano)
    return plano


def origem_padrao():
    return {"endereco": config.ORIGEM_ENDERECO, "lat": config.ORIGEM_LAT, "lng": config.ORIGEM_LNG, "padrao": True}


def definir_origem(plano, endereco: str | None = None, lat=None, lng=None):
    if not endereco and lat is None:
        plano["origem"] = origem_padrao()
    else:
        if lat is None:
            g = geo.geocodificar(endereco)
            if not g:
                raise ValueError(f"Não encontrei o endereço de origem: {endereco}")
            lat, lng = g["lat"], g["lng"]
        plano["origem"] = {"endereco": endereco or f"{lat},{lng}", "lat": lat, "lng": lng, "padrao": False}
    return plano


# ------------------------------------------------------------------ memórias

def aplicar_memorias(plano):
    regras, usados = memory.regras_para_motor(plano["turno"])
    f = plano["filtros"]
    if regras["ignorar_retiradas"] is not None:
        f["ignorar_retiradas"] = bool(regras["ignorar_retiradas"])
    for b in regras["ignorar_bairros"]:
        if chave(b) not in {chave(x) for x in f["ignorar_bairros"]}:
            f["ignorar_bairros"].append(b)
    for it in plano["itens"]:
        k = chave(it.get("endereco_original", "") + " " + it.get("endereco", ""))
        for de, para, mid in regras["correcoes"]:
            if de and de in k:
                it["endereco_original"] = para
                it.pop("endereco", None)
                preparar_item(it)
                it.pop("lat", None)
                usados[mid] = {"id": mid}
        if regras.get("nao_adiantar_apos") and it.get("janela_inicio") and \
                str(it["janela_inicio"]).zfill(5) >= regras["nao_adiantar_apos"][0]:
            it["nao_adiantar"] = True
            usados[regras["nao_adiantar_apos"][1]] = {"id": regras["nao_adiantar_apos"][1]}
        for trecho, mid in regras["nao_adiantar_trechos"]:
            if trecho and trecho in k:
                it["nao_adiantar"] = True
                usados[mid] = {"id": mid}
        it.pop("tolerancia_adiantar_min", None)
        kb = k + " " + chave(it.get("bairro", ""))
        # a mais específica (com trecho) vence a geral
        for trecho, minutos, mid in sorted(regras.get("tolerancias", []), key=lambda x: 0 if x[0] else 1):
            if not trecho or trecho in kb:
                it["tolerancia_adiantar_min"] = minutos
                usados[mid] = {"id": mid}
                break
        eixo = regras["eixos"].get(chave(it.get("bairro", "")))
        if eixo:
            it["eixo"] = eixo
    plano["parametros"] = {
        "motoristas": regras["motoristas"],
        "max_minutos_rota": regras["max_minutos_rota"] or config.MAX_MINUTOS_ROTA,
        "tempo_servico_min": regras["tempo_servico_min"] or config.TEMPO_SERVICO_MIN,
        "nao_adiantar_aguardar": True if regras["nao_adiantar_aguardar"] is None else bool(regras["nao_adiantar_aguardar"]),
        "janela_inicio_rigida": bool(regras["janela_inicio_rigida"]),
        "retorno_base": bool(regras["retorno_base"]),
    }
    aplicar_filtros(plano["itens"], **f)
    todas = {m["id"]: m for m in memory.listar()}
    plano["memorias_aplicadas"] = [{"id": i, "conteudo": todas[i]["conteudo"]} for i in usados if i in todas]
    memory.marcar_aplicada(list(usados))
    return plano


def atualizar_filtros(plano, **novos):
    """Reativa tudo e reaplica os filtros (permite desfazer)."""
    f = plano["filtros"]
    for k, v in novos.items():
        if v is None:
            continue
        if k in ("ignorar_bairros", "remover_ids"):
            f[k] = list(dict.fromkeys((f.get(k) or []) + list(v)))
        else:
            f[k] = v
    for it in plano["itens"]:
        if it.get("motivo_exclusao") != "excluído pelo usuário (fixo)":
            it["ativo"] = True
            it["motivo_exclusao"] = None
    resumo = aplicar_filtros(plano["itens"], **f)
    _remover_inativos_das_rotas(plano)
    return resumo


def reativar(plano, ids=None, bairros=None):
    f = plano["filtros"]
    ids = {str(i) for i in (ids or [])}
    bks = {chave(b) for b in (bairros or [])}
    f["remover_ids"] = [x for x in f["remover_ids"] if str(x) not in ids]
    f["ignorar_bairros"] = [b for b in f["ignorar_bairros"] if chave(b) not in bks]
    for it in plano["itens"]:
        if str(it["id"]) in ids or chave(it.get("bairro", "")) in bks:
            it["ativo"] = True
            it["motivo_exclusao"] = None
    return atualizar_filtros(plano)


# ------------------------------------------------------------------ geocodificação

def geocodificar_itens(plano):
    falhas = []
    for it in plano["itens"]:
        if not it.get("ativo", True) or it.get("lat") is not None:
            continue
        g = geo.geocodificar(it["endereco"])
        if not g and it.get("cep"):
            g = geo.geocodificar(f"{it['cep']}, {it.get('cidade') or 'Belo Horizonte'} - MG")
            if g:
                g = dict(g, precisao="cep")
        if not g and it.get("bairro"):
            g = geo.geocodificar(f"{it['bairro']}, {it.get('cidade') or 'Belo Horizonte'} - MG")
            if g:
                g = dict(g, precisao="bairro")
        if g:
            it["lat"], it["lng"] = g["lat"], g["lng"]
            it["geo_fonte"], it["geo_precisao"] = g["fonte"], g.get("precisao")
            it["endereco_formatado"] = g.get("endereco_formatado")
        else:
            falhas.append(it["id"])
    plano["avisos"] = [a for a in plano["avisos"] if not a.startswith("Sem coordenadas")]
    if falhas:
        plano["avisos"].append(f"Sem coordenadas para os itens {', '.join(map(str, falhas))}: corrija o endereço "
                               f"ou marque o ponto no mapa.")
    return falhas


def corrigir_coordenada(plano, item_id, lat, lng):
    it = _item(plano, item_id)
    it["lat"], it["lng"], it["geo_fonte"], it["geo_precisao"] = lat, lng, "manual", "exato"
    geo.corrigir_coordenada(it["endereco"], lat, lng)
    return recalcular(plano)


# ------------------------------------------------------------------ problema

def _ativos_geocodificados(plano):
    return [it for it in plano["itens"] if it.get("ativo", True) and it.get("lat") is not None]


def _inicio_efetivo(it):
    """Início da janela para o motor: com tolerância memorizada, o motorista só espera até N min antes."""
    ji = optimizer.hhmm_para_min(it.get("janela_inicio"))
    tol = it.get("tolerancia_adiantar_min")
    if ji is not None and tol:
        ji -= float(tol)
    return ji


def _problema(plano, itens):
    o = plano["origem"]
    pontos = [(o["lat"], o["lng"])] + [(it["lat"], it["lng"]) for it in itens]
    dist, dur, fonte = geo.matriz(pontos)
    par = plano["parametros"] or {}
    serv = par.get("tempo_servico_min", config.TEMPO_SERVICO_MIN)
    p = optimizer.Problema(
        pontos=pontos, dist=dist, dur=dur,
        janela_ini=[None] + [_inicio_efetivo(it) for it in itens],
        janela_fim=[None] + [optimizer.hhmm_para_min(it.get("janela_fim")) for it in itens],
        nao_adiantar=[False] + [bool(it.get("nao_adiantar")) and par.get("nao_adiantar_aguardar", True)
                                for it in itens],
        servico=[0] + [float(it.get("tempo_servico_min") or serv) for it in itens],
        saida_min=optimizer.hhmm_para_min(plano.get("saida_personalizada") or plano["turno"]),
        retorno_base=par.get("retorno_base", False),
        janela_inicio_rigida=par.get("janela_inicio_rigida", False),
        grupo=[None] + [it.get("eixo") for it in itens],
    )
    plano["fonte_matriz"] = fonte
    return p


# ------------------------------------------------------------------ roteirizar (benchmark)

def roteirizar(plano, motoristas: int | None = None):
    geocodificar_itens(plano)
    itens = _ativos_geocodificados(plano)
    if not itens:
        plano["rotas"], plano["benchmark"] = [], None
        return plano
    p = _problema(plano, itens)
    k_forcado = motoristas or plano["parametros"].get("motoristas")
    b = optimizer.benchmark(p, max_minutos_rota=plano["parametros"].get("max_minutos_rota", config.MAX_MINUTOS_ROTA),
                            k_forcado=k_forcado)
    ids = [None] + [it["id"] for it in itens]
    opcoes = []
    for o in b["opcoes"]:
        opcoes.append({"id": o["id"], "k": o["k"], "metodo_divisao": o["metodo_divisao"], "resumo": o["resumo"],
                       "rotas": [[ids[j] for j in r] for r in o["rotas"]], "recomendada": o.get("recomendada", False),
                       "ordens_testadas": o.get("ordens_testadas")})
    plano["benchmark"] = {"comparativo": b["comparativo"], "explicacao": b["explicacao"],
                          "combinacoes_testadas": b["combinacoes_testadas"], "opcoes": opcoes,
                          "escolhida": b["recomendada"], "fonte_matriz": plano.get("fonte_matriz")}
    rec = next(o for o in opcoes if o["id"] == b["recomendada"])
    plano["rotas"] = [{"motorista": i + 1, "paradas": r} for i, r in enumerate(rec["rotas"])]
    return recalcular(plano)


def escolher_opcao(plano, opcao_id: str):
    op = next((o for o in (plano.get("benchmark") or {}).get("opcoes", []) if o["id"] == opcao_id), None)
    if not op:
        raise ValueError("Opção não encontrada")
    plano["benchmark"]["escolhida"] = opcao_id
    plano["rotas"] = [{"motorista": i + 1, "paradas": list(r)} for i, r in enumerate(op["rotas"])]
    return recalcular(plano)


def reotimizar_ordem(plano, motorista: int | None = None):
    """Mantém a divisão atual e reotimiza só a ordem (de um motorista ou de todos)."""
    itens = _ativos_geocodificados(plano)
    p = _problema(plano, itens)
    idx = {it["id"]: i + 1 for i, it in enumerate(itens)}
    for r in plano["rotas"]:
        if motorista and r["motorista"] != motorista:
            continue
        nos = [idx[x] for x in r["paradas"] if x in idx]
        melhor = optimizer.otimizar_ordem(p, nos)
        r["paradas"] = [itens[j - 1]["id"] for j in melhor]
    return recalcular(plano)


# ------------------------------------------------------------------ recálculo (edição manual)

def _item(plano, item_id):
    for it in plano["itens"]:
        if str(it["id"]) == str(item_id) or str(it.get("numero")) == str(item_id):
            return it
    raise ValueError(f"Item {item_id} não encontrado")


def _remover_inativos_das_rotas(plano):
    ativos = {it["id"] for it in plano["itens"] if it.get("ativo", True)}
    for r in plano["rotas"]:
        r["paradas"] = [x for x in r["paradas"] if x in ativos]


def recalcular(plano):
    """Recalcula km, tempo, horários e links do Google Maps mantendo a ordem atual."""
    _remover_inativos_das_rotas(plano)
    plano["rotas"] = [r for r in plano["rotas"] if r["paradas"]] or plano["rotas"][:1]
    itens = _ativos_geocodificados(plano)
    por_id = {it["id"]: it for it in plano["itens"]}
    if not itens:
        db.salvar_plano(plano)
        return plano
    p = _problema(plano, itens)
    idx = {it["id"]: i + 1 for i, it in enumerate(itens)}
    o = plano["origem"]
    for i, r in enumerate(plano["rotas"]):
        r["motorista"] = i + 1
        r["cor"] = CORES[i % len(CORES)]
        r["paradas"] = [x for x in r["paradas"] if x in idx]
        av = optimizer.avaliar(p, [idx[x] for x in r["paradas"]], detalhar=True)
        r["metricas"] = {
            "paradas": len(r["paradas"]), "km": round(av["km"], 1), "direcao_min": round(av["direcao_min"]),
            "espera_min": round(av["espera_min"]), "servico_min": round(av["servico_min"]),
            "total_min": round(av["total_min"]), "saida": optimizer.min_para_hhmm(p.saida_min),
            "termino": optimizer.min_para_hhmm(av["termino_min"]), "atrasados": av["atrasados"],
            "atraso_min": round(av["atraso_min"]),
        }
        r["etas"] = {x: e for x, e in zip(r["paradas"], av["etas"])}
        paradas = [por_id[x] for x in r["paradas"]]
        r["links"] = geo.links_google_maps(o, paradas, o if p.retorno_base else None)
        r["resumo"] = resumo.resumo_rota(por_id, r["paradas"])  # "Bairro 14h às 16h", uma por parada
    # itens ativos e geocodificados que não estão em nenhuma rota
    em_rota = {x for r in plano["rotas"] for x in r["paradas"]}
    plano["pendentes"] = [it["id"] for it in itens if it["id"] not in em_rota]
    tot = [r["metricas"] for r in plano["rotas"]]
    plano["totais"] = {"motoristas": len(tot), "km": round(sum(m["km"] for m in tot), 1),
                       "maior_rota_min": max((m["total_min"] for m in tot), default=0),
                       "termino_ultimo": max((m["termino"] for m in tot), default=None),
                       "atrasados": sum(m["atrasados"] for m in tot)}
    db.salvar_plano(plano)
    return plano


def mover_parada(plano, item_id, para_motorista: int, posicao: int | None = None):
    it = _item(plano, item_id)
    for r in plano["rotas"]:
        if it["id"] in r["paradas"]:
            r["paradas"].remove(it["id"])
    while len(plano["rotas"]) < para_motorista:
        plano["rotas"].append({"motorista": len(plano["rotas"]) + 1, "paradas": []})
    dest = plano["rotas"][para_motorista - 1]["paradas"]
    if posicao is None:
        dest.insert(_melhor_posicao(plano, para_motorista, it["id"]), it["id"])
    else:
        dest.insert(max(0, min(len(dest), posicao - 1)), it["id"])
    return recalcular(plano)


def _melhor_posicao(plano, motorista, item_id):
    itens = _ativos_geocodificados(plano)
    idx = {it["id"]: i + 1 for i, it in enumerate(itens)}
    if item_id not in idx:
        return len(plano["rotas"][motorista - 1]["paradas"])
    p = _problema(plano, itens)
    base = [idx[x] for x in plano["rotas"][motorista - 1]["paradas"] if x in idx]
    melhor = min(range(len(base) + 1), key=lambda k: optimizer.custo(p, base[:k] + [idx[item_id]] + base[k:]))
    return melhor


def reordenar(plano, motorista: int, ordem: list):
    r = plano["rotas"][motorista - 1]
    nova = [_item(plano, x)["id"] for x in ordem]
    faltando = [x for x in r["paradas"] if x not in nova]
    r["paradas"] = nova + faltando
    return recalcular(plano)


def remover(plano, item_ids=None, bairros=None):
    if item_ids:
        atualizar_filtros(plano, remover_ids=[_item(plano, x)["id"] for x in item_ids])
    if bairros:
        atualizar_filtros(plano, ignorar_bairros=bairros)
    return recalcular(plano)


def adicionar_parada(plano, endereco, janela_inicio=None, janela_fim=None, nao_adiantar=False, motorista=None,
                     observacoes=""):
    nums = [it.get("numero") or 0 for it in plano["itens"]]
    novo = preparar_item({"id": f"x{len([i for i in plano['itens'] if str(i['id']).startswith('x')]) + 1}",
                          "numero": None, "endereco_original": endereco, "janela_inicio": janela_inicio,
                          "janela_fim": janela_fim, "nao_adiantar": nao_adiantar, "observacoes": observacoes,
                          "adicionado_manual": True})
    plano["itens"].append(novo)
    geocodificar_itens(plano)
    if novo.get("lat") is None:
        db.salvar_plano(plano)
        raise ValueError(f"Não encontrei o endereço: {endereco}")
    if not plano["rotas"]:
        plano["rotas"] = [{"motorista": 1, "paradas": []}]
    if motorista:
        return mover_parada(plano, novo["id"], motorista)
    # escolhe o motorista onde a inserção custa menos
    itens = _ativos_geocodificados(plano)
    idx = {it["id"]: i + 1 for i, it in enumerate(itens)}
    p = _problema(plano, itens)
    melhor = None
    for r in plano["rotas"]:
        base = [idx[x] for x in r["paradas"] if x in idx]
        c0 = optimizer.custo(p, base)
        for k in range(len(base) + 1):
            c = optimizer.custo(p, base[:k] + [idx[novo["id"]]] + base[k:]) - c0
            if melhor is None or c < melhor[0]:
                melhor = (c, r["motorista"], k)
    _, m, k = melhor
    plano["rotas"][m - 1]["paradas"].insert(k, novo["id"])
    _ = nums
    return recalcular(plano)


def marcar_nao_adiantar(plano, item_id, valor=True, janela_inicio=None, janela_fim=None):
    it = _item(plano, item_id)
    it["nao_adiantar"] = bool(valor)
    if janela_inicio:
        it["janela_inicio"] = janela_inicio
    if janela_fim:
        it["janela_fim"] = janela_fim
    return recalcular(plano)


def resumo_texto(plano):
    """Resumo compacto do plano para a IA."""
    linhas = [f"Plano {plano['id']} – {plano['data']} – {plano['turno_nome']} (saída {plano['turno']})",
              f"Origem: {plano['origem']['endereco']}",
              f"Filtros: {plano['filtros']}", f"Parâmetros: {plano['parametros']}"]
    ativos = [it for it in plano["itens"] if it.get("ativo", True)]
    inativos = [it for it in plano["itens"] if not it.get("ativo", True)]
    linhas.append(f"Itens ativos ({len(ativos)}):")
    for it in plano["itens"]:
        if not it.get("ativo", True):
            continue
        jan = f" janela {it['janela_inicio'] or '--'}-{it['janela_fim'] or '--'}" if (it.get("janela_inicio") or it.get("janela_fim")) else ""
        flags = (" NÃO-ADIANTAR" if it.get("nao_adiantar") else "") + (" SEM-COORD" if it.get("lat") is None else "")
        linhas.append(f"  #{it['id']} {it.get('bairro') or ''} | {it['endereco']}{jan}{flags}")
    if inativos:
        linhas.append("Itens fora: " + ", ".join(f"#{it['id']}({it.get('motivo_exclusao')})" for it in inativos))
    for r in plano["rotas"]:
        m = r.get("metricas", {})
        linhas.append(f"Motorista {r['motorista']}: {m.get('paradas')} paradas, {m.get('km')} km, "
                      f"{m.get('total_min')} min, término {m.get('termino')}, atrasos {m.get('atrasados')} -> "
                      + " > ".join(f"#{x}" for x in r["paradas"]))
    b = plano.get("benchmark")
    if b:
        linhas.append("Benchmark: " + b["explicacao"])
    return "\n".join(linhas)
