"""Robô diário: busca a rota no sistema Fabbri (MRT), monta as rotas no DG Rotas e envia.

Fluxo:
  1. Entra no sistema (mrtsistemas.com.br/fabbri) com usuário/senha das variáveis de ambiente.
  2. Abre a tela "Rota Tarde" (ou "Rota Manhã"), filtra a data e lê a tabela de todas as páginas
     (Endereço, Entrega início, Entrega final, Produtos). Não gera PDF: a tabela já vem com as
     colunas separadas, então não existe o problema de colunas grudadas da leitura do PDF.
  3. Cria o plano no DG Rotas (POST /api/planos) e roteiriza (benchmark de 1 a 3 motoristas).
  4. Envia o resultado por WhatsApp (Whapi.Cloud) e/ou e-mail (Gmail), conforme o que estiver configurado.

Uso:  python automacao/rota_automatica.py tarde      (rota de hoje, turno 13:30)
      python automacao/rota_automatica.py manha      (rota de amanhã, turno 06:00)
      opcional: --data 2026-12-11  |  --sem-envio  (só mostra quantos itens achou)

Variáveis de ambiente (cadastre como Secrets no GitHub, nunca no código):
  MRT_USUARIO, MRT_SENHA                  login do sistema Fabbri
  DG_URL (padrão https://dg-rotas.onrender.com), DG_CHAVE (o ACESSO_CHAVE do Render)
  GMAIL_USUARIO, GMAIL_SENHA_APP, EMAIL_PARA (um ou mais, separados por vírgula)
  TELEGRAM_TOKEN, TELEGRAM_CHAT_ID (opcional)  -> Telegram (envio principal)
  WHAPI_TOKEN, WHATSAPP_DESTINOS (números separados por vírgula)  -> WhatsApp via Whapi.Cloud

Por segurança o log NÃO imprime endereços (o repositório é público e os logs também).
"""
from __future__ import annotations

import argparse
import datetime as dt
import html
import os
import re
import smtplib
import sys
import time
import urllib.parse
from email.message import EmailMessage
from zoneinfo import ZoneInfo

import httpx

BRT = ZoneInfo("America/Sao_Paulo")
MRT_BASE = "https://mrtsistemas.com.br/fabbri"
TELAS = {
    "tarde": {"app": "grid_tbl_pedido_rota", "turno": "13:30", "nome": "Rota da Tarde", "dias": 0},
    "manha": {"app": "grid_tbl_pedido_rota_manha", "turno": "06:00", "nome": "Rota da Manhã", "dias": 1},
}


def log(msg):
    print(f"[{dt.datetime.now(BRT):%H:%M:%S}] {msg}", flush=True)


def env(nome, obrigatorio=True, padrao=None):
    v = os.environ.get(nome, "").strip() or padrao
    if obrigatorio and not v:
        sys.exit(f"Falta a variável de ambiente {nome} (cadastre em GitHub > Settings > Secrets).")
    return v


# ----------------------------------------------------------------- 1 e 2: sistema Fabbri

def buscar_entregas(tela: str, data: dt.date) -> list[dict]:
    from playwright.sync_api import sync_playwright

    cfg = TELAS[tela]
    app = cfg["app"]
    with sync_playwright() as pw:
        nav = pw.chromium.launch()
        pag = nav.new_page(locale="pt-BR", timezone_id="America/Sao_Paulo")
        pag.set_default_timeout(45000)

        log("Entrando no sistema Fabbri…")
        pag.goto(f"{MRT_BASE}/sec_Login/sec_Login.php")
        pag.fill("input[name=login]", env("MRT_USUARIO"))
        pag.fill("input[name=pswd]", env("MRT_SENHA"))
        pag.get_by_text("Acessar", exact=True).first.click()
        try:
            pag.wait_for_url(re.compile(r"/menu/"), timeout=30000)
        except Exception:
            # diagnóstico sem expor credenciais: caminho da página e mensagens de erro visíveis
            caminho = urllib.parse.urlparse(pag.url).path
            avisos = pag.evaluate("""() => [...document.querySelectorAll(
                '.scFormErrorMessage, .scErrorMessage, #id_message_display, .scFormErrorTitle, [id*=erro], [class*=Error]')]
                .map(e => e.innerText.trim()).filter(Boolean).slice(0, 5)""")
            log(f"Depois do login a página ficou em {caminho}; avisos: {avisos or 'nenhum'}")
            if "/menu/" not in caminho:
                pag.goto(f"{MRT_BASE}/menu/menu.php")
                if "sec_Login" in pag.url:
                    raise SystemExit("Login no sistema Fabbri falhou (usuário/senha errados ou tela mudou).")
                log("Menu acessível mesmo assim; seguindo.")

        log(f"Abrindo a tela {cfg['nome']} para {data:%d/%m/%Y}…")
        pag.goto(f"{MRT_BASE}/{app}/{app}.php")
        pag.fill("input[name=dt_entrega_dia]", f"{data.day:02d}")
        pag.fill("input[name=dt_entrega_mes]", f"{data.month:02d}")
        pag.fill("input[name=dt_entrega_ano]", str(data.year))
        pag.click("#sc_b_pesq_bot")
        pag.wait_for_timeout(4000)

        grade = pag.frame(name=f"nm_iframe_{app}") or pag.main_frame
        linhas = []
        for pagina in range(1, 30):
            grade.wait_for_load_state()
            lidas = grade.evaluate(
                """() => [...document.querySelectorAll('[id^=id_sc_field_endereco_]')].map(e => {
                    const n = e.id.replace('id_sc_field_endereco_', '');
                    const t = id => (document.getElementById(id + n) || {}).innerText || '';
                    return {endereco: e.innerText.trim(), ini: t('id_sc_field_horario_entrega_').trim(),
                            fim: t('id_sc_field_horario_entrega_final_').trim(),
                            produtos: t('id_sc_field_box_').trim().replace(/\\s*\\n\\s*/g, ' / ')};
                })"""
            )
            linhas.extend(lidas)
            avancar = grade.query_selector("#forward_top")
            if not lidas or not avancar or "disabled" in (avancar.get_attribute("class") or ""):
                break
            avancar.click()
            pag.wait_for_timeout(3000)
            grade = pag.frame(name=f"nm_iframe_{app}") or pag.main_frame
        nav.close()
    log(f"{len(linhas)} entregas lidas na tela {cfg['nome']}.")
    return linhas


