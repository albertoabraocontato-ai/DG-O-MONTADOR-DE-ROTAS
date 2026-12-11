# 1. Arquitetura do sistema – DG Montador de Rota

## Visão geral

```
 Celular / PC (navegador, mobile-first)
 ┌──────────────────────────────────────────────────────────────┐
 │ Turnos 06:00·13:30·16:30 │ Entrada │ Rotas/Editor │ Mapa │ Chat │ Memória │
 └──────────────┬───────────────────────────────────────────────┘
                │ JSON/HTTP (REST)
 ┌──────────────▼───────────────────────────────────────────────┐
 │ Backend FastAPI (Python)                                     │
 │  main.py ─ API REST                                          │
 │  planner.py ─ orquestra o plano do turno + edição manual     │
 │  parsing.py ─ PDF/lista → itens; filtros; normalização       │
 │  optimizer.py ─ MOTOR: divisão de frota, ordens, janelas,    │
 │                 benchmark 1–3 motoristas                     │
 │  geo.py ─ geocodificação, matriz km/tempo, links Google Maps │
 │  agent.py ─ chat Claude (ferramentas) + leitura de PDF por IA│
 │  memory.py ─ memória do agente (aprende e aplica regras)     │
 │  db.py ─ SQLite                                              │
 └───────┬─────────────┬──────────────┬──────────────┬──────────┘
         │             │              │              │
   Claude API    OSRM / Google   Nominatim /     SQLite (arquivo)
   (Opus 5.5)    (km e tempo)    Google Geocode  planos, memórias,
                                                 chat, geocache
```

## Componentes

| Camada | Escolha no protótipo | Por quê | Evolução natural |
|---|---|---|---|
| Frontend | HTML + JS puro + Leaflet (sem build) | abre em qualquer celular, zero instalação | PWA instalável; React/Next se o time crescer |
| Backend | FastAPI (Python 3.11+) | rápido de evoluir, ótimo para otimização/IA | mesmo código em Docker / Railway / Render |
| Banco | SQLite local ou PostgreSQL grátis (Neon) via `DATABASE_URL` na internet | memória da IA não pode se perder | PostGIS para relatórios por região |
| Motor de rotas | próprio (`optimizer.py`) | regras específicas da operação (não adiantar/aguardar, eixos, benchmark) | trocar a parte de ordem por Google OR-Tools mantendo a mesma interface |
| Distâncias/tempos | OSRM público (padrão), Google Routes API `computeRouteMatrix` (chave), ou estimativa offline | grátis para começar; Google dá tempo com trânsito | OSRM próprio com mapa de MG (docker) para não depender de servidor público |
| Geocodificação | Nominatim (padrão) ou Google Geocoding (chave) + cache + correção manual | precisão melhora a cada correção | Google como padrão em produção |
| IA | Claude `claude-opus-5-5` com ferramentas | entende pedidos livres e opera o sistema | ajustar effort/modelo conforme custo |

## Fluxo de um turno

1. **Entrada**: PDF, foto/print (um ou vários) ou texto colado → `parsing.py` extrai número, endereço, bairro, cidade, janela, produtos, observações, flags *retirada* e *não pode adiantar*. Linhas com dois endereços viram dois itens (`3a`, `3b`). Foto, print, PDF escaneado ou layout difícil → **leitura por IA** (visão do Claude, automática para imagens), que devolve a mesma estrutura.
2. **Memórias aplicadas**: `memory.regras_para_motor(turno)` aplica regras aprendidas (bairros ignorados, eixos, nº de motoristas do turno, correções de endereço, tempo de atendimento...).
3. **Filtros**: “só até a 13”, “ignorar 18–22”, bairros removidos, retiradas. Itens nunca são apagados, só desativados (dá para desfazer).
4. **Normalização + geocodificação**: abreviações (R., Av., Sta, N. Sra...), complemento separado (apto/bloco/sala não atrapalham o mapa), CEP formatado, cidade/UF completados. Fallback: CEP → bairro. Correções manuais (arrastar o pino) ficam no cache para sempre.
5. **Matriz** origem + paradas (uma chamada OSRM `table` ou Google Routes API).
6. **Benchmark** (`optimizer.benchmark`): para 1, 2 e 3 motoristas
   - divisões candidatas: varredura angular a partir da base com 8 pontos de corte (eixos de saída) + agrupamento por proximidade (k-means) com 5 sementes + respeito a eixos memorizados;
   - melhoria da divisão movendo paradas entre motoristas;
   - para cada motorista, 5 ordens iniciais (vizinho mais próximo, prazo mais curto primeiro, varredura horária/anti-horária, inserção mais barata) + busca local 2-opt e or-opt;
   - custo = tempo de direção + espera×0,25 + atraso (penalidade alta) + equilíbrio do motorista mais longo.
   - **Recomendação**: menor nº de motoristas que cumpre todas as janelas e cuja maior rota fica abaixo do limite (240 min padrão, ajustável por memória). Mostra o comparativo de km/tempo de cada opção e o porquê.
7. **Saída por motorista**: km, tempo de direção, tempo total, saída → término, horário estimado de cada parada, espera em “não adiantar”, e **links do Google Maps** com origem, waypoints na ordem exata e destino.
8. **Edição manual** (arrastar, ↑↓, mover para outro motorista, remover, adicionar ponto) → `planner.recalcular` atualiza km, tempo e links **dos dois motoristas afetados** na hora.
9. **Chat** com a IA faz qualquer uma das ações acima por linguagem natural e **memoriza** regras duradouras.

## Regras de negócio implementadas

- Origem fixa: Rua Manoel Lopes Coelho, 174 – Itapoã, BH (`.env`), alterável por plano (botão ou chat).
- Turnos 06:00 / 13:30 / 16:30: horário de saída usado em todos os cálculos.
- **Não pode adiantar**: se chegar antes, o motorista aguarda (tempo entra na rota) e a parada é sinalizada “chega 15:47, aguarda 13 min”. A ordem geográfica **não** é forçada por isso.
- Janela comum: prioriza quem tem limite mais curto (penalidade de atraso + construção “prazo mais curto primeiro”). Por padrão pode entregar antes do início; memória `janela_inicio_rigida` muda isso.
- Rotas abertas (terminam na última entrega). Memória `retorno_base` inclui a volta.

## Links do Google Maps

Formato oficial `https://www.google.com/maps/dir/?api=1&origin=...&destination=...&waypoints=a|b|c&travelmode=driving`, com coordenadas exatas (lat,lng) de cada parada. O Google aceita no máximo 9 waypoints por link (e menos em navegador de celular), então rotas maiores saem em **partes encadeadas** (parte 1: base → paradas 1–10; parte 2: parada 10 → 11–20…). Botões *Copiar* e *WhatsApp* montam a mensagem pronta para o motorista.

## Segurança e custos

- Chaves só no `.env` do servidor; o navegador nunca vê a chave.
- OSRM e Nominatim públicos têm limites de uso (Nominatim: 1 req/s – respeitado no código; o cache evita repetir endereços). Para volume diário alto, use Google com chave ou OSRM próprio.
- O chat usa ferramentas com poucas rodadas por mensagem (máx. 12) e cache de prompt no texto do sistema.
