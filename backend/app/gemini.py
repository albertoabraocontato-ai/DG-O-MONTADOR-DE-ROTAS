"""Provedor de IA alternativo: Google Gemini (API REST, tem cota gratuita no Google AI Studio).

Usado quando IA_PROVEDOR=gemini (ou auto, sem chave do Claude). Faz as mesmas duas coisas:
  - ler romaneio (PDF, foto, print) -> itens estruturados
  - chat com ferramentas (filtrar, roteirizar, mover, lembrar...) com memória
"""
from __future__ import annotations

import base64
import json
import time

import httpx

from . import config

URL = "https://generativelanguage.googleapis.com/v1beta/models/{modelo}:generateContent"


class ErroGemini(Exception):
    pass


def _post(modelo: str, corpo: dict):
    return httpx.post(URL.format(modelo=modelo), json=corpo,
                      headers={"x-goog-api-key": config.GEMINI_API_KEY}, timeout=180)


SOBRECARGA = (429, 500, 503, 504)


def _modelos() -> list[str]:
    """Modelo principal e reservas (GEMINI_MODEL_RESERVA aceita vários, separados por vírgula)."""
    lista = [config.GEMINI_MODEL] + [m.strip() for m in (config.GEMINI_MODEL_RESERVA or "").split(",")]
    vistos = []
    for m in lista:
        if m and m not in vistos:
            vistos.append(m)
    return vistos


def _tentar(modelo: str, corpo: dict, esperas=(0, 2, 5, 10)):
    """Tenta um modelo algumas vezes com espera crescente. Devolve a última resposta (ou None)."""
    r = None
    for espera in esperas:
        if espera:
            time.sleep(espera)
        try:
            r = _post(modelo, corpo)
        except httpx.HTTPError:
            continue
        if r.status_code not in SOBRECARGA:
            return r
    return r


def _erro(r):
    if r is None:
        raise ErroGemini("O Gemini não respondeu a tempo. Tente de novo em instantes.")
    if r.status_code == 429:
        raise ErroGemini("Cota gratuita do Gemini atingida no momento. Espere um minuto e tente de novo.")
    if r.status_code in SOBRECARGA:
        raise ErroGemini("O Gemini está sobrecarregado agora (erro do Google), mesmo depois de tentar os modelos "
                         "reserva. Tente de novo em instantes.")
    if r.status_code in (400, 403) and "API key" in r.text:
        raise ErroGemini("Chave do Gemini inválida. Confira GEMINI_API_KEY.")
    raise ErroGemini(f"Erro do Gemini ({r.status_code}): {r.text[:300]}")


def _chamar(corpo: dict, modelos: list[str] | None = None) -> tuple[dict, str]:
    """Chama o Gemini. Em sobrecarga (5xx) ou limite por minuto (429) tenta de novo com espera e, se continuar,
    passa para o próximo modelo da lista (modelo inexistente, 404, também pula). Devolve (resposta, modelo)."""
    r = None
    for modelo in (modelos or _modelos()):
        r = _tentar(modelo, corpo)
        if r is not None and r.status_code < 400:
            return r.json(), modelo
        if r is not None and r.status_code not in SOBRECARGA + (404,):
            break
    _erro(r)


def _partes_resposta(resp: dict):
    cands = resp.get("candidates") or []
    if not cands:
        motivo = (resp.get("promptFeedback") or {}).get("blockReason", "sem resposta")
        raise ErroGemini(f"O Gemini não respondeu ({motivo}).")
    return cands[0].get("content") or {"role": "model", "parts": []}


# ------------------------------------------------------------------ esquema de ferramentas

def _esquema(s: dict) -> dict:
    """Converte JSON Schema (formato Claude) para o subconjunto OpenAPI aceito pelo Gemini."""
    t = s.get("type")
    if t == "object" and not s.get("properties"):
        return {"type": "string", "description": (s.get("description", "") + " (objeto em JSON)").strip()}
    out = {"type": t}
    for k in ("description", "enum"):
        if k in s:
            out[k] = s[k]
    if t == "array":
        out["items"] = _esquema(s.get("items", {"type": "string"}))
    if t == "object":
        out["properties"] = {k: _esquema(v) for k, v in s["properties"].items()}
        if s.get("required"):
            out["required"] = s["required"]
    return out