def montar_itens(linhas: list[dict]):
    itens, sem_endereco = [], []
    for i, l in enumerate(linhas, start=1):
        hora = lambda h: h if re.fullmatch(r"\d{1,2}:\d{2}", h or "") else None
        if not l["endereco"]:
            sem_endereco.append({"numero": i, **l})
            continue
        itens.append({
            "id": str(i), "numero": i, "endereco_original": l["endereco"],
            "janela_inicio": hora(l["ini"]), "janela_fim": hora(l["fim"]),
            "produtos": l["produtos"],
            "retirada": bool(re.search(r"\bretira(da|r)\b", l["endereco"], re.IGNORECASE)),
        })
    return itens, sem_endereco


# ----------------------------------------------------------------- 3: DG Rotas

def roteirizar(tela: str, data: dt.date, itens: list[dict]) -> dict:
    base = env("DG_URL", False, "https://dg-rotas.onrender.com").rstrip("/")
    chave = env("DG_CHAVE", False)
    params = {"chave": chave} if chave else {}
    with httpx.Client(timeout=180, follow_redirects=True) as c:
        log("Acordando o DG Rotas (Render grátis pode levar ~1 min)…")
        for _ in range(10):
            try:
                if c.get(f"{base}/saude").status_code == 200:
                    break
            except httpx.HTTPError:
                pass
            time.sleep(15)
        r = c.post(f"{base}/api/planos", params=params,
                   json={"turno": TELAS[tela]["turno"], "data": data.isoformat(), "itens": itens})
        r.raise_for_status()
        plano = r.json()
        log("Plano criado. Roteirizando…")
        r = c.post(f"{base}/api/planos/{plano['id']}/roteirizar", params=params, json={})
        r.raise_for_status()
        plano = r.json()
    plano["_url_app"] = base + "/" + (f"?chave={urllib.parse.quote(chave)}" if chave else "")
    return plano


# ----------------------------------------------------------------- 4: mensagem e envio

def _resumo_local(por_id, paradas):
    """Mesmo formato do app ("Bairro 14h às 16h"), caso o servidor ainda não mande o resumo."""
    try:
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "backend"))
        from app import resumo
        return resumo.resumo_rota(por_id, paradas)
    except Exception as e:
        log(f"Resumo local indisponível: {e}")
        return []


