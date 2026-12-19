/* DG – Montador de Rota: frontend (vanilla JS, mobile-first) */
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

const estado = { config: null, plano: null, turno: "06:00", mapa: null, camadas: null };

// ------------------------------------------------------------------ API
async function api(metodo, url, corpo, ehForm = false) {
  const opt = { method: metodo, headers: {} };
  if (corpo !== undefined) {
    if (ehForm) opt.body = corpo;
    else { opt.body = JSON.stringify(corpo); opt.headers["Content-Type"] = "application/json"; }
  }
  const r = await fetch(url, opt);
  const dados = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(dados.detail || `Erro ${r.status}`);
  return dados;
}
function toast(msg, ms = 3000) { const t = $("#toast"); t.textContent = msg; t.hidden = false; clearTimeout(t._x); t._x = setTimeout(() => (t.hidden = true), ms); }
async function comCarregando(txt, fn) {
  $("#carregandoTxt").textContent = txt; $("#carregando").hidden = false;
  try { return await fn(); } catch (e) { toast("⚠️ " + e.message, 5000); } finally { $("#carregando").hidden = true; }
}
async function acaoPlano(url, corpo, txt = "Recalculando…") {
  if (!estado.plano) return toast("Importe um romaneio primeiro.");
  const p = await comCarregando(txt, () => api("POST", `/api/planos/${estado.plano.id}${url}`, corpo ?? {}));
  if (p) setPlano(p);
  return p;
}

// ------------------------------------------------------------------ navegação
function irPara(aba) {
  $$(".abas button").forEach((b) => b.classList.toggle("ativa", b.dataset.aba === aba));
  $$(".painel").forEach((p) => p.classList.toggle("ativa", p.id === "aba-" + aba));
  document.body.classList.toggle("ver-entrada", aba === "entrada");
  document.body.classList.toggle("ver-memoria", aba === "memoria");
  if (aba === "mapa" || window.innerWidth >= 1100) setTimeout(() => { iniciarMapa(); estado.mapa.invalidateSize(); desenharMapa(); }, 50);
  if (aba === "memoria") carregarMemorias();
}

// ------------------------------------------------------------------ init
async function init() {
  estado.config = await api("GET", "/api/config");
  const turnos = estado.config.turnos;
  $("#turnos").innerHTML = Object.entries(turnos).map(([h, n]) => `<button data-t="${h}" title="${esc(n)}">${h}</button>`).join("")
    + `<button class="desk" data-d="entrada">📥 Entrada</button><button class="desk" data-d="rotas">🚚 Rotas</button><button class="desk" data-d="memoria">🧠 Memória</button>`;
  $("#turnoImport").innerHTML = Object.entries(turnos).map(([h, n]) => `<option value="${h}">${h} – ${esc(n)}</option>`).join("");
  $("#tipoMemoria").innerHTML = estado.config.tipos_memoria.map((t) => `<option>${t}</option>`).join("");
  $("#dataImport").value = new Date().toISOString().slice(0, 10);
  const h = new Date().getHours() * 60 + new Date().getMinutes();
  selecionarTurno(h < 12 * 60 ? "06:00" : h < 16 * 60 ? "13:30" : "16:30");

  $("#turnos").addEventListener("click", (e) => {
    const b = e.target.closest("button"); if (!b) return;
    if (b.dataset.d) return irPara(b.dataset.d);
    selecionarTurno(b.dataset.t);
  });
  $("#abas").addEventListener("click", (e) => { const b = e.target.closest("button"); if (b) irPara(b.dataset.aba); });
  $("#seletorPlano").addEventListener("change", async (e) => { if (e.target.value) setPlano(await api("GET", `/api/planos/${e.target.value}`)); });

  $("#formImportar").addEventListener("submit", importar);
  $("#btnAplicarFiltros").onclick = aplicarFiltros;
  $("#btnLimparFiltros").onclick = () => acaoPlano("/filtros", { limpar: true });
  $("#btnRoteirizar1").onclick = () => roteirizar(0).then(() => irPara("rotas"));
  $$("[data-k]").forEach((b) => (b.onclick = () => roteirizar(+b.dataset.k)));
  $("#btnReotimizar").onclick = () => acaoPlano("/reotimizar", {}, "Reotimizando ordem…");
  $("#formAdicionar").addEventListener("submit", adicionarPonto);
  $("#btnOrigem").onclick = () => acaoPlano("/origem", { endereco: $("#inpOrigem").value });
  $("#btnOrigemPadrao").onclick = () => acaoPlano("/origem", { endereco: "" });
  $("#formChat").addEventListener("submit", enviarChat);
  $("#formMemoria").addEventListener("submit", salvarMemoria);
  $("#sugestoes").innerHTML = ["Testa outras combinações e vê se é a melhor", "Faz só até a 13 e divide por 2", "Da 18 a 22 pode ignorar",
    "Tira o Santo Agostinho", "Esse que não pode adiantar pode aguardar", "Mostra o comparativo"].map((s) => `<button>${s}</button>`).join("");
  $("#sugestoes").addEventListener("click", (e) => { if (e.target.tagName === "BUTTON") { $("#inpChat").value = e.target.textContent; $("#inpChat").focus(); } });

  await carregarPlanos();
  irPara(window.innerWidth >= 1100 ? "rotas" : "entrada");
}

