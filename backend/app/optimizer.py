"""Motor de roteirização.

Fluxo:
  1. matriz de tempo/distância entre origem (índice 0) e paradas (1..n)
  2. para cada quantidade de motoristas k (1..3, ou a forçada pelo usuário/memória):
       gera várias DIVISÕES candidatas (varredura angular por eixo de saída com vários
       pontos de corte, k-means com várias sementes, agrupamento por eixo memorizado)
       -> melhora a divisão movendo paradas entre motoristas
       -> para cada motorista testa várias ORDENS (vizinho mais próximo, prazo mais
          curto primeiro, varredura, inserção mais barata) + busca local 2-opt / or-opt
  3. compara tudo (km, tempo, término, atrasos) e recomenda a melhor opção, explicando.

Regras de janela:
  * chegou depois do fim da janela -> atraso (penalidade alta)
  * item "não pode adiantar": chegou antes do início -> aguarda no local (tempo conta,
    mas a rota NÃO é reordenada só por isso; apenas sinalizamos a espera)
  * item comum com janela: pode entregar antes do início (configurável: janela_inicio_rigida)
"""
from __future__ import annotations

import math
import random
from dataclasses import dataclass, field

PEN_ATRASO_MIN = 8.0      # custo por minuto de atraso
PEN_ATRASO_ITEM = 40.0    # custo fixo por parada atrasada
PESO_ESPERA = 0.25        # espera custa pouco (motorista pode aguardar)
PESO_MAKESPAN = 0.6       # equilíbrio entre motoristas (tempo do motorista mais longo)
CORES = ["#2563eb", "#dc2626", "#16a34a", "#9333ea", "#ea580c", "#0891b2"]


def hhmm_para_min(h: str | None):
    if not h:
        return None
    hh, mm = h.split(":")
    return int(hh) * 60 + int(mm)


def min_para_hhmm(m: float | None):
    if m is None:
        return None
    m = int(round(m))
    return f"{(m // 60) % 24:02d}:{m % 60:02d}"


@dataclass
class Problema:
    pontos: list            # [(lat,lng)] índice 0 = origem
    dist: list              # metros
    dur: list               # segundos
    janela_ini: list        # min desde 00:00 ou None (índice alinhado com pontos)
    janela_fim: list
    nao_adiantar: list
    servico: list           # minutos de atendimento por parada
    saida_min: float
    retorno_base: bool = False
    janela_inicio_rigida: bool = False
    grupo: list = field(default_factory=list)  # eixo/grupo memorizado por ponto (ou None)

    @property
    def n(self):
        return len(self.pontos) - 1


# ------------------------------------------------------------------ avaliação

def avaliar(p: Problema, rota: list[int], detalhar=False):
    t = p.saida_min
    km = drive = espera = atraso = servico = 0.0
    atrasados = 0
    etas = []
    ant = 0
    for idx in rota:
        km += p.dist[ant][idx] / 1000
        d = p.dur[ant][idx] / 60
        drive += d
        t += d
        chegada = t
        esp = 0.0
        ji, jf = p.janela_ini[idx], p.janela_fim[idx]
        if ji is not None and t < ji and (p.nao_adiantar[idx] or p.janela_inicio_rigida):
            esp = ji - t
            t = ji
            espera += esp
        atr = 0.0
        if jf is not None and t > jf:
            atr = t - jf
            atraso += atr
            atrasados += 1
        t += p.servico[idx]
        servico += p.servico[idx]
        if detalhar:
            etas.append({"chegada": min_para_hhmm(chegada), "espera_min": round(esp),
                         "inicio_atendimento": min_para_hhmm(chegada + esp), "saida": min_para_hhmm(t),
                         "atraso_min": round(atr), "chegou_cedo": esp > 0})
        ant = idx
    if p.retorno_base and rota:
        km += p.dist[ant][0] / 1000
        d = p.dur[ant][0] / 60
        drive += d
        t += d
    total = t - p.saida_min
    custo = drive + PESO_ESPERA * espera + PEN_ATRASO_MIN * atraso + PEN_ATRASO_ITEM * atrasados
    r = {"km": km, "direcao_min": drive, "espera_min": espera, "servico_min": servico, "total_min": total,
         "termino_min": t, "atraso_min": atraso, "atrasados": atrasados, "custo": custo}
    if detalhar:
        r["etas"] = etas
    return r


def custo(p, rota):
    return avaliar(p, rota)["custo"]


# ------------------------------------------------------------------ ordem (1 motorista)

