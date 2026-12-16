# Component = web. Optional public landing (demo/): private S3 bucket behind CloudFront, with DNS in Cloudflare.
# /t/* (the QR) and /demo/* go to pagos, so tickets use the same short domain. `make web` uploads the files.

locals {
  web      = var.web_domain != "" ? 1 : 0
  web_tags = { Component = "web" }
}

data "aws_caller_identity" "current" {}

data "cloudflare_zone" "web" {
  count = local.web
  filter = {
    name = var.cloudflare_zone
  }
}

resource "aws_s3_bucket" "web" {
  count  = local.web
  bucket = "${local.name}-web-${data.aws_caller_identity.current.account_id}"
  tags   = local.web_tags
}

resource "aws_s3_bucket_public_access_block" "web" {
  count                   = local.web
  bucket                  = aws_s3_bucket.web[0].id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

data "aws_iam_policy_document" "web" {
  count = local.web
  statement {
    actions   = ["s3:GetObject"]
    resources = ["${aws_s3_bucket.web[0].arn}/*"]
    principals {
      type        = "Service"
      identifiers = ["cloudfront.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "AWS:SourceArn"
      values   = [aws_cloudfront_distribution.web[0].arn]
    }
  }
}

resource "aws_s3_bucket_policy" "web" {
  count  = local.web
  bucket = aws_s3_bucket.web[0].id
  policy = data.aws_iam_policy_document.web[0].json
}

# CloudFront only accepts certificates from us-east-1.
resource "aws_acm_certificate" "web" {
  count             = local.web
  region            = "us-east-1"
  domain_name       = var.web_domain
  validation_method = "DNS"
  tags              = local.web_tags

  lifecycle {
    create_before_destroy = true
  }
}

resource "cloudflare_dns_record" "web_validation" {
  for_each = local.web == 1 ? {
    for option in aws_acm_certificate.web[0].domain_validation_options : option.domain_name => option
  } : {}
  zone_id = data.cloudflare_zone.web[0].zone_id
  name    = trimsuffix(each.value.resource_record_name, ".")
  type    = each.value.resource_record_type
  content = trimsuffix(each.value.resource_record_value, ".")
  ttl     = 60
  proxied = false
}

resource "aws_acm_certificate_validation" "web" {
  count                   = local.web
  region                  = "us-east-1"
  certificate_arn         = aws_acm_certificate.web[0].arn
  validation_record_fqdns = [for record in cloudflare_dns_record.web_validation : record.name]
}

resource "aws_cloudfront_origin_access_control" "web" {
  count                             = local.web
  name                              = "${local.name}-web"
  origin_access_control_origin_type = "s3"
  signing_behavior                  = "always"
  signing_protocol                  = "sigv4"
}

resource "aws_cloudfront_distribution" "web" {
  count               = local.web
  enabled             = true
  is_ipv6_enabled     = true
  comment             = "${local.name} landing"
  default_root_object = "index.html"
  aliases             = [var.web_domain]
  price_class         = "PriceClass_100"
  tags                = local.web_tags

  origin {
    origin_id                = "s3"
    domain_name              = aws_s3_bucket.web[0].bucket_regional_domain_name
    origin_access_control_id = aws_cloudfront_origin_access_control.web[0].id
  }

  default_cache_behavior {
    target_origin_id       = "s3"
    viewer_protocol_policy = "redirect-to-https"
    allowed_methods        = ["GET", "HEAD"]
    cached_methods         = ["GET", "HEAD"]
    compress               = true
    # AWS managed policies: CachingOptimized and SecurityHeadersPolicy.
    cache_policy_id            = "658327ea-f89d-4fab-a63d-7e88639e58f6"
    response_headers_policy_id = "67f7725c-6f97-4210-82d7-5512b31e9d03"
  }

  origin {
    origin_id   = "pagos"
    domain_name = trimprefix(local.pagos_api_url, "https://")

    custom_origin_config {
      http_port              = 80
      https_port             = 443
      origin_protocol_policy = "https-only"
      origin_ssl_protocols   = ["TLSv1.2"]
    }
  }

  dynamic "ordered_cache_behavior" {
    for_each = ["/t/*", "/demo/*"]
    content {
      path_pattern           = ordered_cache_behavior.value
      target_origin_id       = "pagos"
      viewer_protocol_policy = "redirect-to-https"
      allowed_methods        = ["DELETE", "GET", "HEAD", "OPTIONS", "PATCH", "POST", "PUT"]
      cached_methods         = ["GET", "HEAD"]
      # AWS managed policies: CachingDisabled and AllViewerExceptHostHeader.
      cache_policy_id          = "4135ea2d-6df8-44a3-9df3-4b5a84be39ad"
      origin_request_policy_id = "b689b0a8-53d0-40ab-baf2-68738e2966ac"
    }
  }

  viewer_certificate {
    acm_certificate_arn      = aws_acm_certificate_validation.web[0].certificate_arn
    ssl_support_method       = "sni-only"
    minimum_protocol_version = "TLSv1.2_2021"
  }

  restrictions {
    geo_restriction {
      restriction_type = "none"
    }
  }
}

resource "cloudflare_dns_record" "web" {
  count   = local.web
  zone_id = data.cloudflare_zone.web[0].zone_id
  name    = var.web_domain
  type    = "CNAME"
  content = aws_cloudfront_distribution.web[0].domain_name
  ttl     = 300
  proxied = false
}

output "web_url" {
  description = "Component web. Public landing."
  value       = local.web == 1 ? "https://${var.web_domain}" : ""
}

output "web_bucket" {
  value = local.web == 1 ? aws_s3_bucket.web[0].id : ""
}

output "web_distribution_id" {
  value = local.web == 1 ? aws_cloudfront_distribution.web[0].id : ""
}