function selecionarTurno(t) {
  estado.turno = t;
  $$("#turnos button[data-t]").forEach((b) => b.classList.toggle("ativo", b.dataset.t === t));
  $("#turnoImport").value = t;
  carregarPlanos(true);
}

async function carregarPlanos(abrirDoTurno = false) {
  const lista = await api("GET", "/api/planos");
  $("#seletorPlano").innerHTML = `<option value="">Planos…</option>` + lista.map((p) => `<option value="${p.id}">${p.data.slice(5)} ${p.turno}</option>`).join("");
  if (abrirDoTurno) {
    const hoje = new Date().toISOString().slice(0, 10);
    const p = lista.find((x) => x.turno === estado.turno && x.data === hoje);
    if (p && (!estado.plano || estado.plano.id !== p.id)) setPlano(await api("GET", `/api/planos/${p.id}`));
    else if (!p) { estado.plano = null; render(); }
  }
}

// ------------------------------------------------------------------ importação e filtros
async function importar(e) {
  e.preventDefault();
  const fd = new FormData(e.target);
  fd.set("usar_ia", $("#usarIa").checked ? "true" : "false");
  fd.set("roteirizar", $("#autoRotas").checked ? "true" : "false");
  const arqs = fd.getAll("arquivos").filter((f) => f && f.size);
  fd.delete("arquivos"); arqs.forEach((f) => fd.append("arquivos", f));
  if (!arqs.length && !fd.get("texto")) return toast("Envie PDF/foto ou cole a lista.");
  const auto = $("#autoRotas").checked;
  const p = await comCarregando(auto ? "Lendo romaneio e testando as melhores rotas…" : "Lendo romaneio…", () => api("POST", "/api/planos/importar", fd, true));
  if (!p) return;
  setPlano(p); carregarPlanos();
  const ativos = p.itens.filter((i) => i.ativo).length;
  if (auto && p.rotas?.length) { irPara("rotas"); toast(`${ativos} entregas lidas · ${p.rotas.length} motorista(s) · confira os itens na aba Entrada`, 5000); }
  else toast(`${p.itens.length} itens lidos. Confira e roteirize.`);
}
function selecionarTurnoSemRecarregar(t) { estado.turno = t; $$("#turnos button[data-t]").forEach((b) => b.classList.toggle("ativo", b.dataset.t === t)); }

