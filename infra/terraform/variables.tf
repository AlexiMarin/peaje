variable "aws_region" {
  type    = string
  default = "mx-central-1"
}

variable "aws_profile" {
  type        = string
  default     = null
  description = "AWS CLI profile. Null uses the default credential chain."
}

variable "project" {
  type    = string
  default = "peaje"
}

variable "stage" {
  type    = string
  default = "dev"
}

# --- Public domain (optional) ---------------------------------------------------------------

variable "domain_name" {
  type        = string
  default     = ""
  description = "Public host printed in the QR, e.g. pago.nuestrodominio.example. Empty uses the API Gateway URL."
}

variable "cloudflare_zone" {
  type        = string
  default     = ""
  description = "Cloudflare zone that holds domain_name, e.g. nuestrodominio.example. Required when domain_name is set."

  validation {
    condition     = var.domain_name == "" || (var.cloudflare_zone != "" && endswith(var.domain_name, var.cloudflare_zone))
    error_message = "Set cloudflare_zone to the zone that contains domain_name."
  }
}

# --- Fee schedule (MXN cents) ----------------------------------------------------------------

variable "tariff_free_minutes" {
  type        = number
  default     = 15
  description = "Minutes with no charge after the ticket is printed."
}

variable "tariff_fraction_minutes" {
  type        = number
  default     = 60
  description = "Every started block of this many minutes is charged (60 = per started hour)."
}

variable "tariff_fraction_cents" {
  type        = number
  default     = 2000
  description = "Price of each block, in cents (2000 = $20.00 MXN)."
}

variable "tariff_daily_max_cents" {
  type        = number
  default     = 20000
  description = "Maximum per 24 hours, in cents. 0 disables the cap."
}

variable "exit_grace_minutes" {
  type        = number
  default     = 15
  description = "Minutes a paid ticket has to leave."
}

variable "timezone" {
  type    = string
  default = "America/Tijuana"
}

# --- Operations ------------------------------------------------------------------------------

variable "log_retention_days" {
  type    = number
  default = 30
}

variable "table_deletion_protection" {
  type    = bool
  default = false
}

variable "api_throttle_rate" {
  type        = number
  default     = 20
  description = "Steady requests per second allowed by the API (protects pey and the bill from abuse)."
}

variable "api_throttle_burst" {
  type    = number
  default = 50
}