def montar_mensagem(tela, data, plano, sem_endereco):
    cfg = TELAS[tela]
    por_id = {it["id"]: it for it in plano["itens"]}
    t = plano.get("totais") or {}
    txt = [f"*{cfg['nome']} – {data:%d/%m/%Y}*",
           f"{t.get('motoristas', 0)} motorista(s) · {t.get('km', 0)} km no total · "
           f"último término {t.get('termino_ultimo') or '--'}"
           + (f" · ⚠️ {t['atrasados']} entrega(s) com atraso previsto" if t.get("atrasados") else "")]
    b = plano.get("benchmark") or {}
    if b.get("explicacao"):
        txt.append(b["explicacao"])
    # visão rápida: bairro + horário, um embaixo do outro
    for r in plano.get("rotas", []):
        linhas = r.get("resumo") or _resumo_local(por_id, r.get("paradas", []))
        if linhas:
            txt.append("")
            txt.append(f"*Ordem de entrega – Motorista {r['motorista']}*")
            txt.extend(linhas)
    txt.append("")
    txt.append("*Detalhes e mapas*")
    for r in plano.get("rotas", []):
        m = r.get("metricas", {})
        txt.append("")
        txt.append(f"*Motorista {r['motorista']}* – {m.get('paradas')} paradas, {m.get('km')} km, "
                   f"saída {m.get('saida')}, término {m.get('termino')}")
        for n, pid in enumerate(r["paradas"], start=1):
            it = por_id.get(pid, {})
            jan = f" ({it.get('janela_inicio') or '--'}–{it.get('janela_fim') or '--'})" \
                if it.get("janela_inicio") or it.get("janela_fim") else ""
            eta = (r.get("etas") or {}).get(pid)
            eta = eta.get("inicio_atendimento") or eta.get("chegada") if isinstance(eta, dict) else eta
            eta = f"~{eta} " if eta else ""
            txt.append(f"{n}. {eta}{it.get('endereco_original') or it.get('endereco')}{jan}")
        for lk in r.get("links", []):
            txt.append(f"Mapa parte {lk['parte']} (paradas {lk['de']}–{lk['ate']}): {lk['url']}")
    fora = [it for it in plano["itens"] if not it.get("ativo", True) or it.get("lat") is None]
    if fora or sem_endereco or plano.get("pendentes"):
        txt.append("")
        txt.append("*Conferir manualmente:*")
        for s in sem_endereco:
            txt.append(f"- Pedido sem endereço no sistema ({s['ini']}–{s['fim']}, {s['produtos'] or 'sem produto'})")
        for it in fora:
            motivo = it.get("motivo_exclusao") or "endereço não localizado no mapa"
            txt.append(f"- {it.get('endereco_original') or it.get('endereco')}: {motivo}")
    txt.append("")
    txt.append(f"Ajustar no app: {plano['_url_app']}")
    return "\n".join(txt)


def enviar_email(assunto, texto):
    usuario, senha = env("GMAIL_USUARIO", False), env("GMAIL_SENHA_APP", False)
    para = env("EMAIL_PARA", False, usuario)
    if not (usuario and senha):
        log("E-mail não configurado (GMAIL_USUARIO/GMAIL_SENHA_APP); pulando.")
        return False
    msg = EmailMessage()
    msg["Subject"], msg["From"], msg["To"] = assunto, usuario, para
    msg.set_content(texto.replace("*", ""))
    corpo = html.escape(texto)
    corpo = re.sub(r"\*(.+?)\*", r"<b>\1</b>", corpo)
    corpo = re.sub(r"(https://\S+)", r'<a href="\1">abrir</a>', corpo)
    msg.add_alternative(f"<div style='font-family:sans-serif;font-size:14px'>{corpo.replace(chr(10), '<br>')}</div>",
                        subtype="html")
    with smtplib.SMTP_SSL("smtp.gmail.com", 465) as s:
        s.login(usuario, senha)
        s.send_message(msg)
    log("E-mail enviado.")
    return True


def _dividir(texto, limite=3500):
    blocos, atual = [], ""
    for parte in texto.split("\n\n"):
        if len(atual) + len(parte) > limite and atual:
            blocos.append(atual)
            atual = ""
        atual += ("\n\n" if atual else "") + parte
    blocos.append(atual)
    return blocos


def _numero(n):
    d = re.sub(r"\D", "", n)
    return d if d.startswith("55") and len(d) >= 12 else "55" + d


def enviar_whatsapp(texto):
    """WhatsApp via Whapi.Cloud (plano Sandbox grátis: até 5 conversas/mês, 150 mensagens/dia).
    WHAPI_TOKEN = token do canal; WHATSAPP_DESTINOS = números separados por vírgula (com DDD)."""
    token = env("WHAPI_TOKEN", False)
    destinos = [_numero(n) for n in (env("WHATSAPP_DESTINOS", False) or "").split(",") if n.strip()]
    if not (token and destinos):
        log("WhatsApp não configurado (WHAPI_TOKEN/WHATSAPP_DESTINOS); pulando.")
        return False
    blocos = _dividir(texto)
    falhas = 0
    with httpx.Client(timeout=60, headers={"Authorization": f"Bearer {token}"}) as c:
        for i, dest in enumerate(destinos, start=1):
            for bl in blocos:
                r = c.post("https://gate.whapi.cloud/messages/text", json={"to": dest, "body": bl})
                if r.status_code >= 300:
                    falhas += 1
                    log(f"WhatsApp: falha no destino {i} (HTTP {r.status_code}).")
                time.sleep(2)
    log(f"WhatsApp: {len(blocos)} mensagem(ns) para {len(destinos)} número(s), {falhas} falha(s).")
    if falhas == len(destinos) * len(blocos):
        sys.exit("Nenhuma mensagem de WhatsApp foi aceita.")
    return True