function aplicarFiltros() {
  const bairros = $("#fBairros").value.split(",").map((s) => s.trim()).filter(Boolean);
  acaoPlano("/filtros", { ate_item: $("#fAte").value ? +$("#fAte").value : 0, ignorar: $("#fIgnorar").value || null,
    ignorar_bairros: bairros, ignorar_retiradas: $("#fRetiradas").checked }, "Aplicando filtros…");
}
async function roteirizar(k) {
  return acaoPlano("/roteirizar", { motoristas: k || null }, k ? `Testando ordens para ${k} motorista(s)…` : "Testando divisões e ordens (1–3 motoristas)…");
}
function adicionarPonto(e) {
  e.preventDefault();
  const f = Object.fromEntries(new FormData(e.target));
  acaoPlano("/adicionar", { endereco: f.endereco, janela_inicio: f.janela_inicio || null, janela_fim: f.janela_fim || null, nao_adiantar: !!f.nao_adiantar })
    .then((p) => p && e.target.reset());
}

// ------------------------------------------------------------------ render
function setPlano(p) { estado.plano = p; if (p) selecionarTurnoSemRecarregar(p.turno); render(); }
const curto = (e) => String(e || "").replace(/,?\s*Belo Horizonte\s*-\s*MG/i, "").replace(/,\s*\d{5}-\d{3}$/, "");

function render() {
  const p = estado.plano;
  $("#cardFiltros").hidden = $("#cardItens").hidden = !p;
  $("#resumoTopo").hidden = !p;
  if (!p) { $("#inpOrigem").value = estado.config.origem.endereco; $("#rotas").innerHTML = ""; $("#benchmark").innerHTML = `<p class="dica">Nenhum plano para o turno ${estado.turno} hoje. Importe um romaneio na aba Entrada.</p>`; $("#mensagens").innerHTML = ""; desenharMapa(); return; }
  renderResumo(p); renderItens(p); renderBenchmark(p); renderRotas(p); desenharMapa(); carregarChat();
  $("#inpOrigem").value = p.origem.endereco;
  const f = p.filtros;
  $("#fAte").value = f.ate_item || ""; $("#fIgnorar").value = f.ignorar || ""; $("#fBairros").value = (f.ignorar_bairros || []).join(", "); $("#fRetiradas").checked = f.ignorar_retiradas;
}

function renderResumo(p) {
  const t = p.totais || {};
  const ativos = p.itens.filter((i) => i.ativo).length;
  $("#resumoTopo").innerHTML = [
    ["Turno", p.turno], ["Paradas", ativos], ["Motoristas", t.motoristas ?? "–"], ["Km total", t.km ?? "–"],
    ["Término", t.termino_ultimo ?? "–"], ["Atrasos", t.atrasados ?? "–"],
  ].map(([k, v]) => `<div class="kpi">${k}<b>${esc(v)}</b></div>`).join("")
    + (p.memorias_aplicadas?.length ? `<div class="kpi">🧠 Memórias<b>${p.memorias_aplicadas.length}</b></div>` : "")
    + (p.fonte_matriz === "haversine" ? `<div class="kpi" title="Sem serviço de rotas: distâncias estimadas">⚠️ km<b>estimado</b></div>` : "");
}

