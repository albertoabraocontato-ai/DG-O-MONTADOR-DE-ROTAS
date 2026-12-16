"""Agente de IA (Claude) do montador de rotas.

- Conversa em português, opera o plano via ferramentas (filtrar, roteirizar, mover...)
- Aprende: salva memórias estruturadas com a ferramenta `lembrar` sempre que o usuário
  expressa uma regra/preferência duradoura, e essas memórias são aplicadas automaticamente
  pelo motor nas próximas roteirizações (ver memory.regras_para_motor).
- Provedores: Claude (ANTHROPIC_API_KEY) ou Gemini grátis (GEMINI_API_KEY) – ver config.provedor_ia().
- Sem nenhuma chave, cai num interpretador de comandos simples (modo offline).
"""
from __future__ import annotations

import json
import re

from . import config, db, memory, planner
from .parsing import interpretar_faixas

SYSTEM = """Você é o assistente de roteirização da DG, uma operação de entregas em Belo Horizonte (MG).
Fale em português do Brasil, de forma curta e prática (o usuário está no celular, no meio da operação).

CONTEXTO FIXO
- Todos os motoristas saem da base: Rua Manoel Lopes Coelho, 174 – Itapoã, BH (salvo pedido pontual).
- Turnos: 06:00 (manhã), 13:30 (tarde), 16:30 (fim de tarde/noite). Horários estimados partem da saída do turno.
- Eixos típicos de BH para evitar zigue-zague: Norte/Pampulha/Castelo/Venda Nova/Neves; Leste/Centro-Sul/
  Gameleira/Contagem; Oeste/Sul/Buritis/Diamante/Barreiro. Agrupe por proximidade e sentido de deslocamento.

COMO AGIR
- Use as ferramentas para fazer as alterações de fato; não apenas descreva.
- "faz só até a 13" -> filtrar(ate_item=13). "da 18 a 22 pode ignorar" -> filtrar(ignorar="18-22").
  "tira o Santo Agostinho" -> filtrar(ignorar_bairros=["Santo Agostinho"]). "divide por 2" -> roteirizar(motoristas=2).
  "testa outras combinações" -> roteirizar(motoristas=0) e compare as opções do benchmark.
- Depois de mudar filtros/paradas, se já havia rotas, rode roteirizar de novo (ou reotimizar_ordem se o usuário
  quer manter a divisão) para entregar km, tempo e links atualizados.
- Sempre que fechar uma divisão, mostre o comparativo (km e tempo de cada opção testada) e diga por que a
  escolhida é a melhor. Nunca se contente com a primeira ordem.
- Item "não pode adiantar": o motorista pode chegar antes e aguardar. Não quebre a lógica geográfica por
  causa disso; apenas sinalize a janela e a espera.
- Responda com o resultado: por motorista, nº de paradas, km, tempo, término e que os links do Maps estão
  atualizados no painel. Sem rodeios.

MEMÓRIA (aprendizado contínuo)
- Sempre que o usuário disser algo que vale para o futuro (preferência de divisão, regra de espera, bairro que
  sempre deve sair, eixo de um bairro, padrão de um turno, correção de endereço, tempo de atendimento, limite de
  tempo de rota), chame `lembrar` com o tipo estruturado certo, SEM pedir permissão, e avise numa linha
  começando com "📌 Memorizei:".
- Correção de endereço ou de eixo também é aprendizado (ex.: "esse endereço é no Carlos Prates" -> correcao_endereco).
- NÃO memorize coisas que só valem para hoje: números de item, "só até a 13", remoções pontuais. Na dúvida
  sobre um bairro removido, aplique só hoje e pergunte em uma frase se deve virar regra.
- Use escopo "turno:06:00" / "turno:13:30" / "turno:16:30" quando a regra for de um turno específico.
- Se uma memória existente estiver errada ou o usuário contradisser, atualize (lembrar sobrescreve o mesmo tipo)
  ou use `esquecer`.
"""

