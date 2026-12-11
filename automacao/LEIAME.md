# Rota automática (12h40 tarde / 18h50 manhã)

Roda grátis no GitHub Actions (`.github/workflows/rota-automatica.yml`):

- **12h40** – lê a *Rota Tarde* de hoje no sistema Fabbri, monta as rotas no DG Rotas (turno 13:30) e envia.
- **18h50** – lê a *Rota Manhã* de amanhã, monta (turno 06:00) e envia.

Não usa o PDF: lê direto a tabela da tela (Endereço, Entrega início/final, Produtos), que já vem com as colunas separadas.

O envio principal é pelo **Telegram** (bot oficial, grátis) para um grupo. WhatsApp (Whapi) e e-mail (Gmail) são opcionais.

## Configuração (GitHub > Settings > Secrets and variables > Actions > New repository secret)

| Secret | O que é |
|---|---|
| `MRT_USUARIO` / `MRT_SENHA` | login do sistema Fabbri (de preferência um usuário só de consulta) |
| `DG_CHAVE` | o `ACESSO_CHAVE` do Render (Render > dg-rotas > Environment) |
| `GMAIL_USUARIO` | o Gmail que vai enviar |
| `GMAIL_SENHA_APP` | senha de app do Google (myaccount.google.com/apppasswords; exige verificação em 2 etapas) |
| `EMAIL_PARA` | quem recebe (vários separados por vírgula) |
| `TELEGRAM_TOKEN` | token do bot criado no @BotFather |
| `TELEGRAM_CHAT_ID` | id do grupo (se faltar, o robô acha sozinho os grupos do bot e mostra o id no log) |
| `WHAPI_TOKEN` | token do canal no Whapi.Cloud (plano Sandbox grátis; o canal é um WhatsApp conectado por QR code) |
| `WHATSAPP_DESTINOS` | números que recebem a rota, separados por vírgula, com DDD (ex.: 31999999999,31988888888) |

## Testar na hora

Actions > *Rota automática* > *Run workflow* (escolha tarde/manhã; marque "Só testar a leitura" para não enviar nada).

Os logs não mostram endereços, porque o repositório é público.