def _telegram_html(texto):
    t = html.escape(texto, quote=False)
    return re.sub(r"\*(.+?)\*", r"<b>\1</b>", t)


def enviar_telegram(texto):
    """Telegram (grátis, oficial). TELEGRAM_TOKEN = token do bot (BotFather).
    TELEGRAM_CHAT_ID = id do grupo; se faltar, o robô procura os grupos em que o bot foi adicionado."""
    token = env("TELEGRAM_TOKEN", False)
    if not token:
        log("Telegram não configurado (TELEGRAM_TOKEN); pulando.")
        return False
    api = f"https://api.telegram.org/bot{token}"
    chats = [c.strip() for c in (env("TELEGRAM_CHAT_ID", False) or "").split(",") if c.strip()]
    with httpx.Client(timeout=60) as c:
        if not chats:
            resp = c.get(f"{api}/getUpdates", params={"allowed_updates": '["message","my_chat_member","channel_post"]'}).json()
            if not resp.get("ok"):
                log(f"Telegram getUpdates: {resp.get('description')}")
                if "webhook" in str(resp.get("description", "")).lower():
                    c.get(f"{api}/deleteWebhook")
                    resp = c.get(f"{api}/getUpdates").json()
            upd = resp.get("result", [])
            tipos = sorted({((u.get("message") or u.get("my_chat_member") or u.get("channel_post") or {}).get("chat") or {}).get("type", "?") for u in upd})
            log(f"Telegram: {len(upd)} atualização(ões) recebida(s), tipos de conversa: {tipos or 'nenhum'}")
            achados = {}
            for u in upd:
                for k in ("message", "my_chat_member", "channel_post"):
                    ch = (u.get(k) or {}).get("chat")
                    if ch and ch.get("type") in ("group", "supergroup"):
                        achados[str(ch["id"])] = ch.get("title")
            chats = list(achados)
            for cid, nome in achados.items():
                log(f"Grupo do Telegram encontrado: '{nome}' -> TELEGRAM_CHAT_ID={cid}")
            if not chats:
                log("Nenhum grupo encontrado: adicione o bot ao grupo e mande uma mensagem lá.")
                return False
        ok = 0
        for cid in chats:
            for bl in _dividir(texto, 3800):
                r = c.post(f"{api}/sendMessage", json={"chat_id": cid, "text": _telegram_html(bl),
                                                       "parse_mode": "HTML", "disable_web_page_preview": True})
                if r.status_code == 200:
                    ok += 1
                else:
                    log(f"Telegram respondeu {r.status_code}: {r.json().get('description')}")
    log(f"Telegram: {ok} mensagem(ns) enviada(s).")
    return ok > 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("tela", choices=list(TELAS))
    ap.add_argument("--data", help="AAAA-MM-DD (padrão: hoje para tarde, amanhã para manhã)")
    ap.add_argument("--sem-envio", action="store_true")
    a = ap.parse_args()
    data = dt.date.fromisoformat(a.data) if a.data else \
        dt.datetime.now(BRT).date() + dt.timedelta(days=TELAS[a.tela]["dias"])

    linhas = buscar_entregas(a.tela, data)
    titulo = f"{TELAS[a.tela]['nome']} – {data:%d/%m/%Y}"
    if not linhas:
        texto = f"*{titulo}*\nNenhuma entrega encontrada no sistema para essa data."
    else:
        itens, sem_endereco = montar_itens(linhas)
        if a.sem_envio:
            log(f"Teste: {len(itens)} com endereço, {len(sem_endereco)} sem endereço. Nada enviado.")
            return
        plano = roteirizar(a.tela, data, itens)
        em_rota = sum(len(r["paradas"]) for r in plano.get("rotas", []))
        log(f"Roteirizado: {em_rota} entrega(s) em {len(plano.get('rotas', []))} motorista(s), "
            f"{len(itens) - em_rota + len(sem_endereco)} para conferir; matriz: {plano.get('fonte_matriz')}.")
        texto = montar_mensagem(a.tela, data, plano, sem_endereco)
    if a.sem_envio:
        return
    ok_tg = enviar_telegram(texto)
    ok_wpp = enviar_whatsapp(texto)
    ok_email = enviar_email(f"🚚 {titulo}", texto)
    if not (ok_tg or ok_email or ok_wpp):
        sys.exit("Nenhum canal de envio configurado.")


if __name__ == "__main__":
    main()
