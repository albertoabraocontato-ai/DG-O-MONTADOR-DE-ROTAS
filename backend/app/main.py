"""API HTTP (FastAPI) + serve o frontend estático.

Rodar:  uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import hmac

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool
from pydantic import BaseModel

from . import agent, config, db, memory, planner
from .parsing import interpretar_texto, preparar_item, texto_do_pdf

app = FastAPI(title="DG – Montador de Rota", version="0.1")
STATIC = Path(__file__).resolve().parent.parent / "static"
COOKIE = "dg_acesso"

PAGINA_SEM_ACESSO = """<!DOCTYPE html><html lang="pt-BR"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>DG Rotas</title></head>
<body style="font-family:system-ui;display:grid;place-items:center;height:100vh;margin:0;background:#0f172a;color:#fff">
<div style="text-align:center;padding:24px"><h2>DG Rotas</h2>
<p>Acesso restrito. Abra o <b>link de acesso</b> que a gestão enviou<br>(ele termina com <code>?chave=...</code>).</p></div></body></html>"""


def _chave_ok(valor: str | None) -> bool:
    return bool(valor) and hmac.compare_digest(valor, config.ACESSO_CHAVE)


@app.middleware("http")
async def sem_cache_do_app(request: Request, call_next):
    """Força o navegador a conferir a versão do app a cada abertura (senão fica com o JS antigo)."""
    resp = await call_next(request)
    if request.url.path == "/" or request.url.path.startswith("/static/") and not request.url.path.startswith("/static/vendor/"):
        resp.headers["Cache-Control"] = "no-cache"
    return resp


@app.middleware("http")
async def acesso_por_link(request: Request, call_next):
    """Login único sem senha: quem abre o link com ?chave=... fica liberado neste aparelho."""
    if not config.ACESSO_CHAVE or request.url.path.startswith("/static/") or request.url.path == "/saude":
        return await call_next(request)
    chave_url = request.query_params.get("chave")
    if _chave_ok(chave_url):
        resp = RedirectResponse(url=request.url.path or "/")
        resp.set_cookie(COOKIE, chave_url, max_age=365 * 24 * 3600, httponly=True, samesite="lax",
                        secure=request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https")
        return resp
    if _chave_ok(request.cookies.get(COOKIE)):
        return await call_next(request)
    if request.url.path.startswith("/api/"):
        return JSONResponse({"detail": "Acesso restrito: abra o link de acesso."}, status_code=401)
    return HTMLResponse(PAGINA_SEM_ACESSO, status_code=401)


@app.get("/saude")
def saude():
    return {"ok": True}


def _plano(pid):
    p = db.obter_plano(pid)
    if not p:
        raise HTTPException(404, "Plano não encontrado")
    return p


def _ok(fn):
    try:
        return fn()
    except ValueError as e:
        raise HTTPException(400, str(e))


# ------------------------------------------------------------------ config / planos

@app.get("/api/config")
def get_config():
    return {"turnos": config.TURNOS, "origem": planner.origem_padrao(), "ia_ativa": bool(config.provedor_ia()), "ia_provedor": config.provedor_ia(),
            "modelo": config.CLAUDE_MODEL, "roteamento": config.ROUTING_PROVIDER, "geocoder": config.GEOCODER,
            "max_minutos_rota": config.MAX_MINUTOS_ROTA, "tipos_memoria": memory.TIPOS}


@app.get("/api/planos")
def listar_planos():
    return db.listar_planos()


@app.get("/api/planos/{pid}")
def obter_plano(pid: str):
    return _plano(pid)


@app.post("/api/planos/importar")
async def importar(turno: str = Form(...), data: str | None = Form(None), texto: str | None = Form(None),
                   usar_ia: bool = Form(False), roteirizar: bool = Form(False),
                   arquivo: UploadFile | None = File(None),
                   arquivos: list[UploadFile] | None = File(None)):
    """Aceita PDF(s), foto(s)/print(s) do romaneio e/ou texto colado.
    Fotos e PDFs escaneados são lidos pela IA (visão do Claude)."""
    recebidos = []
    for f in ([arquivo] if arquivo is not None else []) + list(arquivos or []):
        if f is None or not f.filename:
            continue
        conteudo = await f.read()
        if not conteudo:
            continue
        tipo = (f.content_type or "").lower()
        nome = f.filename.lower()
        if nome.endswith(".pdf"):
            tipo = "application/pdf"
        elif nome.endswith((".jpg", ".jpeg")):
            tipo = "image/jpeg"
        elif nome.endswith(".png"):
            tipo = "image/png"
        elif nome.endswith(".webp"):
            tipo = "image/webp"
        elif nome.endswith((".heic", ".heif")):
            raise HTTPException(400, "Foto em HEIC: no iPhone, envie como JPG (Ajustes > Câmera > Formatos > "
                                     "Mais Compatível) ou tire um print da tela.")
        if tipo != "application/pdf" and not tipo.startswith("image/"):
            raise HTTPException(400, f"Tipo de arquivo não suportado: {f.filename}")
        recebidos.append((conteudo, tipo))
    # Leitura (IA) e roteirização são lentas e bloqueantes: rodam fora do loop do servidor para o
    # health check (/saude) continuar respondendo; senão o Render reinicia a instância no meio.
    def _processar():
        tem_imagem = any(t.startswith("image/") for _, t in recebidos)
        bruto = texto or ""
        for conteudo, tipo in recebidos:
            if tipo == "application/pdf":
                try:
                    bruto = texto_do_pdf(conteudo) + "\n" + bruto
                except Exception:
                    pass
        itens, metodo = [], "heuristico"
        tem_pdf = any(t == "application/pdf" for _, t in recebidos)
        # PDF de romaneio real (tabela com células em várias linhas) confunde o leitor simples:
        # com IA configurada, o PDF vai direto para ela; o leitor simples fica só de reserva.
        precisa_ia = usar_ia or tem_imagem or (tem_pdf and bool(config.provedor_ia()))
        if not precisa_ia:
            itens = interpretar_texto(bruto)
            if not itens and recebidos:
                precisa_ia = True  # PDF escaneado / layout que o leitor simples não entendeu
        if precisa_ia:
            if not config.provedor_ia():
                raise HTTPException(400, "Para ler foto, print ou PDF escaneado é preciso uma chave de IA: "
                                         "GEMINI_API_KEY (grátis) ou ANTHROPIC_API_KEY. Sem ela, cole o texto.")
            try:
                itens = agent.extrair_itens_com_ia(texto=texto, arquivos=recebidos)
                metodo = "ia"
                _completar_janelas(itens, bruto)
            except Exception as e:
                itens = [] if (usar_ia or tem_imagem) else interpretar_texto(bruto)
                if not itens:
                    raise HTTPException(502, f"Não consegui ler com a IA: {e}")
        if not itens:
            raise HTTPException(400, "Nenhum item reconhecido. Confira o arquivo ou use 'Ler com IA'.")
        plano = _ok(lambda: planner.novo_plano(turno, itens, data))
        plano["metodo_leitura"] = metodo
        db.salvar_plano(plano)
        if roteirizar:  # fluxo de um clique: já devolve as rotas prontas (benchmark 1–3 motoristas)
            plano = planner.roteirizar(plano)
        return plano

    return await run_in_threadpool(_processar)


def _completar_janelas(itens, bruto: str):
    """Rede de segurança: se a IA deixou de fora o horário, busca no texto do romaneio a linha que começa
    com o número do item e pega as duas primeiras horas (início e fim)."""
    import re
    for it in itens:
        if it.get("janela_inicio") and it.get("janela_fim"):
            continue
        m = re.search(rf"(?m)^\s*{re.escape(str(it.get('numero')))}\s+.*?(\d{{1,2}}[:h]\d{{2}}).*?(\d{{1,2}}[:h]\d{{2}})", bruto or "")
        if m:
            ini, fim = (x.replace("h", ":").zfill(5) for x in m.groups())
            it["janela_inicio"] = it.get("janela_inicio") or ini
            it["janela_fim"] = it.get("janela_fim") or fim


class NovoPlanoJSON(BaseModel):
    turno: str
    data: str | None = None
    itens: list[dict[str, Any]]


@app.post("/api/planos")
def criar_plano(body: NovoPlanoJSON):
    return _ok(lambda: planner.novo_plano(body.turno, body.itens, body.data))


class Filtros(BaseModel):
    ate_item: int | None = None
    ignorar: str | None = None
    ignorar_bairros: list[str] | None = None
    remover_ids: list[str] | None = None
    ignorar_retiradas: bool | None = None
    limpar: bool = False


@app.post("/api/planos/{pid}/filtros")
def filtros(pid: str, f: Filtros):
    p = _plano(pid)
    if f.limpar:
        p["filtros"] = {"ate_item": None, "ignorar": None, "ignorar_bairros": [], "ignorar_retiradas": True,
                        "remover_ids": []}
        planner.atualizar_filtros(p)
    else:
        dados = f.model_dump(exclude={"limpar"})
        # ate_item=0 limpa o corte
        if f.ate_item == 0:
            p["filtros"]["ate_item"] = None
            dados["ate_item"] = None
        planner.atualizar_filtros(p, **dados)
    if any(r.get("paradas") for r in p.get("rotas") or []):
        # mudou o conjunto de paradas: refaz a divisão e o benchmark (senão sobra rota com 1 parada)
        return planner.roteirizar(p)
    return planner.recalcular(p)


class Reativar(BaseModel):
    itens: list[str] | None = None
    bairros: list[str] | None = None


@app.post("/api/planos/{pid}/reativar")
def reativar(pid: str, body: Reativar):
    p = _plano(pid)
    planner.reativar(p, body.itens, body.bairros)
    return planner.recalcular(p)


class Roteirizar(BaseModel):
    motoristas: int | None = None


@app.post("/api/planos/{pid}/roteirizar")
def roteirizar(pid: str, body: Roteirizar):
    def fazer():
        plano = planner.aplicar_memorias(_plano(pid))  # memórias criadas depois do plano também valem
        return planner.roteirizar(plano, body.motoristas or None)
    return _ok(fazer)


@app.post("/api/planos/{pid}/opcao/{opcao_id}")
def escolher_opcao(pid: str, opcao_id: str):
    return _ok(lambda: planner.escolher_opcao(_plano(pid), opcao_id))


@app.post("/api/planos/{pid}/reotimizar")
def reotimizar(pid: str, body: Roteirizar):
    return _ok(lambda: planner.reotimizar_ordem(_plano(pid), body.motoristas or None))


class Mover(BaseModel):
    item: str
    para_motorista: int
    posicao: int | None = None


@app.post("/api/planos/{pid}/mover")
def mover(pid: str, body: Mover):
    return _ok(lambda: planner.mover_parada(_plano(pid), body.item, body.para_motorista, body.posicao))


class Reordenar(BaseModel):
    motorista: int
    ordem: list[str]


@app.post("/api/planos/{pid}/reordenar")
def reordenar(pid: str, body: Reordenar):
    return _ok(lambda: planner.reordenar(_plano(pid), body.motorista, body.ordem))


class Remover(BaseModel):
    itens: list[str] | None = None
    bairros: list[str] | None = None


@app.post("/api/planos/{pid}/remover")
def remover(pid: str, body: Remover):
    return _ok(lambda: planner.remover(_plano(pid), body.itens, body.bairros))


class Adicionar(BaseModel):
    endereco: str
    janela_inicio: str | None = None
    janela_fim: str | None = None
    nao_adiantar: bool = False
    motorista: int | None = None
    observacoes: str = ""


@app.post("/api/planos/{pid}/adicionar")
def adicionar(pid: str, body: Adicionar):
    return _ok(lambda: planner.adicionar_parada(_plano(pid), body.endereco, body.janela_inicio, body.janela_fim,
                                                body.nao_adiantar, body.motorista, body.observacoes))


class EditarItem(BaseModel):
    endereco: str | None = None
    bairro: str | None = None
    janela_inicio: str | None = None
    janela_fim: str | None = None
    nao_adiantar: bool | None = None
    observacoes: str | None = None
    lembrar_correcao: bool = False


@app.patch("/api/planos/{pid}/itens/{item_id}")
def editar_item(pid: str, item_id: str, body: EditarItem):
    p = _plano(pid)

    def f():
        it = planner._item(p, item_id)
        if body.endereco is not None and body.endereco != it.get("endereco_original"):
            antigo = it.get("endereco_original", "")
            it["endereco_original"] = body.endereco
            it.pop("endereco", None)
            it["complemento"] = ""
            it["cep"] = None
            it.pop("lat", None)
            it.pop("lng", None)
            if body.lembrar_correcao and antigo:
                memory.salvar("correcao_endereco", f"'{antigo}' é na verdade '{body.endereco}'",
                              {"de": antigo, "para": body.endereco}, origem="edicao")
        for k in ("bairro", "janela_inicio", "janela_fim", "nao_adiantar", "observacoes"):
            v = getattr(body, k)
            if v is not None:
                it[k] = v or None if k.startswith("janela") else v
        preparar_item(it)
        planner.geocodificar_itens(p)
        return planner.recalcular(p)
    return _ok(f)


class Coordenada(BaseModel):
    lat: float
    lng: float


@app.post("/api/planos/{pid}/itens/{item_id}/coordenada")
def coordenada(pid: str, item_id: str, body: Coordenada):
    return _ok(lambda: planner.corrigir_coordenada(_plano(pid), item_id, body.lat, body.lng))


class Origem(BaseModel):
    endereco: str | None = None
    saida: str | None = None


@app.post("/api/planos/{pid}/origem")
def origem(pid: str, body: Origem):
    p = _plano(pid)

    def f():
        if body.endereco is not None:
            planner.definir_origem(p, body.endereco or None)
        if body.saida is not None:
            p["saida_personalizada"] = body.saida or None
        return planner.recalcular(p) if p["rotas"] else db.salvar_plano(p)
    return _ok(f)


# ------------------------------------------------------------------ chat

class Chat(BaseModel):
    mensagem: str


@app.post("/api/planos/{pid}/chat")
def chat(pid: str, body: Chat):
    p = _plano(pid)
    r = agent.conversar(p, body.mensagem)
    db.salvar_plano(r["plano"])
    return r


@app.get("/api/planos/{pid}/chat")
def chat_hist(pid: str):
    return db.historico(pid, limite=100)


# ------------------------------------------------------------------ memórias

class MemoriaIn(BaseModel):
    tipo: str = "preferencia"
    conteudo: str
    dados: dict[str, Any] | None = None
    escopo: str = "global"
    ativo: bool | None = None


@app.get("/api/memorias")
def mem_listar():
    return memory.listar()


@app.post("/api/memorias")
def mem_criar(m: MemoriaIn):
    return memory.salvar(m.tipo, m.conteudo, m.dados or {}, m.escopo, origem="manual")


@app.patch("/api/memorias/{mid}")
def mem_editar(mid: str, m: MemoriaIn):
    r = memory.atualizar(mid, conteudo=m.conteudo, tipo=m.tipo, escopo=m.escopo, dados=m.dados, ativo=m.ativo)
    if not r:
        raise HTTPException(404, "Memória não encontrada")
    return r


@app.delete("/api/memorias/{mid}")
def mem_apagar(mid: str):
    memory.apagar(mid)
    return {"ok": True}


# ------------------------------------------------------------------ frontend

app.mount("/static", StaticFiles(directory=STATIC), name="static")


def _versao_static() -> str:
    """Muda sempre que app.js/styles.css mudam: o navegador baixa a versão nova sem precisar limpar cache."""
    import hashlib
    h = hashlib.md5()
    for nome in ("app.js", "styles.css"):
        h.update((STATIC / nome).read_bytes())
    return h.hexdigest()[:10]


VERSAO_STATIC = _versao_static()


@app.get("/")
def index():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    html = html.replace("/static/app.js", f"/static/app.js?v={VERSAO_STATIC}") \
               .replace("/static/styles.css", f"/static/styles.css?v={VERSAO_STATIC}")
    return HTMLResponse(html, headers={"Cache-Control": "no-cache"})