TOOLS = [
    {"name": "ver_plano", "description": "Mostra o estado atual do plano (itens, filtros, rotas, benchmark).",
     "input_schema": {"type": "object", "properties": {}}},
    {"name": "filtrar", "description": "Aplica cortes/exclusões. Itens excluídos não são apagados (podem ser reativados).",
     "input_schema": {"type": "object", "properties": {
         "ate_item": {"type": "integer", "description": "Considerar somente até este número de item"},
         "ignorar": {"type": "string", "description": "Faixas/itens a ignorar, ex.: '18-22, 25'"},
         "ignorar_bairros": {"type": "array", "items": {"type": "string"}},
         "remover_itens": {"type": "array", "items": {"type": "string"}, "description": "IDs/números de itens"},
         "ignorar_retiradas": {"type": "boolean"}}}},
    {"name": "reativar", "description": "Desfaz exclusões de itens ou bairros.",
     "input_schema": {"type": "object", "properties": {
         "itens": {"type": "array", "items": {"type": "string"}},
         "bairros": {"type": "array", "items": {"type": "string"}}}}},
    {"name": "roteirizar", "description": "Geocodifica e roda o benchmark: testa várias divisões e ordens para "
     "1, 2 e 3 motoristas (ou a quantidade pedida) e aplica a melhor. motoristas=0 => automático.",
     "input_schema": {"type": "object", "properties": {"motoristas": {"type": "integer", "minimum": 0, "maximum": 6}}}},
    {"name": "escolher_opcao", "description": "Aplica outra opção do benchmark (id como 'k2-2').",
     "input_schema": {"type": "object", "properties": {"opcao_id": {"type": "string"}}, "required": ["opcao_id"]}},
    {"name": "reotimizar_ordem", "description": "Mantém a divisão e reotimiza só a ordem das paradas.",
     "input_schema": {"type": "object", "properties": {"motorista": {"type": "integer"}}}},
    {"name": "mover_parada", "description": "Move um item para outro motorista (posição opcional, 1 = primeira).",
     "input_schema": {"type": "object", "properties": {"item": {"type": "string"}, "para_motorista": {"type": "integer"},
                                                       "posicao": {"type": "integer"}},
                      "required": ["item", "para_motorista"]}},
    {"name": "reordenar", "description": "Define a ordem exata das paradas de um motorista (lista de itens).",
     "input_schema": {"type": "object", "properties": {"motorista": {"type": "integer"},
                                                       "ordem": {"type": "array", "items": {"type": "string"}}},
                      "required": ["motorista", "ordem"]}},
    {"name": "adicionar_parada", "description": "Adiciona um ponto novo e encaixa no melhor motorista/posição.",
     "input_schema": {"type": "object", "properties": {
         "endereco": {"type": "string"}, "janela_inicio": {"type": "string"}, "janela_fim": {"type": "string"},
         "nao_adiantar": {"type": "boolean"}, "motorista": {"type": "integer"}, "observacoes": {"type": "string"}},
         "required": ["endereco"]}},
    {"name": "marcar_nao_adiantar", "description": "Marca/desmarca item como 'não pode adiantar' (motorista aguarda).",
     "input_schema": {"type": "object", "properties": {"item": {"type": "string"}, "valor": {"type": "boolean"},
                                                       "janela_inicio": {"type": "string"}, "janela_fim": {"type": "string"}},
                      "required": ["item"]}},
    {"name": "definir_origem", "description": "Altera a origem só deste plano. Sem endereço = volta à base padrão.",
     "input_schema": {"type": "object", "properties": {"endereco": {"type": "string"}}}},
    {"name": "lembrar", "description": "Salva/atualiza uma memória permanente. Tipos estruturados e formato de dados: "
     "ignorar_bairro{bairro}; ignorar_retiradas{valor}; eixo_bairro{bairro,eixo}; motoristas_padrao{n}; "
     "max_minutos_rota{min}; tempo_servico_min{min}; nao_adiantar_aguardar{valor}; janela_inicio_rigida{valor}; "
     "retorno_base{valor}; correcao_endereco{de,para}; nao_adiantar_endereco{trecho}; "
     "nao_adiantar_apos{hora} (ex.: {\"hora\": \"16:00\"}: janelas que começam nesse horário ou depois não "
     "podem adiantar); tolerancia_adiantar{min,trecho} (ex.: {\"min\": 20, \"trecho\": \"Heliópolis\"}: "
     "item que não pode adiantar pode ser entregue até N min antes do início; sem trecho vale para todos); preferencia{} (texto livre, NÃO é aplicada pelo motor: prefira um tipo estruturado).",
     "input_schema": {"type": "object", "properties": {
         "tipo": {"type": "string", "enum": memory.TIPOS},
         "conteudo": {"type": "string", "description": "Frase clara do que foi aprendido"},
         "dados": {"type": "object"},
         "escopo": {"type": "string", "description": "global | turno:06:00 | turno:13:30 | turno:16:30"}},
         "required": ["tipo", "conteudo"]}},
    {"name": "esquecer", "description": "Desativa uma memória pelo id.",
     "input_schema": {"type": "object", "properties": {"memoria_id": {"type": "string"}}, "required": ["memoria_id"]}},
]