function renderItens(p) {
  const ativos = p.itens.filter((i) => i.ativo).length;
  $("#contItens").textContent = `${ativos} ativos de ${p.itens.length}`;
  $("#listaItens").innerHTML = (p.avisos || []).map((a) => `<p class="tag alerta">${esc(a)}</p>`).join("") + p.itens.map((i) => `
    <div class="it ${i.ativo ? "" : "off"}">
      <div class="num">#${esc(i.id)}</div>
      <div class="end">${esc(i.endereco)}
        <small>${esc(i.bairro || "")}${i.complemento ? " · " + esc(i.complemento) : ""}${i.observacoes ? " · " + esc(i.observacoes) : ""}</small>
        ${i.janela_inicio || i.janela_fim ? `<span class="tag azul">${i.janela_inicio || "--"}–${i.janela_fim || "--"}</span>` : ""}
        ${i.nao_adiantar ? `<span class="tag alerta">não adiantar · pode aguardar</span>` : ""}
        ${i.retirada ? `<span class="tag">retirada</span>` : ""}
        ${i.dividido_de_linha_agrupada ? `<span class="tag azul">separado de linha agrupada</span>` : ""}
        ${i.eixo ? `<span class="tag ok">eixo ${esc(i.eixo)}</span>` : ""}
        ${i.ativo && i.lat == null ? `<span class="tag erro">sem coordenada</span>` : ""}
        ${i.geo_precisao && i.geo_precisao !== "exato" ? `<span class="tag alerta">local ${esc(i.geo_precisao)}</span>` : ""}
        ${!i.ativo ? `<span class="tag erro">fora: ${esc(i.motivo_exclusao)}</span>` : ""}
      </div>
      <div class="acoes">
        <button class="btn mini" onclick="editarItem('${esc(i.id)}')">✏️</button>
        ${i.ativo ? `<button class="btn mini" onclick="removerItem('${esc(i.id)}')">✕</button>` : `<button class="btn mini" onclick="reativarItem('${esc(i.id)}')">↺</button>`}
      </div>
    </div>`).join("");
}

function renderBenchmark(p) {
  const b = p.benchmark;
  if (!b) { $("#benchmark").innerHTML = `<p class="dica">Clique em “Testar opções” para comparar 1, 2 e 3 motoristas.</p>`; return; }
  const linhas = b.comparativo.map((c) => `<tr class="${c.recomendada ? "rec" : ""}"><td>${c.k} ${c.recomendada ? "✅" : ""}</td><td>${c.km_total}</td><td>${c.maior_rota_min} min</td><td>${c.termino_ultimo}</td><td>${c.atrasados}</td><td><button class="btn mini" onclick="escolherOpcao('${c.id}')">usar</button></td></tr>`).join("");
  const outras = b.opcoes.map((o) => `<div class="opcao"><span>${o.id === b.escolhida ? "▶ " : ""}<b>${o.k} mot.</b> · ${esc(o.metodo_divisao)} · ${o.resumo.km_total} km · maior ${o.resumo.maior_rota_min} min · atrasos ${o.resumo.atrasados}</span><button class="btn mini" onclick="escolherOpcao('${o.id}')">aplicar</button></div>`).join("");
  $("#benchmark").innerHTML = `
    <table class="cmp"><thead><tr><th>Mot.</th><th>Km</th><th>Maior rota</th><th>Término</th><th>Atrasos</th><th></th></tr></thead><tbody>${linhas}</tbody></table>
    <div class="explica">🧪 ${b.combinacoes_testadas} divisões testadas (cada uma com várias ordens + 2-opt/or-opt).<br>${esc(b.explicacao)}</div>
    <details><summary>Ver todas as opções testadas</summary>${outras}</details>`;
}

function textoCompartilhar(p, r) {
  const por = Object.fromEntries(p.itens.map((i) => [i.id, i]));
  const m = r.metricas;
  let t = `🚚 Motorista ${r.motorista} – ${p.data} – saída ${m.saida}\n${m.paradas} paradas · ${m.km} km · ~${m.total_min} min · término ${m.termino}\n\n`;
  r.paradas.forEach((id, k) => { const i = por[id], e = r.etas[id];
    t += `${k + 1}. #${id} ${i.endereco}${i.complemento ? " (" + i.complemento + ")" : ""} – chega ${e.chegada}${i.janela_fim ? ` [janela ${i.janela_inicio || "--"}–${i.janela_fim}]` : ""}${e.espera_min ? ` ⏳ aguardar ${e.espera_min} min` : ""}\n`; });
  t += "\n" + r.links.map((l) => `🗺️ Parte ${l.parte} (${l.de}–${l.ate}): ${l.url}`).join("\n");
  return t;
}

