# icn-backend

API da plataforma ICN Capacidade Industrial: FastAPI rodando no AWS Lambda.

```
 site Next.js + Clerk ──JWT──▶ API Gateway ──▶ Lambda (FastAPI) ──▶ DynamoDB
        │                                              │
        └── PUT do G-code (URL pré-assinada) ──▶ S3 ◀──┘
 conector (1..N impressoras) ──chave icn_ck_──▶ /agent/*
```

Uma conta pode ser **fornecedora** e **consumidora** ao mesmo tempo.

- **Fornecedor:** pareia conectores, cada conector traz uma ou mais impressoras. O
  dono completa os dados que o conector não detecta (preço por hora, região,
  materiais, agenda) e publica.
- **Consumidor:** procura na vitrine, compra **créditos de horas**, reserva um
  horário livre e envia o G-code.
- **Créditos:** ficam bloqueados na reserva. Um recibo válido de impressão
  concluída paga o fornecedor; cancelamento, falha, recibo inválido ou horário
  perdido devolvem ao consumidor. A compra de créditos é simulada nesta versão.

O conector roda na rede local da máquina, atrás do roteador. Por isso é sempre
ele que chama a nuvem; o backend nunca chama o conector.

## Pareamento do conector (login no conector)

1. O conector chama `POST /pair/start` e mostra o código, ex.: `K7QM-4ZP2`, e o
   link `<site>/conectar?codigo=...`.
2. A pessoa abre o link, já logada pelo Clerk, e confirma: `POST /pair/confirm`.
3. O conector chama `POST /pair/poll` a cada 3 s e recebe a chave `icn_ck_...`
   uma única vez. O código expira em 10 minutos.

## Rotas

| Quem | Rota | O que faz |
|---|---|---|
| todos | `GET /health` | API no ar |
| todos | `GET /marketplace/printers` | vitrine; filtros `state`, `city`, `material`, `kind`, `max_price`, `online` |
| todos | `GET /marketplace/printers/{id}` · `/slots?day=AAAA-MM-DD` | detalhe · horários livres (blocos de 30 min) |
| todos | `GET /public/receipts/{reservation_id}` | confere publicamente o recibo de uma produção |
| todos | `GET /printer-models?q=` · `GET /printer-models/{id}` | catálogo de modelos (mesa, altura, bicos, materiais) para preencher o cadastro |
| conector | `POST /pair/start` · `POST /pair/poll` | pareamento |
| pessoa | `POST /pair/confirm` | confirma o código mostrado no conector |
| fornecedor | `GET /connectors` | seus conectores, online ou não, com as impressoras |
| fornecedor | `PATCH` · `DELETE /connectors/{id}` | renomeia · remove |
| fornecedor | `GET /printers/mine` · `PATCH /printers/{id}` | suas impressoras · completa os dados, agenda e publica |
| fornecedor | `POST /printers/{id}/photo` | envia foto JPEG, PNG ou WebP (até 5 MB), exibida na publicação do marketplace |
| fornecedor | `DELETE /printers/{id}` · `GET /printers/{id}/reservations` | remove · agenda de reservas recebidas |
| consumidor | `POST /uploads` · `POST /uploads/{id}/check` | envia o G-code antes de reservar · confere contra a impressora (cabe na mesa? tempo e blocos de 30 min a reservar) |
| consumidor | `POST /reservations` | reserva o horário e bloqueia os créditos; com `upload_id`, confere o arquivo contra o horário antes e a reserva nasce pronta; sem ele, devolve a URL de upload |
| consumidor | `POST /reservations/{id}/submit` | depois do upload: lê o G-code (tempo estimado, tamanho da peça) e recusa com 422 se não cabe na mesa ou no horário |
| consumidor | `POST /reservations/{id}/upload-url` | nova URL de upload, se a primeira expirou |
| ambos | `GET /reservations` · `GET /reservations/{id}` · `POST .../cancel` | acompanhar e cancelar |
| ambos | `GET /reservations/{id}/gcode` | URL temporária do arquivo da reserva, para o consumidor ou fornecedor autorizado |
| consumidor e fornecedor | `GET` · `POST /reservations/{id}/chat` | conversa compartilhada da reserva (mensagens de até 2.000 caracteres) |
| pessoa | `GET /wallet` · `POST /wallet/purchase` | saldo e extrato · comprar créditos (simulado) |
| conector | `GET /agent/me` · `PUT` · `DELETE /agent/printers/{local_id}` | registra as impressoras ligadas a ele |
| conector | `POST /agent/heartbeat` | status de todas as impressoras; recebe pedidos de cancelamento |
| conector | `GET /agent/jobs/next` | próxima reserva cujo horário começou (204 se não houver) |
| conector | `POST /agent/jobs/{id}/started` · `/receipt` | início · recibo (liquida os créditos; se o cliente exige NFS-e, a reserva passa a `awaiting_invoice`) |
| pessoa | `GET` · `PUT /company` | CNPJ, razão social, "pagar só com NFS-e", URL do webhook |
| pessoa | `POST /company/erp-key` · `/webhook-secret` · `/webhook-test` | chave de API do ERP (mostrada uma vez) · troca o segredo · envia um `ping` |
| fornecedor | `POST /reservations/{id}/invoice` · `GET .../invoice-sample` | envia o XML da NFS-e · NFS-e de exemplo preenchida (só na demonstração) |
| público | `POST /faq` | chat de dúvidas da página inicial (Groq, só com a ficha da plataforma; 15 por IP por hora) |
| pessoa | `POST /copilot` | copiloto: pedido em texto → máquinas que servem (Groq só interpreta; 20 por hora) |
| ERP | `GET /erp/reservations` · `GET /erp/reservations/{id}` · `POST .../invoice` | chave `icn_ek_`: reservas da conta e envio da NFS-e pelo ERP |