def _vizinho_mais_proximo(p, nos, peso_prazo=0.0):
    rest = set(nos)
    rota, atual, t = [], 0, p.saida_min
    while rest:
        def score(j):
            d = p.dur[atual][j] / 60
            s = d
            if peso_prazo and p.janela_fim[j] is not None:
                folga = p.janela_fim[j] - (t + d)
                s += peso_prazo * max(0.0, 90 - folga)  # prioriza quem tem limite mais curto
            return s
        j = min(rest, key=score)
        t += p.dur[atual][j] / 60 + p.servico[j]
        rota.append(j)
        rest.remove(j)
        atual = j
    return rota


def _angulo(p, j):
    (la0, ln0), (la, ln) = p.pontos[0], p.pontos[j]
    return math.atan2(la - la0, (ln - ln0) * math.cos(math.radians(la0)))


def _varredura(p, nos, inverter=False):
    if not nos:
        return []
    ang = sorted(nos, key=lambda j: _angulo(p, j), reverse=inverter)
    # começa pelo mais próximo da origem e segue o giro
    k = min(range(len(ang)), key=lambda i: p.dur[0][ang[i]])
    return ang[k:] + ang[:k]


def _insercao_mais_barata(p, nos):
    rota = []
    for j in sorted(nos, key=lambda j: -p.dur[0][j]):  # dos mais longe para os mais perto
        melhor, pos = None, 0
        for i in range(len(rota) + 1):
            c = custo(p, rota[:i] + [j] + rota[i:])
            if melhor is None or c < melhor:
                melhor, pos = c, i
        rota.insert(pos, j)
    return rota


def _busca_local(p, rota, max_passes=30):
    melhor = list(rota)
    melhor_c = custo(p, melhor)
    n = len(melhor)
    for _ in range(max_passes):
        melhorou = False
        # 2-opt (inverte trecho)
        for i in range(n - 1):
            for k in range(i + 1, n):
                cand = melhor[:i] + melhor[i:k + 1][::-1] + melhor[k + 1:]
                c = custo(p, cand)
                if c + 1e-9 < melhor_c:
                    melhor, melhor_c, melhorou = cand, c, True
        # or-opt (move trechos de 1 a 3 paradas)
        for tam in (1, 2, 3):
            for i in range(n - tam + 1):
                seg = melhor[i:i + tam]
                resto = melhor[:i] + melhor[i + tam:]
                for j in range(len(resto) + 1):
                    if j == i:
                        continue
                    cand = resto[:j] + seg + resto[j:]
                    c = custo(p, cand)
                    if c + 1e-9 < melhor_c:
                        melhor, melhor_c, melhorou = cand, c, True
                        break
        if not melhorou:
            break
    return melhor


def otimizar_ordem(p: Problema, nos: list[int], retornar_testes=False):
    """Testa várias ordens iniciais + busca local; devolve a melhor (e o resumo dos testes)."""
    if len(nos) <= 1:
        r = list(nos)
        return (r, [{"metodo": "única", "custo": custo(p, r)}]) if retornar_testes else r
    candidatos = {
        "vizinho mais próximo": _vizinho_mais_proximo(p, nos),
        "prazo mais curto primeiro": _vizinho_mais_proximo(p, nos, peso_prazo=0.6),
        "varredura horária": _varredura(p, nos),
        "varredura anti-horária": _varredura(p, nos, inverter=True),
    }
    if len(nos) <= 45:
        candidatos["inserção mais barata"] = _insercao_mais_barata(p, nos)
    testes = []
    vistos = set()
    resultados = []
    for nome, r in candidatos.items():
        r2 = _busca_local(p, r)
        c = custo(p, r2)
        testes.append({"metodo": nome, "custo_inicial": round(custo(p, r), 1), "custo": round(c, 1)})
        if tuple(r2) not in vistos:
            vistos.add(tuple(r2))
            resultados.append((c, r2))
    resultados.sort(key=lambda x: x[0])
    melhor = resultados[0][1]
    return (melhor, testes) if retornar_testes else melhor


# ------------------------------------------------------------------ divisão (k motoristas)

