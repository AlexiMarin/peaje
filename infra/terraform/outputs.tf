output "pagos_url" {
  description = "Component pey. Base URL printed in the QR (https://<host>/t/<token>)."
  value       = local.pagos_public_url
}

output "pey_webhook_url" {
  description = "Set this URL as the webhook of the API key in portal.pey.mx."
  value       = "${local.pagos_api_url}/webhooks/pey"
}

output "core_url" {
  description = "Component core. Entry/exit stations call POST /tickets and POST /exit (in production: LAN server)."
  value       = module.core.api_endpoint
}

output "resource_groups" {
  description = "Resource Groups by Component tag."
  value       = { for key, group in aws_resourcegroups_group.component : key => group.name }
}

output "ssm_parameters" {
  value = {
    pey_api_key        = aws_ssm_parameter.pey_api_key.name
    pey_webhook_secret = aws_ssm_parameter.pey_webhook_secret.name
    station_key        = aws_ssm_parameter.station_key.name
    ticket_signing_key = aws_ssm_parameter.ticket_signing_key.name
    internal_api_key   = aws_ssm_parameter.internal_api_key.name
  }
}

output "station_key" {
  description = "Bearer key of the entry/exit stations."
  value       = random_password.station_key.result
  sensitive   = true
}