**Catálogo de modelos:** `src/icn_backend/data/printer_models.json`, gerado dos
perfis do OrcaSlicer por `uv run python scripts/import_printer_models.py`. O
workflow `printer-models` roda isso todo dia 1 e, se algum modelo mudou, roda os
testes e abre um PR com o resumo (novos, removidos, alterados). Quando o conector informa um modelo reconhecido, o volume,
o bico e os materiais vêm do catálogo; a posição da mesa (deltas têm origem no
centro) entra na conferência do G-code.

**Calibração do tempo:** cada recibo válido de trabalho concluído guarda o tempo
real x o estimado da reserva (`icn_backend/timing.py`). Depois de 3 impressões,
a mediana dessa razão corrige as próximas estimativas da mesma impressora, à
parte para a estimativa do fatiador e para o cálculo pelos movimentos.

- **Pessoa:** `Authorization: Bearer <token de sessão do Clerk>`. No Next.js,
  `await getToken()` do `@clerk/nextjs`.
- **Conector:** `Authorization: Bearer icn_ck_...`.
- **Erros:** `401` login, `402` saldo insuficiente, `404` não encontrado ou sem
  acesso, `409` estado não permite, `422` horário inválido ou ocupado.

**Estados da reserva:** `booked → ready → dispatched → running → completed |
cancelled | failed`.

**Agenda:** janelas semanais no fuso de São Paulo, reservas em blocos de 30
minutos e de no máximo 24 horas. Duas reservas simultâneas na mesma impressora
não se sobrepõem, porque a gravação usa controle de versão da impressora numa
transação do DynamoDB.

### Conferência do recibo

O backend recalcula o hash do recibo e confere se ele veio da impressora da
reserva, se o arquivo executado é o enviado pelo consumidor (mesmo SHA-256) e
se o `receipt_id` é a própria reserva. Só um recibo válido de impressão
concluída paga o fornecedor.

## Desenvolvimento

```bash
cd backend
uv sync
uv run pytest            # AWS simulada (moto) e tokens Clerk de teste
```

## Deploy (AWS, região sa-east-1)

Pré-requisito: o usuário IAM do deploy precisa das permissões de
[`infra/iam-deployer-policy.json`](../infra/iam-deployer-policy.json), que um
administrador da conta anexa.

```bash
# 1. uma vez: bucket e tabela de lock do estado do Terraform
cd infra/bootstrap && terraform init && terraform apply

# 2. pacote da Lambda
cd ../../backend && uv run python scripts/build_lambda.py

# 3. aplicação
cd ../infra/app
export TF_VAR_clerk_publishable_key=pk_test_...
export TF_VAR_frontend_url=https://seu-site   # link de pareamento
export TF_VAR_budget_email=voce@exemplo.com   # opcional: alerta de custo
terraform init && terraform apply
terraform output api_url
```

Depois do primeiro deploy, o workflow **backend** do GitHub Actions faz o mesmo
pelo botão *Run workflow*, usando os GitHub Secrets da AWS e a variável
`NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY`.

O que é criado: 6 tabelas DynamoDB sob demanda (carteira e extrato com backup contínuo), 1 bucket S3 (G-codes expiram em
30 dias), Lambda arm64 com 512 MB, HTTP API com limite de 20 req/s, logs com 14
dias de retenção e, se `budget_email` for definido, um orçamento de US$ 10/mês
com alertas.