def _dividir_varredura(p, k, inicio):
    nos = sorted(range(1, p.n + 1), key=lambda j: _angulo(p, j))
    nos = nos[inicio:] + nos[:inicio]
    tam = [p.n // k + (1 if i < p.n % k else 0) for i in range(k)]
    grupos, i = [], 0
    for t in tam:
        grupos.append(nos[i:i + t])
        i += t
    return grupos


def _dividir_kmeans(p, k, semente):
    rnd = random.Random(semente)
    nos = list(range(1, p.n + 1))
    cos = math.cos(math.radians(p.pontos[0][0]))
    xy = {j: (p.pontos[j][1] * cos, p.pontos[j][0]) for j in nos}
    centros = [xy[j] for j in rnd.sample(nos, k)]
    grupos = []
    for _ in range(25):
        grupos = [[] for _ in range(k)]
        for j in nos:
            c = min(range(k), key=lambda c: (xy[j][0] - centros[c][0]) ** 2 + (xy[j][1] - centros[c][1]) ** 2)
            grupos[c].append(j)
        novos = []
        for c in range(k):
            if grupos[c]:
                novos.append((sum(xy[j][0] for j in grupos[c]) / len(grupos[c]),
                              sum(xy[j][1] for j in grupos[c]) / len(grupos[c])))
            else:
                novos.append(xy[rnd.choice(nos)])
        if novos == centros:
            break
        centros = novos
    return [g for g in grupos if g] if all(grupos) else _dividir_varredura(p, k, 0)


def _respeitar_grupos(p, grupos):
    """Paradas do mesmo eixo memorizado ficam com o mesmo motorista (o da maioria)."""
    if not any(p.grupo):
        return grupos
    dono = {}
    for gi, g in enumerate(grupos):
        for j in g:
            if p.grupo[j]:
                dono.setdefault(p.grupo[j], {}).setdefault(gi, 0)
                dono[p.grupo[j]][gi] += 1
    alvo = {eixo: max(cont, key=cont.get) for eixo, cont in dono.items()}
    novos = [[] for _ in grupos]
    for gi, g in enumerate(grupos):
        for j in g:
            novos[alvo.get(p.grupo[j], gi) if p.grupo[j] else gi].append(j)
    return [g for g in novos if g]


def _custo_plano(p, rotas):
    avs = [avaliar(p, r) for r in rotas]
    return sum(a["custo"] for a in avs) + PESO_MAKESPAN * max((a["total_min"] for a in avs), default=0)


def _melhorar_divisao(p, rotas, max_iter=3):
    """Move paradas entre motoristas (inserção na melhor posição) enquanto melhorar."""
    rotas = [list(r) for r in rotas]
    atual = _custo_plano(p, rotas)
    for _ in range(max_iter):
        melhorou = False
        for a in range(len(rotas)):
            for j in list(rotas[a]):
                if len(rotas[a]) <= 1 or (p.grupo[j] if p.grupo else None):
                    continue
                for b in range(len(rotas)):
                    if a == b:
                        continue
                    origem = [x for x in rotas[a] if x != j]
                    melhor_pos, melhor_c = None, atual
                    for pos in range(len(rotas[b]) + 1):
                        dest = rotas[b][:pos] + [j] + rotas[b][pos:]
                        teste = [origem if i == a else dest if i == b else r for i, r in enumerate(rotas)]
                        c = _custo_plano(p, teste)
                        if c + 1e-6 < melhor_c:
                            melhor_pos, melhor_c = pos, c
                    if melhor_pos is not None:
                        rotas[a] = origem
                        rotas[b] = rotas[b][:melhor_pos] + [j] + rotas[b][melhor_pos:]
                        atual = melhor_c
                        melhorou = True
                        break
        if not melhorou:
            break
    return rotas


def resumo_plano(p, rotas):
    avs = [avaliar(p, r) for r in rotas]
    return {
        "motoristas": len(rotas),
        "km_total": round(sum(a["km"] for a in avs), 1),
        "direcao_total_min": round(sum(a["direcao_min"] for a in avs)),
        "maior_rota_min": round(max((a["total_min"] for a in avs), default=0)),
        "termino_ultimo": min_para_hhmm(max((a["termino_min"] for a in avs), default=p.saida_min)),
        "atrasados": sum(a["atrasados"] for a in avs),
        "atraso_min": round(sum(a["atraso_min"] for a in avs)),
        "espera_min": round(sum(a["espera_min"] for a in avs)),
        "paradas_por_motorista": [len(r) for r in rotas],
        "km_por_motorista": [round(a["km"], 1) for a in avs],
        "min_por_motorista": [round(a["total_min"]) for a in avs],
        "score": round(_custo_plano(p, rotas), 1),
    }


def otimizar_k(p: Problema, k: int, n_opcoes=3):
    """Testa várias divisões para k motoristas; devolve as melhores opções (já ordenadas)."""
    k = max(1, min(k, p.n))
    if k == 1:
        rota, testes = otimizar_ordem(p, list(range(1, p.n + 1)), retornar_testes=True)
        return [{"metodo_divisao": "1 motorista", "rotas": [rota], "resumo": resumo_plano(p, [rota]),
                 "ordens_testadas": testes}]
    divisoes = []
    passos = sorted({int(i * p.n / 8) for i in range(8)})
    for s in passos:
        divisoes.append((f"varredura por eixo (corte {s})", _dividir_varredura(p, k, s)))
    for seed in range(5):
        divisoes.append((f"agrupamento por proximidade (semente {seed})", _dividir_kmeans(p, k, seed)))
    vistos, opcoes = set(), []
    for nome, grupos in divisoes:
        grupos = _respeitar_grupos(p, grupos)
        assinatura = tuple(sorted(tuple(sorted(g)) for g in grupos))
        if assinatura in vistos:
            continue
        vistos.add(assinatura)
        rotas = [otimizar_ordem(p, g) for g in grupos]
        rotas = _melhorar_divisao(p, rotas)
        rotas = [otimizar_ordem(p, r) for r in rotas if r]
        assinatura2 = tuple(sorted(tuple(sorted(g)) for g in rotas))
        if assinatura2 in vistos and assinatura2 != assinatura:
            continue
        vistos.add(assinatura2)
        opcoes.append({"metodo_divisao": nome, "rotas": rotas, "resumo": resumo_plano(p, rotas)})
    opcoes.sort(key=lambda o: o["resumo"]["score"])
    return opcoes[:n_opcoes] + [{"_total_testadas": len(opcoes)}]


def benchmark(p: Problema, ks=(1, 2, 3), max_minutos_rota=240, k_forcado=None):
    """Compara 1..3 motoristas (várias divisões e ordens cada) e recomenda a melhor."""
    if p.n == 0:
        return {"opcoes": [], "recomendada": None, "explicacao": "Nenhuma parada ativa."}
    ks = [k for k in ks if k <= p.n] or [1]
    if k_forcado:
        ks = [min(int(k_forcado), p.n)]
    todas, testadas = [], 0
    for k in ks:
        res = otimizar_k(p, k)
        testadas += res[-1]["_total_testadas"] if "_total_testadas" in res[-1] else 1
        res = [r for r in res if "rotas" in r]
        for i, r in enumerate(res):
            r["id"] = f"k{k}-{i + 1}"
            r["k"] = k
            todas.append(r)
    melhores_por_k = {}
    for o in todas:
        melhores_por_k.setdefault(o["k"], o)
    # regra de recomendação
    rec = None
    motivo = ""
    if k_forcado:
        rec = melhores_por_k[ks[0]]
        motivo = f"Quantidade de motoristas fixada em {ks[0]} (pedido/memória)."
    else:
        viaveis = [o for k, o in sorted(melhores_por_k.items())
                   if o["resumo"]["atrasados"] == 0 and o["resumo"]["maior_rota_min"] <= max_minutos_rota]
        if viaveis:
            rec = viaveis[0]
            motivo = (f"{rec['k']} motorista(s) é o menor número que cumpre todas as janelas e mantém a maior rota "
                      f"em {rec['resumo']['maior_rota_min']} min (limite {int(max_minutos_rota)} min).")
            # se um motorista a mais reduz muito o tempo com pouco km extra, sugere como alternativa
        else:
            # menor atraso; empatando, a que termina a maior rota mais cedo; depois menos motoristas
            rec = min(melhores_por_k.values(),
                      key=lambda o: (o["resumo"]["atraso_min"], o["resumo"]["atrasados"],
                                     o["resumo"]["maior_rota_min"], o["k"]))
            motivo = ("Nenhuma opção cumpriu todas as janelas dentro do limite de tempo; escolhida a de menor atraso "
                      f"({rec['resumo']['atrasados']} parada(s), {rec['resumo']['atraso_min']} min).")
    rec["recomendada"] = True
    comparativo = []
    for k, o in sorted(melhores_por_k.items()):
        r = o["resumo"]
        comparativo.append({"k": k, "id": o["id"], "km_total": r["km_total"], "maior_rota_min": r["maior_rota_min"],
                            "direcao_total_min": r["direcao_total_min"], "termino_ultimo": r["termino_ultimo"],
                            "atrasados": r["atrasados"], "recomendada": o is rec})
    alt = [c for c in comparativo if not c["recomendada"]]
    rr = rec["resumo"]
    extras = []
    for c in alt:
        dk = c["km_total"] - rr["km_total"]
        dt = c["maior_rota_min"] - rr["maior_rota_min"]
        extras.append(f"{c['k']} motorista(s): {c['km_total']} km ({dk:+.1f}), maior rota {c['maior_rota_min']} min "
                      f"({dt:+d}), {c['atrasados']} atraso(s)")
    explicacao = motivo + (" Alternativas: " + "; ".join(extras) + "." if extras else "")
    return {"opcoes": todas, "comparativo": comparativo, "recomendada": rec["id"], "explicacao": explicacao,
            "combinacoes_testadas": testadas}
