# Backend da plataforma: API Gateway (HTTP API) -> Lambda (FastAPI) -> DynamoDB + S3.
#
# Antes: rode infra/bootstrap e gere o pacote da Lambda:
#   cd backend && uv run python scripts/build_lambda.py
# Depois:
#   cd infra/app && terraform init && terraform apply

terraform {
  required_version = ">= 1.6"
  required_providers {
    aws     = { source = "hashicorp/aws", version = "~> 5.70" }
    archive = { source = "hashicorp/archive", version = "~> 2.6" }
  }
  backend "s3" {
    bucket         = "icn-tfstate-017851678763"
    key            = "app/terraform.tfstate"
    region         = "sa-east-1"
    dynamodb_table = "icn-tf-locks"
    encrypt        = true
  }
}

provider "aws" {
  region = var.region
  default_tags {
    tags = { Project = "icn-capacidade-industrial", ManagedBy = "terraform", Env = var.env }
  }
}

# Sem tags padrão: o stage do API Gateway marca as tags com apigateway:TagResource,
# ação que o editor de políticas do console não aceita (ver iam-deployer-policy.json).
provider "aws" {
  alias  = "untagged"
  region = var.region
}

data "aws_caller_identity" "current" {}

locals {
  name       = "icn-${var.env}"
  account_id = data.aws_caller_identity.current.account_id
}

# ---- dados ------------------------------------------------------------------

# Mesmo esquema de backend/src/icn_backend/store.py (TABLE_SCHEMAS).
locals {
  tables = {
    pairings = {
      hash_key = "device_hash", range_key = null, ttl = "expires_at"
      gsis     = { "user-code-index" = { hash_key = "user_code", range_key = null } }
    }
    connectors = {
      hash_key = "connector_id", range_key = null, ttl = null
      gsis     = { "owner-index" = { hash_key = "owner_id", range_key = null } }
    }
    printers = {
      hash_key = "printer_id", range_key = null, ttl = null
      gsis = {
        "connector-index" = { hash_key = "connector_id", range_key = null }
        "owner-index"     = { hash_key = "owner_id", range_key = null }
        "published-index" = { hash_key = "published", range_key = null }
      }
    }
    reservations = {
      hash_key = "reservation_id", range_key = null, ttl = null
      gsis = {
        "printer-index"   = { hash_key = "printer_id", range_key = "start" }
        "consumer-index"  = { hash_key = "consumer_id", range_key = "start" }
        "connector-index" = { hash_key = "connector_id", range_key = "start" }
      }
    }
    chat_messages = { hash_key = "reservation_id", range_key = "message_id", ttl = null, gsis = {} }
    wallets = { hash_key = "user_id", range_key = null, ttl = null, gsis = {} }
    ledger  = { hash_key = "user_id", range_key = "entry_id", ttl = null, gsis = {} }
  }
}

resource "aws_dynamodb_table" "this" {
  for_each     = local.tables
  name         = "${local.name}-${each.key}"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = each.value.hash_key
  range_key    = each.value.range_key

  dynamic "attribute" {
    for_each = toset(compact(concat(
      [each.value.hash_key, each.value.range_key],
      flatten([for g in values(each.value.gsis) : [g.hash_key, g.range_key]]),
    )))
    content {
      name = attribute.value
      type = "S"
    }
  }

  dynamic "global_secondary_index" {
    for_each = each.value.gsis
    content {
      name            = global_secondary_index.key
      hash_key        = global_secondary_index.value.hash_key
      range_key       = global_secondary_index.value.range_key
      projection_type = "ALL"
    }
  }

  dynamic "ttl" {
    for_each = each.value.ttl == null ? [] : [each.value.ttl]
    content {
      attribute_name = ttl.value
      enabled        = true
    }
  }

  point_in_time_recovery {
    enabled = contains(["wallets", "ledger"], each.key) # créditos: permite restaurar
  }
}

resource "aws_s3_bucket" "gcode" {
  bucket = "${local.name}-gcode-${local.account_id}"
}

resource "aws_s3_bucket_public_access_block" "gcode" {
  bucket                  = aws_s3_bucket.gcode.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_server_side_encryption_configuration" "gcode" {
  bucket = aws_s3_bucket.gcode.id
  rule {
    apply_server_side_encryption_by_default { sse_algorithm = "AES256" }
  }
}

resource "aws_s3_bucket_lifecycle_configuration" "gcode" {
  bucket = aws_s3_bucket.gcode.id
  rule {
    id     = "expira-gcode"
    status = "Enabled"
    filter { prefix = "reservations/" }
    expiration { days = var.gcode_retention_days }
  }
  # arquivo enviado antes de reservar (POST /uploads): se não virou reserva, some em 1 dia
  rule {
    id     = "expira-envios-sem-reserva"
    status = "Enabled"
    filter { prefix = "uploads/" }
    expiration { days = 1 }
  }
}