def _resumo_benchmark(plano):
    b = plano.get("benchmark") or {}
    return {"comparativo": b.get("comparativo"), "explicacao": b.get("explicacao"),
            "combinacoes_testadas": b.get("combinacoes_testadas"),
            "outras_opcoes": [{"id": o["id"], "k": o["k"], "metodo": o["metodo_divisao"],
                               "km": o["resumo"]["km_total"], "maior_rota_min": o["resumo"]["maior_rota_min"],
                               "atrasados": o["resumo"]["atrasados"]} for o in b.get("opcoes", [])][:9],
            "rotas": [{"motorista": r["motorista"], **r.get("metricas", {}), "ordem": r["paradas"]}
                      for r in plano["rotas"]],
            "avisos": plano.get("avisos")}


def executar_ferramenta(plano, nome, args, acoes):
    """Executa uma ferramenta sobre o plano. Retorna texto/JSON para a IA."""
    a = args or {}
    if nome == "ver_plano":
        return planner.resumo_texto(plano)
    if nome == "filtrar":
        r = planner.atualizar_filtros(plano, ate_item=a.get("ate_item"), ignorar=a.get("ignorar"),
                                      ignorar_bairros=a.get("ignorar_bairros"), remover_ids=a.get("remover_itens"),
                                      ignorar_retiradas=a.get("ignorar_retiradas"))
        planner.recalcular(plano)
        acoes.append({"tipo": "filtro", "detalhe": a})
        return json.dumps(r, ensure_ascii=False)
    if nome == "reativar":
        r = planner.reativar(plano, a.get("itens"), a.get("bairros"))
        planner.recalcular(plano)
        acoes.append({"tipo": "reativar", "detalhe": a})
        return json.dumps(r, ensure_ascii=False)
    if nome == "roteirizar":
        planner.aplicar_memorias(plano)
        planner.roteirizar(plano, a.get("motoristas") or None)
        acoes.append({"tipo": "roteirizar", "detalhe": a})
        return json.dumps(_resumo_benchmark(plano), ensure_ascii=False)
    if nome == "escolher_opcao":
        planner.escolher_opcao(plano, a["opcao_id"])
        acoes.append({"tipo": "escolher_opcao", "detalhe": a})
        return json.dumps(_resumo_benchmark(plano), ensure_ascii=False)
    if nome == "reotimizar_ordem":
        planner.reotimizar_ordem(plano, a.get("motorista"))
        acoes.append({"tipo": "reotimizar", "detalhe": a})
        return json.dumps(_resumo_benchmark(plano)["rotas"], ensure_ascii=False)
    if nome == "mover_parada":
        planner.mover_parada(plano, a["item"], int(a["para_motorista"]), a.get("posicao"))
        acoes.append({"tipo": "mover", "detalhe": a})
        return json.dumps(_resumo_benchmark(plano)["rotas"], ensure_ascii=False)
    if nome == "reordenar":
        planner.reordenar(plano, int(a["motorista"]), a["ordem"])
        acoes.append({"tipo": "reordenar", "detalhe": a})
        return json.dumps(_resumo_benchmark(plano)["rotas"], ensure_ascii=False)
    if nome == "adicionar_parada":
        planner.adicionar_parada(plano, a["endereco"], a.get("janela_inicio"), a.get("janela_fim"),
                                 bool(a.get("nao_adiantar")), a.get("motorista"), a.get("observacoes", ""))
        acoes.append({"tipo": "adicionar", "detalhe": a})
        return json.dumps(_resumo_benchmark(plano)["rotas"], ensure_ascii=False)
    if nome == "marcar_nao_adiantar":
        planner.marcar_nao_adiantar(plano, a["item"], a.get("valor", True), a.get("janela_inicio"), a.get("janela_fim"))
        acoes.append({"tipo": "nao_adiantar", "detalhe": a})
        return json.dumps(_resumo_benchmark(plano)["rotas"], ensure_ascii=False)
    if nome == "definir_origem":
        planner.definir_origem(plano, a.get("endereco"))
        if plano["rotas"]:
            planner.roteirizar(plano, len(plano["rotas"]))
        acoes.append({"tipo": "origem", "detalhe": a})
        return json.dumps(plano["origem"], ensure_ascii=False)
    if nome == "lembrar":
        m = memory.salvar(a["tipo"], a["conteudo"], a.get("dados") or {}, a.get("escopo") or "global", origem="chat")
        acoes.append({"tipo": "memoria", "detalhe": {"id": m["id"], "conteudo": m["conteudo"]}})
        # aplica já no plano atual as regras que afetam filtros/parâmetros
        planner.aplicar_memorias(plano)
        db.salvar_plano(plano)
        return json.dumps({"ok": True, "id": m["id"]}, ensure_ascii=False)
    if nome == "esquecer":
        memory.atualizar(a["memoria_id"], ativo=False)
        acoes.append({"tipo": "esquecer", "detalhe": a})
        return "ok"
    return f"Ferramenta desconhecida: {nome}"