function renderRotas(p) {
  const por = Object.fromEntries(p.itens.map((i) => [i.id, i]));
  const n = p.rotas.length;
  $("#rotas").innerHTML = p.rotas.map((r, ri) => {
    const m = r.metricas || {};
    const paradas = r.paradas.map((id, k) => {
      const i = por[id], e = (r.etas || {})[id] || {};
      const jan = i.janela_inicio || i.janela_fim ? `<span class="tag azul">${i.janela_inicio || "--"}–${i.janela_fim || "--"}</span>` : "";
      const espera = e.espera_min ? `<span class="tag alerta">chega ${e.chegada}, aguarda ${e.espera_min} min</span>` : (i.nao_adiantar ? `<span class="tag alerta">não adiantar</span>` : "");
      const atraso = e.atraso_min ? `<span class="tag erro">atraso ${e.atraso_min} min</span>` : "";
      const opts = Array.from({ length: Math.max(n, 1) + 1 }, (_, x) => x + 1).filter((x) => x !== r.motorista).map((x) => `<option value="${x}">→ M${x}${x > n ? " (novo)" : ""}</option>`).join("");
      return `<div class="parada" draggable="true" data-id="${esc(id)}" data-m="${r.motorista}">
        <div class="pos">${k + 1}</div>
        <div class="info"><div class="e"><b>#${esc(id)}</b> ${esc(curto(i.endereco))}</div><small>${esc(i.bairro || "")}${i.complemento ? " · " + esc(i.complemento) : ""}</small><div>${jan}${espera}${atraso}</div></div>
        <div class="hora">${e.inicio_atendimento || ""}</div>
        <div class="ctl">
          <button class="btn mini" onclick="subir(${r.motorista},'${esc(id)}',-1)">↑</button>
          <button class="btn mini" onclick="subir(${r.motorista},'${esc(id)}',1)">↓</button>
          <select onchange="moverPara('${esc(id)}',this.value)"><option value="">mover</option>${opts}</select>
          <button class="btn mini" onclick="removerItem('${esc(id)}')">✕</button>
        </div></div>`;
    }).join("");
    const links = (r.links || []).map((l) => `<a class="btn maps mini" target="_blank" rel="noopener" href="${esc(l.url)}">🗺️ Maps${r.links.length > 1 ? ` parte ${l.parte} (${l.de}–${l.ate})` : ""}</a>`).join("");
    return `<div class="card rota" style="--cor:${r.cor}">
      <div class="rota-cab"><h3>Motorista ${r.motorista}</h3><span>${m.saida} → <b>${m.termino}</b></span></div>
      <div class="metricas"><div><b>${m.paradas}</b><span>paradas</span></div><div><b>${m.km}</b><span>km</span></div><div><b>${m.direcao_min}</b><span>min direção</span></div><div><b>${m.total_min}</b><span>min total</span></div></div>
      ${m.espera_min ? `<p class="dica">⏳ Inclui ${m.espera_min} min de espera em entregas que não podem adiantar.</p>` : ""}
      ${m.atrasados ? `<p class="tag erro">${m.atrasados} parada(s) fora da janela</p>` : ""}
      <div class="links">${links}<button class="btn mini" onclick="copiar(${ri})">📋 Copiar</button><button class="btn mini" onclick="copiarResumo(${ri})">📋 Resumo</button><button class="btn mini" onclick="whats(${ri})">WhatsApp</button><button class="btn mini leve" onclick="reotimizarM(${r.motorista})">♻ ordem</button></div>
      ${(r.resumo || []).length ? `<details class="resumo-ordem" open><summary>Ordem de entrega (bairro + horário)</summary><ol>${r.resumo.map((l) => `<li>${esc(l)}</li>`).join("")}</ol></details>` : ""}
      <div class="lista-paradas" data-m="${r.motorista}">${paradas}</div></div>`;
  }).join("");
  ativarArrastar();
  const pend = p.pendentes || [];
  $("#cardPendentes").hidden = !pend.length;
  $("#pendentes").innerHTML = pend.map((id) => `<div class="opcao"><span>#${esc(id)} ${esc(por[id].endereco)}</span><button class="btn mini" onclick="moverPara('${esc(id)}',1)">→ M1</button></div>`).join("");
}

