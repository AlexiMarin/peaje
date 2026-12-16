# Component = core. In production this runs on the parking lot's local network (deploy/local, image peaje-core).
# In the AWS demo it is a Lambda so the laptop acting as entry/exit station can reach it.

resource "aws_dynamodb_table" "core" {
  name                        = "${local.name}-core"
  billing_mode                = "PAY_PER_REQUEST"
  hash_key                    = "pk"
  deletion_protection_enabled = var.table_deletion_protection
  tags                        = { Component = "core" }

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

resource "random_password" "station_key" {
  length  = 48
  special = false
}

resource "aws_ssm_parameter" "station_key" {
  name  = "${local.ssm_path}/station-key"
  type  = "SecureString"
  value = random_password.station_key.result
  tags  = { Component = "core" }
}

data "aws_iam_policy_document" "core" {
  source_policy_documents = [data.aws_iam_policy_document.decrypt_ssm.json]

  statement {
    sid       = "Tickets"
    actions   = ["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:UpdateItem"]
    resources = [aws_dynamodb_table.core.arn]
  }

  statement {
    sid     = "Secrets"
    actions = ["ssm:GetParameter"]
    resources = [
      aws_ssm_parameter.station_key.arn,
      aws_ssm_parameter.ticket_signing_key.arn,
      aws_ssm_parameter.internal_api_key.arn,
    ]
  }
}

module "core" {
  source = "./modules/service"

  name        = "${local.name}-core"
  component   = "core"
  handler     = "peaje.core.handler.handler"
  zip_path    = data.archive_file.backend.output_path
  zip_hash    = data.archive_file.backend.output_base64sha256
  policy_json = data.aws_iam_policy_document.core.json
  routes      = ["POST /tickets", "POST /exit", "GET /health"]

  environment = merge(local.tariff_env, {
    TABLE_NAME                   = aws_dynamodb_table.core.name
    STATION_KEY_PARAMETER        = aws_ssm_parameter.station_key.name
    TICKET_SIGNING_KEY_PARAMETER = aws_ssm_parameter.ticket_signing_key.name
    INTERNAL_API_KEY_PARAMETER   = aws_ssm_parameter.internal_api_key.name
    PAGOS_PUBLIC_URL             = local.pagos_public_url
    PAGOS_INTERNAL_URL           = local.pagos_api_url
  })

  log_retention_days = var.log_retention_days
  throttle_rate      = var.api_throttle_rate
  throttle_burst     = var.api_throttle_burst
}