# ------------------------------------------------------------------ chat com Claude

def _cliente():
    import anthropic
    return anthropic.Anthropic(api_key=config.ANTHROPIC_API_KEY or None)


def conversar(plano: dict, mensagem: str) -> dict:
    """Processa uma mensagem do usuário. Retorna {resposta, acoes, plano}."""
    acoes: list = []
    historico = db.historico(plano["id"], limite=20)
    db.add_msg(plano["id"], "user", mensagem)
    provedor = config.provedor_ia()
    if not provedor:
        resposta = conversar_offline(plano, mensagem, acoes)
        db.add_msg(plano["id"], "assistant", resposta, acoes)
        return {"resposta": resposta, "acoes": acoes, "plano": plano}
    if provedor == "gemini":
        from . import gemini
        contexto = (f"<memorias_vigentes>\n{memory.texto_para_prompt(plano['turno'])}\n</memorias_vigentes>\n"
                    f"<plano_atual>\n{planner.resumo_texto(plano)}\n</plano_atual>\n\n{mensagem}")
        try:
            resposta = gemini.conversar(SYSTEM, TOOLS, historico, contexto,
                                        lambda nome, args: executar_ferramenta(plano, nome, args, acoes))
        except gemini.ErroGemini as e:
            resposta = str(e)
            if acoes:  # as ferramentas já rodaram: o plano mudou mesmo sem a resposta final da IA
                feito = ", ".join(sorted({a["tipo"] for a in acoes}))
                resposta = f"Alterações aplicadas ({feito}); confira o plano ao lado. Obs.: {resposta}"
        except Exception:
            resposta = "Sem conexão com o Gemini. Usei o modo simples:\n" + conversar_offline(plano, mensagem, acoes)
        resposta = resposta or "Feito."
        db.add_msg(plano["id"], "assistant", resposta, acoes)
        return {"resposta": resposta, "acoes": acoes, "plano": plano}

    import anthropic

    client = _cliente()
    msgs = []
    for h in historico:
        if h["texto"]:
            msgs.append({"role": h["papel"], "content": h["texto"]})
    # garante alternância user/assistant
    while msgs and msgs[0]["role"] != "user":
        msgs.pop(0)
    contexto = (f"<memorias_vigentes>\n{memory.texto_para_prompt(plano['turno'])}\n</memorias_vigentes>\n"
                f"<plano_atual>\n{planner.resumo_texto(plano)}\n</plano_atual>\n\n{mensagem}")
    msgs.append({"role": "user", "content": contexto})
    resposta_txt = ""
    try:
        for _ in range(12):  # limite de rodadas de ferramenta por mensagem
            resp = client.beta.messages.create(
                model=config.CLAUDE_MODEL,
                max_tokens=16000,
                system=[{"type": "text", "text": SYSTEM, "cache_control": {"type": "ephemeral"}}],
                tools=TOOLS,
                messages=msgs,
                thinking={"type": "adaptive"},
                output_config={"effort": "medium"},
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
            )
            if resp.stop_reason == "refusal":
                resposta_txt = "Não consegui processar esse pedido. Pode reformular?"
                break
            textos = [b.text for b in resp.content if b.type == "text"]
            usos = [b for b in resp.content if b.type == "tool_use"]
            if resp.stop_reason != "tool_use" or not usos:
                resposta_txt = "\n".join(textos).strip()
                break
            msgs.append({"role": "assistant", "content": resp.content})
            resultados = []
            for u in usos:
                try:
                    out = executar_ferramenta(plano, u.name, u.input, acoes)
                    resultados.append({"type": "tool_result", "tool_use_id": u.id, "content": out[:20000]})
                except Exception as e:  # erro vira resultado para a IA corrigir
                    resultados.append({"type": "tool_result", "tool_use_id": u.id, "content": f"Erro: {e}",
                                       "is_error": True})
            msgs.append({"role": "user", "content": resultados})
    except anthropic.AuthenticationError:
        resposta_txt = "Chave da API do Claude inválida. Confira ANTHROPIC_API_KEY no .env."
    except anthropic.RateLimitError:
        resposta_txt = "Limite de uso da API atingido. Tente de novo em instantes."
    except anthropic.APIStatusError as e:
        resposta_txt = f"Erro da API do Claude ({e.status_code}). Tente novamente."
    except anthropic.APIConnectionError:
        resposta_txt = "Sem conexão com a API do Claude. Usei o modo simples:\n" + conversar_offline(plano, mensagem, acoes)
    resposta_txt = resposta_txt or "Feito."
    db.add_msg(plano["id"], "assistant", resposta_txt, acoes)
    return {"resposta": resposta_txt, "acoes": acoes, "plano": plano}


