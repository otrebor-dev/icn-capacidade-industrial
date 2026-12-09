# frontend

Site da plataforma: marketplace, reservas, carteira de créditos e área do fornecedor.
Next.js 16 (exportado como site estático) + Tailwind 4 + Clerk (login no navegador).
Consome a API do [backend](../backend/README.md).

**No ar:** https://laredonunes.github.io/icn-capacidade-industrial/ (GitHub Pages,
publicado pelo workflow `frontend-pages` a cada push na `main` que mexe em `frontend/`).

| Página | Quem usa | O que faz |
|---|---|---|
| `/` | todos | apresentação |
| `/marketplace` | consumidor | máquinas publicadas, filtros por UF, tipo, material, preço e online |
| `/marketplace/maquina/?id=` | consumidor | detalhes, agenda livre em blocos de 30 min, reserva + envio do G-code |
| `/reservas` | consumidor | acompanhamento, reenvio do arquivo, cancelamento, link do recibo |
| `/carteira` | todos | saldo, compra de créditos (simulada) e extrato |
| `/fornecedor` | fornecedor | conectores e máquinas, com status ao vivo |
| `/fornecedor/impressora/?id=` | fornecedor | foto, preço, região, materiais, agenda semanal, publicar; reservas recebidas |

O G-code selecionado para uma reserva e os arquivos já recebidos pelo fornecedor
podem ser conferidos no visualizador 3D interativo (órbita, zoom e deslocamento).
Consumidor e fornecedor também podem trocar mensagens na conversa de cada reserva,
em **Minhas reservas** e nas reservas recebidas em **Minhas máquinas**.
| `/conectar?codigo=` | fornecedor | confirma o código mostrado pelo app do conector |
| `/recibos/ver/?id=` | público | prova de produção conferida pela plataforma, dentro do painel |
| `/recibo/?id=` | público | a mesma prova em página aberta, sem login e fora do painel |
| `/demo` | público | roteiro de avaliação, arquivos de exemplo e recibos públicos |
| `/integracao-erp` | público | documentação da API e dos webhooks para ERPs |
| `/empresa` | todos | dados da empresa, chave de API do ERP e webhook |

## Publicação (GitHub Pages)

O site é estático: não há servidor, todas as páginas rodam no navegador. Por isso as
páginas com id usam `?id=` em vez de `/[id]`, e o Clerk usa só a chave pública.

Variáveis do repositório (Settings › Secrets and variables › Actions › Variables):

| Variável | Valor |
|---|---|
| `NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY` | chave pública do Clerk (`pk_test_...`) |
| `NEXT_PUBLIC_API_URL` | URL da API, saída `api_url` do Terraform. Sem ela, o site procura a API local em `127.0.0.1:8000` |

O backend precisa aceitar a origem `https://laredonunes.github.io` (já é o padrão
de `cors_origins` no Terraform).

## Rodando local

```bash
# 1. backend local (DynamoDB/S3 falsos em memória) com dados de demonstração
cd backend
CLERK_PUBLISHABLE_KEY=pk_test_... uv run python scripts/dev_server.py --seed /tmp/icn-demo

# 2. (opcional) conector com simuladores, para as máquinas da demo ficarem online
cd connector
ICN_HOME=/tmp/icn-demo uv run icn-connector agent

# 3. site
cd frontend
cp .env.example .env.local   # preencha a chave pública do Clerk
npm install
npm run dev                  # http://localhost:3000
```

Para ver a área do fornecedor com as máquinas da demo, entre no site, pegue seu id
em `http://127.0.0.1:8000/me` (com o token) ou no painel do Clerk e rode o backend
com `--owner user_...`. Ou pareie um conector seu pelo app (`Conectar à conta`
com o endereço `http://127.0.0.1:8000`).

O visual segue a identidade proposta pela equipe: barra lateral escura, azul
`blue-600` como destaque e as fontes Public Sans, Plus Jakarta Sans e JetBrains Mono.
