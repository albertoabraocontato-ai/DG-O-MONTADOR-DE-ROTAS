# 4. Publicar na internet de graça (equipe acessa de qualquer lugar)

## Como fica
- Endereço fixo, por exemplo `https://dg-rotas.onrender.com`.
- **Login único, sem senha**: você manda para a equipe o link `https://dg-rotas.onrender.com/?chave=SEU-CODIGO`.
  Cada pessoa abre uma vez e o celular fica liberado por 1 ano. Sem o link aparece “Acesso restrito”.
  Quem tiver o link entra: se vazar, troque `ACESSO_CHAVE` no Render e mande o link novo.
- No celular: menu do navegador → “Adicionar à tela inicial” para abrir como aplicativo.

## Peças gratuitas
| peça | serviço grátis | por quê |
|---|---|---|
| Sistema (site) | **Render** – plano Free | publica direto do GitHub, HTTPS incluso |
| Banco de dados (planos, **memória da IA**, endereços corrigidos) | **Neon** – Postgres Free (1 GB) | o disco do Render grátis é apagado a cada reinício; no Neon a memória fica guardada para sempre |
| Código | GitHub (`DG-O-MONTADOR-DE-ROTAS`) | o Render puxa dali e atualiza sozinho |
| IA (ler foto/PDF, chat, memória) | **Gemini** – cota grátis do Google AI Studio | mesma IA que você já usa, sem custo |

Tudo grátis. Opcionais pagos: Claude no lugar do Gemini, e a chave do Google Maps (que tem cota mensal gratuita).
Atenção ao Gemini grátis: o Google pode usar o conteúdo enviado (endereços dos clientes) para melhorar os
produtos dele, e a cota tem limite por minuto/dia (para algumas leituras e conversas por turno costuma sobrar).

Limitação do grátis: o Render desliga o site após 15 min sem acesso e o primeiro acesso depois disso demora
cerca de 1 minuto. Para evitar, cadastre um “ping” gratuito (UptimeRobot ou cron-job.org) chamando
`https://SEU-ENDERECO/saude` a cada 10 minutos (o plano grátis do Render tem horas suficientes para ficar ligado o mês todo).

## Passo a passo (uns 15 minutos, só cliques)
1. **Neon**: crie conta em neon.com → New Project (região São Paulo, se houver) → copie a **connection string**
   (começa com `postgresql://...`).
2. **Render**: crie conta em render.com entrando com o GitHub → **New → Blueprint** → escolha o repositório
   `DG-O-MONTADOR-DE-ROTAS` (o `render.yaml` já configura tudo no plano Free).
3. **Gemini**: em aistudio.google.com → *Get API key* → *Create API key* → copie.
4. O Render pede as variáveis: cole `DATABASE_URL` (do Neon) e `GEMINI_API_KEY`. `ANTHROPIC_API_KEY` e
   `GOOGLE_MAPS_API_KEY` são opcionais (deixe em branco). `ACESSO_CHAVE` é gerado sozinho.
5. Clique **Apply**. Em ~5 minutos o endereço aparece no topo do serviço.
6. Em **Environment**, copie o valor de `ACESSO_CHAVE` e monte o link da equipe:
   `https://SEU-ENDERECO/?chave=VALOR`.
7. Abra o link, confira o pino 🏠 da base no mapa. Se estiver fora, ajuste `ORIGEM_LAT`/`ORIGEM_LNG` no Render.

Atualizações futuras: cada mudança no GitHub publica sozinha; os dados ficam no Neon.

## Google Maps: o que vem de onde
- **Navegação**: cada motorista recebe o link do **Google Maps** com as paradas na ordem exata. É o Google que guia na rua.
- **Ordem e divisão das paradas**: calculadas pelo sistema (o Google não faz otimização de várias paradas nem divisão entre motoristas).
- **Km e tempo usados no cálculo**:
  - sem chave: OSRM (grátis, mapa do OpenStreetMap, sem trânsito). Fica próximo do Google, mas não idêntico;
  - com `GOOGLE_MAPS_API_KEY` + `ROUTING_PROVIDER=google` + `GEOCODER=google`: km, tempo e endereços vêm do
    **próprio Google** (Routes API e Geocoding API). Ative essas duas APIs no Google Cloud; é preciso cadastrar
    um cartão, mas o uso desta operação normalmente fica dentro da cota gratuita mensal.

## Romaneio por PDF, foto ou print (um clique)
Na aba Entrada, escolha um ou vários arquivos (PDF, foto JPG/PNG ou print) e toque **🚚 Gerar rotas**: o sistema
lê, aplica as memórias e filtros, testa 1–3 motoristas e já abre as rotas com km, tempo e links do Maps.
Fotos, prints e PDFs escaneados são lidos pela IA (Gemini grátis ou Claude). Várias fotos do mesmo romaneio são lidas
como um só, sem repetir itens. iPhone: se a foto estiver em HEIC, use “Mais compatível” na câmera ou mande print.