# ------------------------------------------------------------------ leitura de romaneio por IA

TIPOS_IMAGEM = {"image/jpeg", "image/png", "image/webp", "image/gif"}


def _preparar_imagem(conteudo: bytes, media_type: str):
    """Reduz fotos grandes do celular (limite da API ~5 MB por imagem) mantendo legibilidade."""
    if len(conteudo) <= 3_500_000 and media_type in TIPOS_IMAGEM:
        return conteudo, media_type
    import io

    from PIL import Image, ImageOps
    img = ImageOps.exif_transpose(Image.open(io.BytesIO(conteudo))).convert("RGB")
    img.thumbnail((2400, 2400))
    for q in (85, 75, 65):
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=q)
        if buf.tell() <= 3_500_000:
            break
    return buf.getvalue(), "image/jpeg"


def extrair_itens_com_ia(pdf_bytes: bytes | None = None, texto: str | None = None, arquivos=None):
    """Usa o Claude para ler romaneios de layout livre: PDF (inclusive escaneado), fotos ou prints
    da tela, vários de uma vez. arquivos = [(bytes, media_type)]. Retorna itens no formato do parser."""
    import base64

    from pydantic import BaseModel

    class Item(BaseModel):
        numero: int
        endereco: str
        bairro: str
        cidade: str
        janela_inicio: str | None
        janela_fim: str | None
        nao_adiantar: bool
        retirada: bool
        produtos: str
        observacoes: str

    class Romaneio(BaseModel):
        itens: list[Item]

    instr = ("Extraia todos os itens deste romaneio de entregas. Regras: um objeto por ENDEREÇO (se uma linha/item "
             "tiver dois endereços diferentes, gere dois objetos com o mesmo número); janelas no formato HH:MM; "
             "nao_adiantar=true quando houver restrição de não adiantar/antecipar/somente a partir de; "
             "retirada=true quando a linha for apenas retirada/coleta; mantenha complemento (apto/bloco/sala) no "
             "endereço; cidade padrão Belo Horizonte. Quando houver colunas de horário (ex.: 'Entrega - Início' e "
             "'Entrega - Final'), a primeira hora do item é janela_inicio e a segunda é janela_fim; use null só se "
             "o item realmente não tiver horário.")
    content = []
    arquivos = list(arquivos or [])
    if pdf_bytes:
        arquivos.insert(0, (pdf_bytes, "application/pdf"))
    for dados, tipo in arquivos:
        if tipo == "application/pdf":
            content.append({"type": "document", "source": {"type": "base64", "media_type": "application/pdf",
                                                           "data": base64.standard_b64encode(dados).decode()}})
        else:
            dados, tipo = _preparar_imagem(dados, tipo)
            content.append({"type": "image", "source": {"type": "base64", "media_type": tipo,
                                                        "data": base64.standard_b64encode(dados).decode()}})
    if len(arquivos) > 1:
        content.append({"type": "text", "text": "Os arquivos acima são páginas/partes do MESMO romaneio, em ordem; "
                                                "não repita itens que aparecem em duas imagens."})
    if texto:
        content.append({"type": "text", "text": f"<romaneio>\n{texto}\n</romaneio>"})
    content.append({"type": "text", "text": instr})
    if config.provedor_ia() == "gemini":
        from . import gemini
        arqs = [(d, t) if t == "application/pdf" else _preparar_imagem(d, t) for d, t in arquivos]
        extra = (" Os arquivos são páginas/partes do MESMO romaneio, em ordem; não repita itens."
                 if len(arqs) > 1 else "")
        brutos = gemini.extrair_itens(arqs, texto, instr + extra)
        return _numerar_itens(brutos)
    client = _cliente()
    resp = client.messages.parse(model=config.CLAUDE_MODEL, max_tokens=16000,
                                 messages=[{"role": "user", "content": content}], output_format=Romaneio)
    return _numerar_itens([it.model_dump() for it in resp.parsed_output.itens])


