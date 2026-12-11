# 3. Estrutura de telas (UI)

Mobile-first: no celular, barra de abas inferior; no computador (≥1100 px), três colunas
**Rotas/Editor | Mapa | Chat**, com Entrada e Memória no topo.

Prints reais do protótipo em `docs/telas/`.

## Barra superior (sempre visível)
- Chips de turno **06:00 · 13:30 · 16:30** (abre o plano do dia daquele turno; seleciona o turno da importação).
- Seletor de planos salvos (dias anteriores).
- Faixa de KPIs: turno, paradas ativas, motoristas, km total, término do último, atrasos, nº de memórias aplicadas, aviso “km estimado” quando o serviço de rotas não respondeu.

## 📥 Entrada
1. Turno + data, upload do PDF **ou** colar lista/tabela, opção **Ler com IA**.
2. **Filtros do turno**: “Só até o item”, “Ignorar itens/faixas” (`18-22, 25`), “Remover bairros”, “Ignorar retiradas”. Botões Aplicar / Limpar / **Roteirizar →**.
3. **Lista de itens** com etiquetas: janela, *não adiantar · pode aguardar*, *retirada*, *separado de linha agrupada*, *eixo*, *sem coordenada*, *local aproximado*, *fora: motivo*. Ações ✏️ editar (endereço/janela, opção de lembrar a correção), ✕ remover, ↺ reativar.

## 🚚 Rotas (com editor manual)
- Botões **Testar opções (auto)**, 1 / 2 / 3 motoristas, **Reotimizar ordem** (mantém divisão).
- **Comparativo do benchmark**: tabela por nº de motoristas (km, maior rota, término, atrasos), ✅ na recomendada, explicação do porquê, nº de combinações testadas, “Ver todas as opções testadas” com botão aplicar.
- **Card por motorista** (cor própria): paradas, km, min de direção, min total, saída → término, aviso de espera; botões **🗺️ Maps** (uma ou mais partes), **Copiar**, **WhatsApp**, **♻ ordem**.
- **Paradas**: posição, #item, endereço, bairro/complemento, janela, “chega 15:47, aguarda 13 min”, atraso; horário estimado; ↑ ↓, *mover → M2*, ✕. No computador dá para **arrastar** entre posições e entre motoristas. Cada mudança recalcula km/tempo/links na hora.
- Não alocados, **Adicionar ponto** (encaixa no melhor motorista/posição), **Origem deste plano** (alterar / voltar à base).

## 🗺️ Mapa
Base (🏠), pinos numerados na cor do motorista, trajeto em linha tracejada, popup com chegada/janela/espera. **Arrastar um pino corrige a localização** (salvo para as próximas vezes).

## 💬 Chat
Conversa com a IA ligada ao plano aberto; sugestões rápidas (“Testa outras combinações…”, “Faz só até a 13 e divide por 2”, “Tira o Santo Agostinho”…); cada ação muda o painel na hora; memórias novas aparecem como etiqueta 📌 na resposta. Sem chave de API, funciona um modo simples que entende os comandos mais comuns.

## 🧠 Memória
Lista do que a IA aprendeu (texto, tipo, escopo, origem, quantas vezes aplicada), com ✏️ editar, ⏸ pausar, 🗑 apagar, e formulário **Ensinar manualmente** (tipo, escopo por turno, descrição, dados).
