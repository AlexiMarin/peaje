# Component = pey. Everything that talks to pey: payment page, CoDi requests and webhooks.
# This is the part that stays in the cloud in production too (image peaje-pagos runs the same code).

locals {
  custom = var.domain_name != ""
  # Where the service itself answers: webhooks and core use it. Customers may get in through the landing's domain.
  pagos_api_url    = local.custom ? "https://${var.domain_name}" : module.pagos.api_endpoint
  pagos_public_url = local.custom || local.web == 0 ? local.pagos_api_url : "https://${var.web_domain}"
}

resource "aws_dynamodb_table" "pagos" {
  name                        = "${local.name}-pagos"
  billing_mode                = "PAY_PER_REQUEST"
  hash_key                    = "pk"
  deletion_protection_enabled = var.table_deletion_protection
  tags                        = { Component = "pey" }

  attribute {
    name = "pk"
    type = "S"
  }

  ttl {
    attribute_name = "expiresAt"
    enabled        = true
  }

  point_in_time_recovery {
    enabled = true
  }
}

# pey values are set outside Terraform (make secrets) so they never land in the state.
resource "aws_ssm_parameter" "pey_api_key" {
  name  = "${local.ssm_path}/pey-api-key"
  type  = "SecureString"
  value = "CHANGE_ME"
  tags  = { Component = "pey" }

  lifecycle {
    ignore_changes = [value]
  }
}

resource "aws_ssm_parameter" "pey_webhook_secret" {
  name  = "${local.ssm_path}/pey-webhook-secret"
  type  = "SecureString"
  value = "CHANGE_ME"
  tags  = { Component = "pey" }

  lifecycle {
    ignore_changes = [value]
  }
}

data "aws_iam_policy_document" "pagos" {
  source_policy_documents = [data.aws_iam_policy_document.decrypt_ssm.json]

  statement {
    sid       = "Payments"
    actions   = ["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:UpdateItem"]
    resources = [aws_dynamodb_table.pagos.arn]
  }

  statement {
    sid     = "Secrets"
    actions = ["ssm:GetParameter"]
    resources = [
      aws_ssm_parameter.pey_api_key.arn,
      aws_ssm_parameter.pey_webhook_secret.arn,
      aws_ssm_parameter.ticket_signing_key.arn,
      aws_ssm_parameter.internal_api_key.arn,
    ]
  }
}

module "pagos" {
  source = "./modules/service"

  name        = "${local.name}-pagos"
  component   = "pey"
  handler     = "peaje.pagos.handler.handler"
  zip_path    = data.archive_file.backend.output_path
  zip_hash    = data.archive_file.backend.output_base64sha256
  policy_json = data.aws_iam_policy_document.pagos.json
  routes = [
    "GET /t/{token}",
    "POST /t/{token}/pay",
    "POST /t/{token}/qr",
    "POST /webhooks/pey",
    "GET /internal/tickets/{ticketId}",
    "POST /demo/tickets",
    "POST /demo/tickets/{token}",
    "GET /demo/tickets/{token}",
    "GET /health",
  ]
  # With a custom domain the QR host is the only entry point.
  disable_execute_api_endpoint = local.custom

  environment = merge(local.tariff_env, {
    TABLE_NAME                   = aws_dynamodb_table.pagos.name
    PUBLIC_BASE_URL              = local.custom ? "https://${var.domain_name}" : local.web == 1 ? "https://${var.web_domain}" : ""
    CHARGE_DIVISOR               = tostring(var.charge_divisor)
    DEMO_ENABLED                 = var.demo_enabled ? "1" : "0"
    PEY_API_URL                  = "https://api.pey.mx"
    PEY_API_KEY_PARAMETER        = aws_ssm_parameter.pey_api_key.name
    PEY_WEBHOOK_SECRET_PARAMETER = aws_ssm_parameter.pey_webhook_secret.name
    TICKET_SIGNING_KEY_PARAMETER = aws_ssm_parameter.ticket_signing_key.name
    INTERNAL_API_KEY_PARAMETER   = aws_ssm_parameter.internal_api_key.name
  })

  log_retention_days = var.log_retention_days
  throttle_rate      = var.api_throttle_rate
  throttle_burst     = var.api_throttle_burst
}