def ferramentas(tools_claude: list[dict]) -> list[dict]:
    decls = []
    for t in tools_claude:
        d = {"name": t["name"], "description": t["description"]}
        if t["input_schema"].get("properties"):
            d["parameters"] = _esquema(t["input_schema"])
        decls.append(d)
    return [{"functionDeclarations": decls}]


def _normalizar_args(nome, args):
    args = dict(args or {})
    if nome == "lembrar" and isinstance(args.get("dados"), str):
        try:
            args["dados"] = json.loads(args["dados"] or "{}")
        except json.JSONDecodeError:
            args["dados"] = {}
    return args


# ------------------------------------------------------------------ chat

def _trocar_assinaturas(contents: list) -> None:
    for c in contents:
        for p in c.get("parts") or []:
            if "thoughtSignature" in p:
                p["thoughtSignature"] = "skip_thought_signature_validator"


def conversar(system: str, tools_claude: list, historico: list, mensagem: str, executar) -> str:
    """Laço de ferramentas do Gemini. executar(nome, args) -> str."""
    contents = []
    for h in historico:
        if h["texto"]:
            contents.append({"role": "model" if h["papel"] == "assistant" else "user", "parts": [{"text": h["texto"]}]})
    while contents and contents[0]["role"] != "user":
        contents.pop(0)
    contents.append({"role": "user", "parts": [{"text": mensagem}]})
    tools = ferramentas(tools_claude)
    modelos = _modelos()
    for _ in range(12):
        resp, usado = _chamar({"systemInstruction": {"parts": [{"text": system}]}, "contents": contents,
                               "tools": tools}, modelos)
        if usado != modelos[0]:
            # trocou de modelo no meio da conversa: as assinaturas de raciocínio do modelo anterior não valem
            # para o novo, então usa o valor que o Google documenta para pular essa validação
            _trocar_assinaturas(contents)
            modelos = modelos[modelos.index(usado):]
        conteudo = _partes_resposta(resp)
        partes = conteudo.get("parts") or []
        chamadas = [p["functionCall"] for p in partes if "functionCall" in p]
        textos = [p["text"] for p in partes if p.get("text") and not p.get("thought")]
        if not chamadas:
            return "\n".join(textos).strip()
        contents.append(conteudo)  # devolve exatamente o que o modelo mandou (inclui assinaturas de raciocínio)
        respostas = []
        for c in chamadas:
            try:
                saida = executar(c["name"], _normalizar_args(c["name"], c.get("args")))
            except Exception as e:  # erro volta para o modelo corrigir
                saida = f"Erro: {e}"
            respostas.append({"functionResponse": {"name": c["name"], "response": {"resultado": saida[:20000]}}})
        contents.append({"role": "user", "parts": respostas})
    return "Fiz as alterações (limite de etapas atingido)."


# ------------------------------------------------------------------ leitura de romaneio

ESQUEMA_ITENS = {
    "type": "object",
    "properties": {"itens": {"type": "array", "items": {"type": "object", "properties": {
        "numero": {"type": "integer"},
        "endereco": {"type": "string"},
        "bairro": {"type": "string"},
        "cidade": {"type": "string"},
        "janela_inicio": {"type": "string", "nullable": True},
        "janela_fim": {"type": "string", "nullable": True},
        "nao_adiantar": {"type": "boolean"},
        "retirada": {"type": "boolean"},
        "produtos": {"type": "string"},
        "observacoes": {"type": "string"},
    }, "required": ["numero", "endereco", "bairro", "cidade", "janela_inicio", "janela_fim", "nao_adiantar",
                 "retirada"]}}},
    "required": ["itens"],
}


def extrair_itens(arquivos, texto, instrucao) -> list[dict]:
    partes = []
    for dados, tipo in arquivos:
        partes.append({"inline_data": {"mime_type": tipo, "data": base64.standard_b64encode(dados).decode()}})
    if texto:
        partes.append({"text": f"<romaneio>\n{texto}\n</romaneio>"})
    partes.append({"text": instrucao})
    resp, _ = _chamar({"contents": [{"role": "user", "parts": partes}],
                       "generationConfig": {"responseMimeType": "application/json",
                                            "responseSchema": ESQUEMA_ITENS}})
    conteudo = _partes_resposta(resp)
    txt = "".join(p.get("text", "") for p in conteudo.get("parts", []) if not p.get("thought"))
    try:
        return json.loads(txt).get("itens", [])
    except json.JSONDecodeError as e:
        raise ErroGemini(f"Resposta do Gemini fora do formato esperado: {e}")