# o navegador faz PUT direto na URL pré-assinada
resource "aws_s3_bucket_cors_configuration" "gcode" {
  bucket = aws_s3_bucket.gcode.id
  cors_rule {
    allowed_methods = ["PUT", "GET"]
    allowed_origins = var.cors_origins
    allowed_headers = ["*"]
    max_age_seconds = 3000
  }
}

# ---- Lambda -----------------------------------------------------------------

data "archive_file" "lambda" {
  type        = "zip"
  source_dir  = "${path.module}/../../backend/build/lambda"
  output_path = "${path.module}/.build/lambda.zip"
}

resource "aws_iam_role" "lambda" {
  name = "${local.name}-api-lambda"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "lambda.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })
}

resource "aws_iam_role_policy" "lambda" {
  name = "acesso-dados"
  role = aws_iam_role.lambda.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = ["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:UpdateItem", "dynamodb:DeleteItem", "dynamodb:Query", "dynamodb:Scan"]
        Resource = flatten([for t in aws_dynamodb_table.this : [t.arn, "${t.arn}/index/*"]])
      },
      {
        Effect   = "Allow"
        Action   = ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"]
        Resource = "${aws_s3_bucket.gcode.arn}/*"
      },
      {
        Effect   = "Allow"
        Action   = ["logs:CreateLogStream", "logs:PutLogEvents"]
        Resource = "${aws_cloudwatch_log_group.lambda.arn}:*"
      },
    ]
  })
}

resource "aws_cloudwatch_log_group" "lambda" {
  name              = "/aws/lambda/${local.name}-api"
  retention_in_days = 14
}

resource "aws_lambda_function" "api" {
  function_name    = "${local.name}-api"
  role             = aws_iam_role.lambda.arn
  runtime          = "python3.12"
  architectures    = ["arm64"]
  handler          = "icn_backend.main.lambda_handler"
  filename         = data.archive_file.lambda.output_path
  source_code_hash = data.archive_file.lambda.output_base64sha256
  memory_size      = 1024 # o submit lê o G-code inteiro (até 50 MB); mais memória = mais CPU
  timeout          = 29

  environment {
    variables = {
      TABLE_PREFIX             = local.name
      FRONTEND_URL             = var.frontend_url
      PAYMENTS_MODE            = "simulated"
      GCODE_BUCKET             = aws_s3_bucket.gcode.bucket
      CLERK_PUBLISHABLE_KEY    = var.clerk_publishable_key
      CLERK_AUTHORIZED_PARTIES = join(",", var.cors_origins)
      CORS_ORIGINS             = join(",", var.cors_origins)
      GROQ_API_KEY             = var.groq_api_key
    }
  }

  depends_on = [aws_cloudwatch_log_group.lambda, aws_iam_role_policy.lambda]
}

# ---- API Gateway ------------------------------------------------------------

resource "aws_apigatewayv2_api" "http" {
  name          = "${local.name}-api"
  protocol_type = "HTTP"
}

resource "aws_apigatewayv2_integration" "lambda" {
  api_id                 = aws_apigatewayv2_api.http.id
  integration_type       = "AWS_PROXY"
  integration_uri        = aws_lambda_function.api.invoke_arn
  payload_format_version = "2.0"
}

resource "aws_apigatewayv2_route" "default" {
  api_id    = aws_apigatewayv2_api.http.id
  route_key = "$default"
  target    = "integrations/${aws_apigatewayv2_integration.lambda.id}"
}

resource "aws_apigatewayv2_stage" "default" {
  provider    = aws.untagged
  api_id      = aws_apigatewayv2_api.http.id
  name        = "$default"
  auto_deploy = true

  # teto de requisições: protege o custo se alguém abusar da API pública
  default_route_settings {
    throttling_burst_limit = var.throttle_burst
    throttling_rate_limit  = var.throttle_rate
  }
}

resource "aws_lambda_permission" "apigw" {
  statement_id  = "AllowAPIGateway"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.api.function_name
  principal     = "apigateway.amazonaws.com"
  source_arn    = "${aws_apigatewayv2_api.http.execution_arn}/*/*"
}

# ---- custo ------------------------------------------------------------------

resource "aws_budgets_budget" "monthly" {
  count        = var.budget_email == "" ? 0 : 1
  name         = "${local.name}-mensal"
  budget_type  = "COST"
  limit_amount = tostring(var.budget_limit_usd)
  limit_unit   = "USD"
  time_unit    = "MONTHLY"

  notification {
    comparison_operator        = "GREATER_THAN"
    threshold                  = 50
    threshold_type             = "PERCENTAGE"
    notification_type          = "ACTUAL"
    subscriber_email_addresses = [var.budget_email]
  }
  notification {
    comparison_operator        = "GREATER_THAN"
    threshold                  = 100
    threshold_type             = "PERCENTAGE"
    notification_type          = "FORECASTED"
    subscriber_email_addresses = [var.budget_email]
  }
}
