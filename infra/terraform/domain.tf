# Optional custom domain for pagos (the host printed in the QR), with DNS in Cloudflare. Component = pey.
# Regional ACM certificate in the same region as the HTTP API, validated by DNS.

data "cloudflare_zone" "main" {
  count = local.custom ? 1 : 0
  filter = {
    name = var.cloudflare_zone
  }
}

resource "aws_acm_certificate" "api" {
  count             = local.custom ? 1 : 0
  domain_name       = var.domain_name
  validation_method = "DNS"
  tags              = { Component = "pey" }

  lifecycle {
    create_before_destroy = true
  }
}

resource "cloudflare_dns_record" "cert_validation" {
  for_each = local.custom ? {
    for option in aws_acm_certificate.api[0].domain_validation_options : option.domain_name => option
  } : {}
  zone_id = data.cloudflare_zone.main[0].zone_id
  name    = trimsuffix(each.value.resource_record_name, ".")
  type    = each.value.resource_record_type
  content = trimsuffix(each.value.resource_record_value, ".")
  ttl     = 60
  proxied = false
}

resource "aws_acm_certificate_validation" "api" {
  count                   = local.custom ? 1 : 0
  certificate_arn         = aws_acm_certificate.api[0].arn
  validation_record_fqdns = [for record in cloudflare_dns_record.cert_validation : record.name]
}

resource "aws_apigatewayv2_domain_name" "api" {
  count       = local.custom ? 1 : 0
  domain_name = var.domain_name
  tags        = { Component = "pey" }

  domain_name_configuration {
    certificate_arn = aws_acm_certificate_validation.api[0].certificate_arn
    endpoint_type   = "REGIONAL"
    security_policy = "TLS_1_2"
  }
}

resource "aws_apigatewayv2_api_mapping" "api" {
  count       = local.custom ? 1 : 0
  api_id      = module.pagos.api_id
  domain_name = aws_apigatewayv2_domain_name.api[0].id
  stage       = module.pagos.stage_id
}

resource "cloudflare_dns_record" "api" {
  count   = local.custom ? 1 : 0
  zone_id = data.cloudflare_zone.main[0].zone_id
  name    = var.domain_name
  type    = "CNAME"
  content = aws_apigatewayv2_domain_name.api[0].domain_name_configuration[0].target_domain_name
  ttl     = 300
  proxied = false
}
