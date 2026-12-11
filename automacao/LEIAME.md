# Rota automática (12h40 tarde / 18h50 manhã)

Roda grátis no GitHub Actions (`.github/workflows/rota-automatica.yml`):

- **12h40** – lê a *Rota Tarde* de hoje no sistema Fabbri, monta as rotas no DG Rotas (turno 13:30) e envia.
- **18h50** – lê a *Rota Manhã* de amanhã, monta (turno 06:00) e envia.

Não usa o PDF: lê direto a tabela da tela (Endereço, Entrega início/final, Produtos), que já vem com as colunas separadas.

## Configuração (GitHub > Settings > Secrets and variables > Actions > New repository secret)

| Secret | O que é |
|---|---|
| `MRT_USUARIO` / `MRT_SENHA` | login do sistema Fabbri (de preferência um usuário só de consulta) |
| `DG_CHAVE` | o `ACESSO_CHAVE` do Render (Render > dg-rotas > Environment) |
| `GMAIL_USUARIO` | o Gmail que vai enviar |
| `GMAIL_SENHA_APP` | senha de app do Google (myaccount.google.com/apppasswords; exige verificação em 2 etapas) |
| `EMAIL_PARA` | quem recebe (vários separados por vírgula) |
| `WHATSAPP_TELEFONE` / `WHATSAPP_CALLMEBOT_KEY` | opcional, CallMeBot (grátis, só para o próprio número) |

## Testar na hora

Actions > *Rota automática* > *Run workflow* (escolha tarde/manhã; marque "Só testar a leitura" para não enviar nada).

Os logs não mostram endereços, porque o repositório é público.