def _numerar_itens(brutos: list[dict]):
    """Itens com o mesmo número (linha com 2 endereços) viram 3a, 3b..."""
    vistos: dict = {}
    for it in brutos:
        vistos[it["numero"]] = vistos.get(it["numero"], 0) + 1
    contagem: dict = {}
    itens = []
    for it in brutos:
        n = it["numero"]
        contagem[n] = contagem.get(n, 0) + 1
        suf = chr(ord("a") + contagem[n] - 1) if vistos[n] > 1 else ""
        itens.append({"id": f"{n}{suf}", "numero": n, "endereco_original": it.get("endereco", ""),
                      "bairro": it.get("bairro", ""), "cidade": it.get("cidade") or "Belo Horizonte",
                      "janela_inicio": it.get("janela_inicio") or None, "janela_fim": it.get("janela_fim") or None,
                      "nao_adiantar": bool(it.get("nao_adiantar")), "retirada": bool(it.get("retirada")),
                      "produtos": it.get("produtos") or "", "observacoes": it.get("observacoes") or "",
                      "dividido_de_linha_agrupada": vistos[n] > 1})
    return itens


# ------------------------------------------------------------------ modo offline (sem chave)

def conversar_offline(plano, msg, acoes):
    """Interpretador simples de comandos frequentes, para usar sem chave da API."""
    t = msg.lower()
    feitos = []
    m = re.search(r"(?:s[oó]|somente|apenas)\s+at[eé]\s+(?:a|o|item)?\s*(\d+)", t)
    if m:
        executar_ferramenta(plano, "filtrar", {"ate_item": int(m.group(1))}, acoes)
        feitos.append(f"considerando só até o item {m.group(1)}")
    m = re.search(r"(?:da|de|do)\s+(\d+)\s+(?:a|at[eé]|ao)\s+(\d+)\s+(?:pode\s+)?(?:ignora|ignorar|tira|remove)", t) or \
        re.search(r"(?:ignora|ignorar|tira|remove)\s+(?:da|de|do|os|as)?\s*(\d+)\s+(?:a|at[eé]|ao)\s+(\d+)", t)
    if m:
        executar_ferramenta(plano, "filtrar", {"ignorar": f"{m.group(1)}-{m.group(2)}"}, acoes)
        feitos.append(f"ignorando {m.group(1)} a {m.group(2)}")
    m = re.search(r"(?:tira|tirar|remove|remover|exclui|excluir)\s+(?:o|a|os|as)?\s*(?:bairro\s+)?([a-zà-ú][a-zà-ú ]{2,40})", t)
    if m and not re.match(r"(da|de|do)\s+\d", m.group(1)):
        nome = m.group(1).strip()
        nums = interpretar_faixas(nome)
        if not nums:
            executar_ferramenta(plano, "filtrar", {"ignorar_bairros": [nome.title()]}, acoes)
            feitos.append(f"removido o bairro {nome.title()}")
    m = re.search(r"(?:tira|remove|exclui)\s+(?:o|a)?\s*(?:item|pedido|n[uú]mero)?\s*(\d+)\b(?!\s*(?:a|at))", t)
    if m and "até" not in t:
        executar_ferramenta(plano, "filtrar", {"remover_itens": [m.group(1)]}, acoes)
        feitos.append(f"removido o item {m.group(1)}")
    k = None
    m = re.search(r"divid\w*\s+(?:por|em|entre)\s+(\d|um|dois|tr[eê]s)", t)
    if m:
        k = {"um": 1, "dois": 2, "três": 3, "tres": 3}.get(m.group(1), None) or int(m.group(1))
    if k or feitos or re.search(r"testa|compar|otimiz|roteiriz|melhor", t):
        executar_ferramenta(plano, "roteirizar", {"motoristas": k or 0}, acoes)
        b = plano.get("benchmark") or {}
        linhas = [f"Testei {b.get('combinacoes_testadas', 0)} combinações."]
        for c in b.get("comparativo") or []:
            linhas.append(f"• {c['k']} motorista(s): {c['km_total']} km, maior rota {c['maior_rota_min']} min, "
                          f"término {c['termino_ultimo']}, atrasos {c['atrasados']}{' ✅' if c['recomendada'] else ''}")
        linhas.append(b.get("explicacao", ""))
        return ("; ".join(feitos).capitalize() + ".\n" if feitos else "") + "\n".join(linhas)
    if re.search(r"pode aguardar|n[aã]o pode adiantar", t):
        m = re.search(r"(?:item|n[uú]mero)?\s*(\d+)", t)
        if m:
            executar_ferramenta(plano, "marcar_nao_adiantar", {"item": m.group(1), "valor": True}, acoes)
            return f"Item {m.group(1)} marcado como 'não pode adiantar': se chegar cedo, o motorista aguarda."
    return ("Modo simples (sem chave da IA). Entendo: 'só até a 13', 'da 18 a 22 ignora', 'tira o <bairro>', "
            "'divide por 2', 'testa outras combinações', 'item 7 não pode adiantar'. Configure GEMINI_API_KEY (grátis) ou ANTHROPIC_API_KEY "
            "para conversar livremente e ativar a memória automática.")
