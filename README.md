# DG – Montador de Rota (protótipo v0.1)

Sistema web mobile-first de roteirização e gestão de entregas da DG, com benchmark de 1–3 motoristas,
links do Google Maps, editor manual com recálculo instantâneo e chat com IA (Claude) que aprende regras.

Documentação:
1. [Arquitetura](docs/01-arquitetura.md)
2. [Modelo de dados e memória da IA](docs/02-modelo-dados-e-memoria.md)
3. [Telas](docs/03-telas.md) (prints em `docs/telas/`)
4. [Publicar na internet de graça](docs/04-publicar-na-internet.md) (Render + Neon, link único sem senha, memória persistente)

## Como rodar (Windows, Mac ou Linux)

Pré-requisito: **Python 3.11 ou mais novo** (python.org).

```bash
cd backend
python -m venv .venv
# Windows:  .venv\Scripts\activate
# Mac/Linux: source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env          # Windows: copy .env.example .env
# edite o .env (veja abaixo)
python -m uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Abra **http://localhost:8000**. No celular (mesma rede Wi-Fi): `http://IP-DO-COMPUTADOR:8000`.

### Configuração (.env)
| variável | para quê |
|---|---|
| `GEMINI_API_KEY` | IA **grátis** (aistudio.google.com → Get API key): lê foto/PDF, chat e memória automática |
| `ANTHROPIC_API_KEY` | alternativa paga: Claude (`CLAUDE_MODEL`, padrão `claude-opus-5-5`). Se as duas estiverem preenchidas, usa o Claude (mude com `IA_PROVEDOR=gemini`) |
| `ROUTING_PROVIDER` | `osrm` (padrão, grátis), `google` (usa `GOOGLE_MAPS_API_KEY`, considera trânsito) ou `haversine` (offline, estimado) |
| `GEOCODER` | `auto` (padrão: Google se houver `GOOGLE_MAPS_API_KEY`, senão Nominatim), `google` ou `nominatim` |
| `GOOGLE_MAPS_API_KEY` | ative *Geocoding API* e *Routes API* no Google Cloud |
| `DATABASE_URL` | Postgres (Neon grátis) para hospedar na internet sem perder a memória. Vazio = SQLite local |
| `ACESSO_CHAVE` | código do link único da equipe (`/?chave=...`). Vazio = sem restrição |
| `ORIGEM_LAT` / `ORIGEM_LNG` | coordenadas da base. **Os valores do exemplo são aproximados** – confira o pino 🏠 no mapa e ajuste |
| `TEMPO_SERVICO_MIN`, `MAX_MINUTOS_ROTA` | minutos por entrega (5) e limite usado para recomendar nº de motoristas (240) |

### Demonstração sem internet
```bash
cd backend
python -m scripts.seed_demo        # coordenadas aproximadas do romaneio de exemplo
ROUTING_PROVIDER=haversine python -m uvicorn app.main:app --port 8000
```
Na aba Entrada, cole o conteúdo de `backend/exemplos/romaneio_exemplo.txt`, escolha o turno 13:30 e importe.

### Testes
```bash
cd backend && python -m pytest -q
```

## O que já funciona
- Importar PDF, fotos/prints (vários de uma vez) ou lista colada; fotos e PDFs escaneados lidos pela IA.
- Separação de linhas com dois endereços (3 → 3a/3b), retiradas ignoradas, normalização (abreviações, complemento, CEP).
- Filtros: só até o item N, ignorar faixas, remover bairros/itens, desfazer.
- Benchmark 1/2/3 motoristas com várias divisões e ordens, comparativo de km/tempo e explicação.
- Janelas, prioridade de prazo curto, “não pode adiantar” com espera sinalizada.
- Por motorista: km, tempo, horário de cada parada, término, links do Google Maps (em partes quando > 10 paradas), copiar/WhatsApp.
- Editor manual: reordenar (↑↓/arrastar), mover entre motoristas, remover, adicionar ponto, alterar origem, corrigir pino no mapa – tudo recalcula na hora.
- Chat com Claude operando o sistema por ferramentas + memória que aprende e é aplicada automaticamente; aba para ver/editar/pausar/apagar.

## Limitações conhecidas / próximos passos
- Linhas do mapa são retas entre paradas (o km/tempo vem das ruas, via OSRM/Google). Próximo: desenhar o trajeto real.
- Servidores públicos (OSRM/Nominatim) servem para começar; para uso diário, chave Google ou OSRM próprio.
- Sem login (uso individual). Para equipe: autenticação + PostgreSQL + hospedagem (Railway/Render).
- Validar com romaneios reais: o leitor heurístico foi feito com base no formato descrito; ajustes finos virão com os PDFs de verdade.