// ------------------------------------------------------------------ edição manual
window.escolherOpcao = (id) => acaoPlano(`/opcao/${id}`);
window.reotimizarM = (m) => acaoPlano("/reotimizar", { motoristas: m });
window.moverPara = (id, m) => m && acaoPlano("/mover", { item: id, para_motorista: +m });
window.removerItem = (id) => acaoPlano("/remover", { itens: [id] });
window.reativarItem = (id) => acaoPlano("/reativar", { itens: [id] });
window.subir = (m, id, d) => {
  const r = estado.plano.rotas[m - 1], o = [...r.paradas], i = o.indexOf(id), j = i + d;
  if (j < 0 || j >= o.length) return;
  [o[i], o[j]] = [o[j], o[i]];
  acaoPlano("/reordenar", { motorista: m, ordem: o });
};
window.copiar = async (ri) => { await navigator.clipboard.writeText(textoCompartilhar(estado.plano, estado.plano.rotas[ri])); toast("Rota copiada"); };
window.copiarResumo = async (ri) => {
  const r = estado.plano.rotas[ri];
  await navigator.clipboard.writeText(`Motorista ${r.motorista}\n` + (r.resumo || []).join("\n"));
  toast("Ordem resumida copiada");
};
window.whats = (ri) => window.open("https://wa.me/?text=" + encodeURIComponent(textoCompartilhar(estado.plano, estado.plano.rotas[ri])), "_blank");
window.editarItem = async (id) => {
  const i = estado.plano.itens.find((x) => x.id === id);
  const end = prompt(`Endereço do item #${id}:`, i.endereco_original || i.endereco);
  if (end === null) return;
  const jan = prompt("Janela (ex.: 08:00-12:00, vazio = sem janela):", i.janela_inicio || i.janela_fim ? `${i.janela_inicio || ""}-${i.janela_fim || ""}` : "");
  const [ji, jf] = (jan || "").split("-").map((s) => s.trim());
  const lembrar = end !== (i.endereco_original || i.endereco) && confirm("Lembrar essa correção de endereço para as próximas vezes?");
  const p = await comCarregando("Atualizando…", () => api("PATCH", `/api/planos/${estado.plano.id}/itens/${id}`, { endereco: end, janela_inicio: ji || "", janela_fim: jf || "", lembrar_correcao: lembrar }));
  if (p) setPlano(p);
};

function ativarArrastar() {
  let arrastado = null;
  $$(".parada").forEach((el) => {
    el.addEventListener("dragstart", () => { arrastado = el; el.classList.add("arrastando"); });
    el.addEventListener("dragend", () => { el.classList.remove("arrastando"); $$(".parada.alvo").forEach((x) => x.classList.remove("alvo")); });
    el.addEventListener("dragover", (e) => { e.preventDefault(); el.classList.add("alvo"); });
    el.addEventListener("dragleave", () => el.classList.remove("alvo"));
    el.addEventListener("drop", (e) => {
      e.preventDefault(); if (!arrastado || arrastado === el) return;
      const id = arrastado.dataset.id, mDe = +arrastado.dataset.m, mPara = +el.dataset.m;
      const r = estado.plano.rotas[mPara - 1], pos = r.paradas.indexOf(el.dataset.id) + 1;
      if (mDe === mPara) { const o = r.paradas.filter((x) => x !== id); o.splice(pos - 1 - (r.paradas.indexOf(id) < pos - 1 ? 1 : 0), 0, id); acaoPlano("/reordenar", { motorista: mPara, ordem: o }); }
      else acaoPlano("/mover", { item: id, para_motorista: mPara, posicao: pos });
    });
  });
}

