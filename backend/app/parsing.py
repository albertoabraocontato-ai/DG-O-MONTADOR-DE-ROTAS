"""Leitura de romaneio (PDF / texto colado), normalização de endereços e filtros.

O leitor heurístico cobre os formatos mais comuns (um item por bloco começando
com o número do item). Para layouts muito diferentes existe a leitura por IA
(agent.extrair_itens_com_ia), que devolve a mesma estrutura.
"""
from __future__ import annotations

import io
import re
import unicodedata

# ----------------------------------------------------------------- utilidades

def sem_acento(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", s or "") if unicodedata.category(c) != "Mn")


def chave(s: str) -> str:
    """Chave canônica para comparar bairros/endereços (minúsculo, sem acento, sem pontuação)."""
    s = sem_acento(s).lower()
    s = re.sub(r"[^a-z0-9 ]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


TIPOS_LOGRADOURO = {
    r"r": "Rua", r"rua": "Rua",
    r"av": "Avenida", r"avda": "Avenida", r"avenida": "Avenida",
    r"al": "Alameda", r"alameda": "Alameda",
    r"pc": "Praça", r"pca": "Praça", r"praca": "Praça", r"praça": "Praça",
    r"tv": "Travessa", r"trav": "Travessa", r"travessa": "Travessa",
    r"rod": "Rodovia", r"rodovia": "Rodovia",
    r"estr": "Estrada", r"est": "Estrada", r"estrada": "Estrada",
    r"bc": "Beco", r"beco": "Beco",
    r"anel": "Anel",
}
ABREVIACOES = [
    (r"\bN\.?\s*Sra\.?\b", "Nossa Senhora"),
    (r"\bN\.?\s*S\.?\b(?=\s+d)", "Nossa Senhora"),
    (r"\bSta\.?\b", "Santa"),
    (r"\bSto\.?\b", "Santo"),
    (r"\bS\.\s", "São "),
    (r"\bDr\.?\b", "Doutor"),
    (r"\bProf\.?\b", "Professor"),
    (r"\bProfa\.?\b", "Professora"),
    (r"\bEng\.?\b", "Engenheiro"),
    (r"\bCel\.?\b", "Coronel"),
    (r"\bGal\.?\b", "General"),
    (r"\bPres\.?\b", "Presidente"),
    (r"\bDes\.?\b", "Desembargador"),
    (r"\bMal\.?\b", "Marechal"),
    (r"\bVer\.?\b", "Vereador"),
    (r"\bDep\.?\b", "Deputado"),
    (r"\bB\.?\s*Hte\b|\bBH\b", "Belo Horizonte"),
]
RE_LOGRADOURO_INICIO = re.compile(
    r"\b(R\.|Rua|Av\.?|Avenida|Al\.?|Alameda|Pç\.?|Pca\.?|Praça|Praca|Tv\.?|Trav\.?|Travessa|"
    r"Rod\.?|Rodovia|Estr\.?|Estrada|Beco|Anel)\s+(?=[A-ZÁÉÍÓÚÂÊÔÃÕÇ0-9]|d[aeo]s?\s)",
)
RE_COMPLEMENTO = re.compile(
    r"[,\-–\s]*\b(apto?\.?|apartamento|ap\.?|bl\.?|bloco|sala|sl\.?|loja|lj\.?|casa|cs\.?|fundos|"
    r"andar|conj\.?|conjunto|cobertura|cob\.?|torre)\s*[\w\-/]*(\s*(?:,|-)?\s*\b(bl\.?|bloco|torre|apto?\.?|sala)\s*[\w\-/]+)*",
    re.IGNORECASE,
)
RE_CEP = re.compile(r"\b(\d{2})\.?(\d{3})-?(\d{3})\b")
RE_JANELA = re.compile(
    r"(\d{1,2})\s*[:hH]\s*(\d{2})?\s*(?:h|hs|hrs)?\s*(?:às|as|a|ate|até|-|–|/)\s*(\d{1,2})\s*[:hH]\s*(\d{2})?",
)
RE_NAO_ADIANTAR = re.compile(
    r"n[aã]o\s+(pode\s+)?(adiantar|antecipar|chegar\s+antes|entregar\s+antes)|sem\s+adiantar|"
    r"n[aã]o\s+adianta|somente\s+(a\s+partir|ap[oó]s)|s[oó]\s+(a\s+partir|ap[oó]s|depois)",
    re.IGNORECASE,
)
RE_RETIRADA = re.compile(r"\b(retirada|retirar|recolh(er|imento)|coleta|devolu[cç][aã]o)\b", re.IGNORECASE)
RE_ITEM = re.compile(r"^\s*(?:item\s*|pedido\s*|n[ºo°.]?\s*)?(\d{1,3})\s*[\)\.\-–:|]?\s+(?=\S)", re.IGNORECASE)


def formatar_cep(texto: str):
    m = RE_CEP.search(texto or "")
    return f"{m.group(1)}{m.group(2)}-{m.group(3)}" if m else None


def normalizar_endereco(endereco: str, bairro: str = "", cidade: str = "Belo Horizonte", uf: str = "MG"):
    """Retorna (endereco_para_geocodificar, complemento, cep).

    - expande abreviações (R. -> Rua, Sta -> Santa ...)
    - separa complemento (apto/bloco/sala/loja) que atrapalha o geocodificador
    - extrai e formata CEP
    - acrescenta bairro/cidade/UF quando ausentes
    """
    s = (endereco or "").strip()
    cep = formatar_cep(s)
    s = RE_CEP.sub("", s).replace("CEP", "").replace("Cep", "")
    complementos = [m.group(0).strip(" ,-–") for m in RE_COMPLEMENTO.finditer(s)]
    s = RE_COMPLEMENTO.sub("", s)
    for pad, rep in ABREVIACOES:
        s = re.sub(pad, rep, s)
    # tipo de logradouro no início
    m = re.match(r"^\s*([A-Za-zçÇ]+)\.?\s+", s)
    if m and m.group(1).lower() in TIPOS_LOGRADOURO:
        s = TIPOS_LOGRADOURO[m.group(1).lower()] + " " + s[m.end():]
    # "Rua X 123" -> "Rua X, 123"
    s = re.sub(r"([A-Za-zÀ-ú\.])\s+(n[º°o]\.?\s*)?(\d{1,5})\b(?!\s*[:hH])", r"\1, \3", s, count=1)
    s = re.sub(r"\s*,\s*,+", ",", s)
    s = re.sub(r"\s+", " ", s).strip(" ,-–")
    partes = [s]
    k = chave(s)
    if bairro and chave(bairro) not in k:
        partes.append(bairro.strip())
    if cidade and chave(cidade) not in k:
        partes.append(f"{cidade} - {uf}")
    elif uf and f" {uf.lower()}" not in f" {k}":
        partes.append(uf)
    if cep:
        partes.append(cep)
    return ", ".join(p for p in partes if p), "; ".join(c for c in complementos if c), cep


def _hora(h, m):
    h = int(h)
    m = int(m or 0)
    if h > 23 or m > 59:
        return None
    return f"{h:02d}:{m:02d}"


def extrair_janela(texto: str):
    m = RE_JANELA.search(texto or "")
    if not m:
        return None, None
    ini, fim = _hora(m.group(1), m.group(2)), _hora(m.group(3), m.group(4))
    if ini and fim and ini < fim:
        return ini, fim
    return None, None


def separar_enderecos(texto: str):
    """Detecta 2+ logradouros na mesma linha/item e devolve cada um separado."""
    pos = [m.start() for m in RE_LOGRADOURO_INICIO.finditer(texto or "")]
    if len(pos) <= 1:
        return [texto.strip()] if texto and texto.strip() else []
    partes = []
    for i, p in enumerate(pos):
        fim = pos[i + 1] if i + 1 < len(pos) else len(texto)
        trecho = texto[p:fim].strip(" ,;/|-–e")
        trecho = re.sub(r"\s+(e|E|\+|/)$", "", trecho).strip()
        if trecho:
            partes.append(trecho)
    return partes


# ----------------------------------------------------------------- leitura

def texto_do_pdf(conteudo: bytes) -> str:
    from pypdf import PdfReader

    leitor = PdfReader(io.BytesIO(conteudo))
    paginas = []
    for p in leitor.pages:
        try:
            paginas.append(p.extract_text(extraction_mode="layout") or "")
        except TypeError:
            paginas.append(p.extract_text() or "")
    return "\n".join(paginas)


def _blocos_por_item(texto: str):
    blocos, atual = [], None
    for linha in texto.splitlines():
        if not linha.strip():
            continue
        m = RE_ITEM.match(linha)
        # só considera início de item se a linha tiver cara de pedido (logradouro, horário ou CEP)
        if m and (RE_LOGRADOURO_INICIO.search(linha) or RE_JANELA.search(linha) or RE_CEP.search(linha)
                  or (atual is None) or len(linha) > 25):
            if atual:
                blocos.append(atual)
            atual = {"numero": int(m.group(1)), "linhas": [linha[m.end():].strip()]}
        elif atual:
            atual["linhas"].append(linha.strip())
    if atual:
        blocos.append(atual)
    return blocos


CIDADES_RMBH = ["Belo Horizonte", "Contagem", "Ribeirão das Neves", "Neves", "Betim", "Sabará", "Santa Luzia",
                "Nova Lima", "Vespasiano", "Lagoa Santa", "Ibirité", "Brumadinho"]


def _extrair_bairro(texto: str, endereco: str):
    m = re.search(r"\b(?:bairro|b\.)\s*[:\-]?\s*([A-Za-zÀ-ú0-9 ]{3,40})", texto, re.IGNORECASE)
    if m:
        return m.group(1).strip(" ,-")
    limpo = RE_COMPLEMENTO.sub("", RE_CEP.sub("", endereco))
    # padrão "Rua X, 123 - Bairro - Cidade" / "Rua X, 123, Bairro" / "Rua X 123 Bairro"
    m = re.search(r"\d+\s*(?:[,\-–]\s*)?([A-Za-zÀ-ú][A-Za-zÀ-ú ]{2,40}?)\s*(?:[,\-–/]|$)", limpo)
    if m:
        b = m.group(1).strip()
        if chave(b) not in {chave(c) for c in CIDADES_RMBH} and not re.match(r"(?i)(mg|cep)$", b):
            return b
    return ""


def _extrair_cidade(texto: str):
    # só considera cidade quando vem depois de separador (", Contagem" / "- Contagem"),
    # para não confundir com nome de rua (ex.: "Rua Sabará")
    for cidade in CIDADES_RMBH[1:]:
        if re.search(rf"[,\-–/]\s*{cidade}\b", texto, re.IGNORECASE):
            return "Ribeirão das Neves" if cidade == "Neves" else cidade
    return "Belo Horizonte"


def interpretar_texto(texto: str):
    """Converte texto do romaneio em lista de itens estruturados."""
    itens = []
    for bloco in _blocos_por_item(texto):
        corpo = " ".join(bloco["linhas"])
        janela_ini, janela_fim = extrair_janela(corpo)
        nao_adiantar = bool(RE_NAO_ADIANTAR.search(corpo))
        retirada = bool(RE_RETIRADA.search(corpo)) and not re.search(r"\bentrega\b", corpo, re.IGNORECASE)
        # endereço = do primeiro logradouro até horário/observação
        m = RE_LOGRADOURO_INICIO.search(corpo)
        trecho = corpo[m.start():] if m else corpo
        trecho = RE_JANELA.split(trecho)[0] if RE_JANELA.search(trecho) else trecho
        trecho = re.split(r"\b(obs\.?|observa[cç][aã]o|produtos?|itens?:|qtd|quantidade)\b", trecho,
                          flags=re.IGNORECASE)[0]
        enderecos = separar_enderecos(trecho) or [trecho]
        obs = ""
        mo = re.search(r"\b(?:obs\.?|observa[cç][aã]o)\s*[:\-]?\s*(.+)$", corpo, re.IGNORECASE)
        if mo:
            obs = mo.group(1).strip()
        mp = re.search(r"\bprodutos?\s*[:\-]?\s*(.+?)(?:\bobs|$)", corpo, re.IGNORECASE)
        produtos = mp.group(1).strip() if mp else ""
        for i, end in enumerate(enderecos):
            sufixo = chr(ord("a") + i) if len(enderecos) > 1 else ""
            bairro = _extrair_bairro(corpo if len(enderecos) == 1 else end, end)
            itens.append({
                "id": f"{bloco['numero']}{sufixo}",
                "numero": bloco["numero"],
                "endereco_original": end.strip(),
                "bairro": bairro,
                "cidade": _extrair_cidade(end if len(enderecos) > 1 else corpo),
                "janela_inicio": janela_ini,
                "janela_fim": janela_fim,
                "nao_adiantar": nao_adiantar,
                "retirada": retirada,
                "produtos": produtos,
                "observacoes": obs,
                "dividido_de_linha_agrupada": len(enderecos) > 1,
                "texto_bruto": corpo[:400],
            })
    return itens


def preparar_item(item: dict) -> dict:
    """Completa campos de normalização em um item (idempotente)."""
    endereco, compl, cep = normalizar_endereco(
        item.get("endereco_original") or item.get("endereco", ""), item.get("bairro", ""),
        item.get("cidade") or "Belo Horizonte",
    )
    item.setdefault("id", str(item.get("numero", "")))
    item["endereco"] = endereco
    item["complemento"] = item.get("complemento") or compl
    item["cep"] = item.get("cep") or cep
    item.setdefault("ativo", True)
    item.setdefault("motivo_exclusao", None)
    for k in ("janela_inicio", "janela_fim", "produtos", "observacoes"):
        item.setdefault(k, None if k.startswith("janela") else "")
    item.setdefault("nao_adiantar", False)
    item.setdefault("retirada", False)
    return item


# ----------------------------------------------------------------- filtros

def interpretar_faixas(expr) -> list[tuple[int, int]]:
    """'18-22, 25' -> [(18,22),(25,25)]; aceita lista de ints/strings também."""
    if expr is None:
        return []
    if isinstance(expr, (list, tuple)):
        expr = ",".join(str(e) for e in expr)
    faixas = []
    for parte in re.split(r"[,;]", str(expr)):
        nums = re.findall(r"\d+", parte)
        if len(nums) >= 2:
            a, b = int(nums[0]), int(nums[1])
            faixas.append((min(a, b), max(a, b)))
        elif len(nums) == 1:
            faixas.append((int(nums[0]), int(nums[0])))
    return faixas


def aplicar_filtros(itens, ate_item=None, ignorar=None, ignorar_bairros=None, ignorar_retiradas=True,
                    remover_ids=None):
    """Marca itens como inativos (não apaga, para poder desfazer). Retorna resumo."""
    faixas = interpretar_faixas(ignorar)
    bairros = {chave(b) for b in (ignorar_bairros or []) if b}
    remover = {str(r) for r in (remover_ids or [])}
    resumo = {"desativados": [], "ativos": 0}
    for it in itens:
        motivo = None
        n = it.get("numero")
        if ate_item and n and n > int(ate_item):
            motivo = f"após o item {ate_item}"
        elif n and any(a <= n <= b for a, b in faixas):
            motivo = "faixa ignorada"
        elif bairros and (chave(it.get("bairro", "")) in bairros or
                          any(b and b in chave(it.get("endereco", "")) for b in bairros)):
            motivo = "bairro removido"
        elif str(it.get("id")) in remover or str(n) in remover:
            motivo = "removido manualmente"
        elif ignorar_retiradas and it.get("retirada"):
            motivo = "retirada"
        if motivo:
            if it.get("ativo", True):
                resumo["desativados"].append(it["id"])
            it["ativo"] = False
            it["motivo_exclusao"] = motivo
    resumo["ativos"] = sum(1 for it in itens if it.get("ativo", True))
    return resumo
