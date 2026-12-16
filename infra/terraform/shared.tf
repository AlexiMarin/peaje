# Shared by core and pagos: the code bundle, the key that signs tickets and the key core uses to ask pagos.

locals {
  name     = "${var.project}-${var.stage}"
  ssm_path = "/${var.project}/${var.stage}"
  tariff_env = {
    TIMEZONE                = var.timezone
    EXIT_GRACE_MINUTES      = tostring(var.exit_grace_minutes)
    TARIFF_FREE_MINUTES     = tostring(var.tariff_free_minutes)
    TARIFF_FRACTION_MINUTES = tostring(var.tariff_fraction_minutes)
    TARIFF_FRACTION_CENTS   = tostring(var.tariff_fraction_cents)
    TARIFF_DAILY_MAX_CENTS  = tostring(var.tariff_daily_max_cents)
  }
}

# One zip with the whole package; each Lambda only imports its own part (peaje.core or peaje.pagos).
data "archive_file" "backend" {
  type        = "zip"
  source_dir  = "${path.module}/../../backend/src"
  output_path = "${path.module}/.build/backend.zip"
  excludes    = ["**/__pycache__/**", "**/*.pyc"]
}

resource "random_password" "ticket_signing_key" {
  length  = 48
  special = false
}

resource "aws_ssm_parameter" "ticket_signing_key" {
  name  = "${local.ssm_path}/ticket-signing-key"
  type  = "SecureString"
  value = random_password.ticket_signing_key.result
  tags  = { Component = "shared" }
}

resource "random_password" "internal_api_key" {
  length  = 48
  special = false
}

resource "aws_ssm_parameter" "internal_api_key" {
  name  = "${local.ssm_path}/internal-api-key"
  type  = "SecureString"
  value = random_password.internal_api_key.result
  tags  = { Component = "shared" }
}

data "aws_iam_policy_document" "decrypt_ssm" {
  statement {
    sid       = "DecryptSecrets"
    actions   = ["kms:Decrypt"]
    resources = ["*"]
    condition {
      test     = "StringEquals"
      variable = "kms:ViaService"
      values   = ["ssm.${var.aws_region}.amazonaws.com"]
    }
  }
}
