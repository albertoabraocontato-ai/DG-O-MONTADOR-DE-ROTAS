# 2. Modelo de dados e fluxo de memória da IA

## Tabelas (SQLite no protótipo → PostgreSQL depois)

### `planos` – um turno de um dia
| campo | tipo | descrição |
|---|---|---|
| id | text | identificador |
| data | text | AAAA-MM-DD |
| turno | text | `06:00`, `13:30`, `16:30` |
| estado | json | documento completo do plano (abaixo) |
| criado_em / atualizado_em | real | timestamps |

Documento `estado`:
```jsonc
{
  "origem": {"endereco": "...", "lat": -19.83, "lng": -43.96, "padrao": true},
  "itens": [{
    "id": "3a", "numero": 3, "endereco_original": "Rua Padre Eustáquio 1200 ...",
    "endereco": "Rua Padre Eustáquio, 1200 - Padre Eustáquio, Belo Horizonte - MG",  // normalizado
    "complemento": "apto 402 bl B", "cep": "30140-110", "bairro": "...", "cidade": "...",
    "janela_inicio": "14:00", "janela_fim": "18:00", "nao_adiantar": false, "retirada": false,
    "produtos": "...", "observacoes": "...", "dividido_de_linha_agrupada": true, "eixo": "Oeste/Sul",
    "lat": -19.91, "lng": -43.97, "geo_fonte": "google", "geo_precisao": "exato",
    "ativo": true, "motivo_exclusao": null
  }],
  "filtros": {"ate_item": 13, "ignorar": "18-22", "ignorar_bairros": ["Santo Agostinho"],
              "ignorar_retiradas": true, "remover_ids": []},
  "parametros": {"motoristas": null, "max_minutos_rota": 240, "tempo_servico_min": 5,
                 "nao_adiantar_aguardar": true, "janela_inicio_rigida": false, "retorno_base": false},
  "benchmark": {"comparativo": [...], "explicacao": "...", "combinacoes_testadas": 17,
                "opcoes": [{"id": "k2-1", "k": 2, "metodo_divisao": "...", "resumo": {...}, "rotas": [["9","8"],["16","5"]]}],
                "escolhida": "k2-1", "fonte_matriz": "osrm"},
  "rotas": [{"motorista": 1, "cor": "#2563eb", "paradas": ["9","8","3a"],
             "metricas": {"km": 38.9, "direcao_min": 97, "espera_min": 13, "total_min": 155,
                          "saida": "13:30", "termino": "16:05", "atrasados": 0},
             "etas": {"9": {"chegada": "13:38", "espera_min": 0, "inicio_atendimento": "13:38", "saida": "13:43", "atraso_min": 0}},
             "links": [{"parte": 1, "de": 1, "ate": 9, "url": "https://www.google.com/maps/dir/?api=1&..."}]}],
  "memorias_aplicadas": [{"id": "...", "conteudo": "..."}],
  "totais": {...}, "pendentes": [], "avisos": []
}
```
Em PostgreSQL, `itens` e `rotas` viram tabelas próprias (`plano_itens`, `rotas`, `rota_paradas`) para relatórios históricos (km por motorista/mês, bairros mais frequentes etc.).

### `memorias` – o que a IA aprendeu
| campo | descrição |
|---|---|
| id | identificador |
| tipo | tipo estruturado (tabela abaixo) ou `preferencia` (texto livre) |
| escopo | `global` ou `turno:06:00` / `turno:13:30` / `turno:16:30` |
| conteudo | frase legível (“No turno 13:30 nunca levar Santo Agostinho”) – é o que você vê e edita |
| dados | JSON estruturado que o motor aplica sozinho |
| ativo | pausar sem apagar |
| origem | `chat` (aprendida), `manual`, `edicao` |
| vezes_aplicada | quantas roteirizações usaram a regra |

Tipos estruturados (aplicados pelo motor, mesmo sem chamar a IA):

| tipo | dados | efeito |
|---|---|---|
| `ignorar_bairro` | `{"bairro"}` | bairro sai automaticamente (no escopo) |
| `ignorar_retiradas` | `{"valor"}` | liga/desliga ignorar retiradas |
| `eixo_bairro` | `{"bairro","eixo"}` | bairros do mesmo eixo ficam com o mesmo motorista |
| `motoristas_padrao` | `{"n"}` | nº de motoristas fixo (ex.: tarde = 2) |
| `max_minutos_rota` | `{"min"}` | limite usado na recomendação |
| `tempo_servico_min` | `{"min"}` | minutos parado em cada entrega |
| `nao_adiantar_aguardar` | `{"valor"}` | itens “não adiantar” aguardam no local |
| `janela_inicio_rigida` | `{"valor"}` | nenhuma entrega antes do início da janela |
| `retorno_base` | `{"valor"}` | rota volta à base |
| `correcao_endereco` | `{"de","para"}` | corrige endereço recorrente antes de geocodificar |
| `nao_adiantar_endereco` | `{"trecho"}` | cliente sempre “não pode adiantar” |
| `preferencia` | `{}` | texto livre, entra no contexto da IA |

### `chat_mensagens` – histórico por plano (papel, texto, ações executadas)
### `geocache` – endereço normalizado → lat/lng, fonte, precisão (correção manual tem fonte `manual` e vence sempre)

## Fluxo de memória (aprender → aplicar → revisar)

```
 Você fala no chat ──► Claude entende ──► ferramentas executam no plano
        │                    │
        │                    └─ se é regra duradoura ─► lembrar(tipo, conteudo, dados, escopo)
        │                                                  │  (dedupe: mesmo tipo+escopo+chave = atualiza)
        │                                                  ▼
        │                                           tabela memorias
        │                                                  │
 Próximo romaneio ─► novo_plano ─► regras_para_motor(turno) ┘  (aplicação determinística)
                         │
                         └─► prompt do chat recebe <memorias_vigentes> (contexto para pedidos livres)

 Aba Memória: ver, editar texto/dados, pausar, apagar, ensinar manualmente.
 Correções feitas na tela também viram memória (pergunta “lembrar essa correção?”;
 pino arrastado no mapa vai para o geocache).
```

**O que a IA memoriza sozinha** (instrução do sistema): preferências de divisão, regras de espera, bairros que sempre saem, eixo de bairros, padrões por turno, correções de endereço, tempo de atendimento, limite de rota. Ela avisa com “📌 Memorizei: …”.

**O que ela não memoriza**: o que vale só para hoje (números de item, “só até a 13”, remoções pontuais). Se não tiver certeza se um bairro removido é regra, aplica hoje e pergunta.

**Precedência**: memória do turno > memória global; pedido no chat de hoje > memória (vale para o plano atual).