// ------------------------------------------------------------------ mapa
function iniciarMapa() {
  if (estado.mapa) return;
  const o = estado.config.origem;
  estado.mapa = L.map("mapa").setView([o.lat, o.lng], 12);
  L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", { maxZoom: 19, attribution: "© OpenStreetMap" }).addTo(estado.mapa);
  estado.camadas = L.layerGroup().addTo(estado.mapa);
}
function pino(txt, cor, base = false) { return L.divIcon({ className: "", html: `<div class="pino ${base ? "base" : ""}" style="background:${cor}">${txt}</div>`, iconSize: [26, 26], iconAnchor: [13, 13] }); }
function desenharMapa() {
  if (!estado.mapa) return;
  estado.camadas.clearLayers();
  const p = estado.plano; if (!p) return;
  const o = p.origem, pts = [[o.lat, o.lng]];
  L.marker([o.lat, o.lng], { icon: pino("🏠", "#0f172a", true) }).bindPopup(`<b>Base</b><br>${esc(o.endereco)}`).addTo(estado.camadas);
  const por = Object.fromEntries(p.itens.map((i) => [i.id, i]));
  const emRota = new Set();
  p.rotas.forEach((r) => {
    const linha = [[o.lat, o.lng]];
    r.paradas.forEach((id, k) => {
      const i = por[id]; if (i.lat == null) return; emRota.add(id);
      linha.push([i.lat, i.lng]); pts.push([i.lat, i.lng]);
      const e = (r.etas || {})[id] || {};
      const mk = L.marker([i.lat, i.lng], { icon: pino(k + 1, r.cor), draggable: true }).addTo(estado.camadas)
        .bindPopup(`<b>M${r.motorista} · ${k + 1}ª · #${esc(id)}</b><br>${esc(i.endereco)}<br>Chegada ${e.chegada || "-"}${i.janela_fim ? `<br>Janela ${i.janela_inicio || "--"}–${i.janela_fim}` : ""}${e.espera_min ? `<br>⏳ aguarda ${e.espera_min} min` : ""}`);
      mk.on("dragend", (ev) => { const ll = ev.target.getLatLng(); acaoPlano(`/itens/${id}/coordenada`, { lat: ll.lat, lng: ll.lng }, "Salvando localização…"); });
    });
    L.polyline(linha, { color: r.cor, weight: 4, opacity: .7, dashArray: "6 6" }).addTo(estado.camadas);
  });
  p.itens.filter((i) => i.ativo && i.lat != null && !emRota.has(i.id)).forEach((i) => {
    pts.push([i.lat, i.lng]);
    L.marker([i.lat, i.lng], { icon: pino("•", "#64748b"), draggable: true }).addTo(estado.camadas).bindPopup(`#${esc(i.id)} ${esc(i.endereco)}`)
      .on("dragend", (ev) => { const ll = ev.target.getLatLng(); acaoPlano(`/itens/${i.id}/coordenada`, { lat: ll.lat, lng: ll.lng }); });
  });
  if (pts.length > 1) estado.mapa.fitBounds(pts, { padding: [30, 30] });
}

// ------------------------------------------------------------------ chat
async function carregarChat() {
  if (!estado.plano) return;
  const h = await api("GET", `/api/planos/${estado.plano.id}/chat`);
  $("#mensagens").innerHTML = (h.length ? "" : `<div class="msg assistant">Oi! Me diga o que ajustar: “faz só até a 13 e divide por 2”, “tira o Santo Agostinho”, “testa outras combinações”…${estado.config.ia_ativa ? "" : "\n\n(Modo simples: configure GEMINI_API_KEY (grátis) ou ANTHROPIC_API_KEY para conversa livre e memória automática.)"}</div>`)
    + h.map(msgHtml).join("");
  $("#mensagens").scrollTop = 1e9;
}
function msgHtml(m) {
  const mems = (m.acoes || []).filter((a) => a.tipo === "memoria").map((a) => `<span class="tag ok">📌 ${esc(a.detalhe.conteudo)}</span>`).join("");
  return `<div class="msg ${m.papel}">${esc(m.texto)}${mems ? `<div class="acoes-msg">${mems}</div>` : ""}</div>`;
}
async function enviarChat(e) {
  e.preventDefault();
  const txt = $("#inpChat").value.trim(); if (!txt) return;
  if (!estado.plano) return toast("⚠️ Nenhum plano aberto neste turno. Importe o romaneio na aba Entrada (ou escolha em “Planos…”) e depois converse.", 6000);
  $("#inpChat").value = "";
  $("#mensagens").insertAdjacentHTML("beforeend", msgHtml({ papel: "user", texto: txt }) + `<div class="msg assistant" id="pensando">…</div>`);
  $("#mensagens").scrollTop = 1e9;
  try {
    const r = await api("POST", `/api/planos/${estado.plano.id}/chat`, { mensagem: txt });
    estado.plano = r.plano; render();
  } catch (err) { $("#pensando")?.remove(); toast("⚠️ " + err.message); }
}

// ------------------------------------------------------------------ memória
async function carregarMemorias() {
  const ms = await api("GET", "/api/memorias");
  $("#listaMemorias").innerHTML = ms.length ? ms.map((m) => `
    <div class="mem ${m.ativo ? "" : "off"}">
      <div class="txt"><b>${esc(m.conteudo)}</b><br><span class="tag">${esc(m.tipo)}</span><span class="tag azul">${esc(m.escopo)}</span><span class="tag">${esc(m.origem || "")}</span><span class="tag ok">aplicada ${m.vezes_aplicada}×</span>
      ${Object.keys(m.dados || {}).length ? `<br><small>${esc(JSON.stringify(m.dados))}</small>` : ""}</div>
      <div class="acoes"><button class="btn mini" onclick="editarMemoria('${m.id}')">✏️</button>
      <button class="btn mini" onclick="alternarMemoria('${m.id}',${!m.ativo})">${m.ativo ? "⏸" : "▶"}</button>
      <button class="btn mini" onclick="apagarMemoria('${m.id}')">🗑</button></div>
    </div>`).join("") : `<p class="dica">Ainda nada. Converse com a IA ou ensine manualmente abaixo.</p>`;
  estado.memorias = ms;
}
window.editarMemoria = async (id) => {
  const m = estado.memorias.find((x) => x.id === id);
  const c = prompt("Descrição:", m.conteudo); if (c === null) return;
  const d = prompt("Dados (JSON):", JSON.stringify(m.dados)); if (d === null) return;
  try { await api("PATCH", `/api/memorias/${id}`, { tipo: m.tipo, escopo: m.escopo, conteudo: c, dados: JSON.parse(d || "{}") }); carregarMemorias(); } catch (e) { toast("⚠️ " + e.message); }
};
window.alternarMemoria = async (id, ativo) => { const m = estado.memorias.find((x) => x.id === id); await api("PATCH", `/api/memorias/${id}`, { ...m, ativo }); carregarMemorias(); };
window.apagarMemoria = async (id) => { if (confirm("Apagar esta memória?")) { await api("DELETE", `/api/memorias/${id}`); carregarMemorias(); } };
async function salvarMemoria(e) {
  e.preventDefault();
  const f = Object.fromEntries(new FormData(e.target));
  try { await api("POST", "/api/memorias", { tipo: f.tipo, escopo: f.escopo, conteudo: f.conteudo, dados: f.dados ? JSON.parse(f.dados) : {} }); e.target.reset(); carregarMemorias(); toast("Memória salva"); }
  catch (err) { toast("⚠️ " + err.message); }
}

init();
