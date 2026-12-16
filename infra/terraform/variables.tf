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
  description = "Cloudflare zone that holds domain_name, e.g. nuestrodominio.example. Required when domain_name or web_domain is set."

  validation {
    condition = alltrue([
      for host in [var.domain_name, var.web_domain] :
      host == "" || (var.cloudflare_zone != "" && endswith(host, var.cloudflare_zone))
    ])
    error_message = "Set cloudflare_zone to the zone that contains domain_name and web_domain."
  }
}

variable "web_domain" {
  type        = string
  default     = ""
  description = "Host of the public landing (demo/), e.g. peaje.nuestrodominio.example. Empty does not create it."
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

# --- Demo ---------------------------------------------------------------------------------------

variable "charge_divisor" {
  type        = number
  default     = 1
  description = "Charge this many times less than the fee. 1000 shows $20.00 and charges $0.02. Keep 1 in production."

  validation {
    condition     = var.charge_divisor >= 1 && floor(var.charge_divisor) == var.charge_divisor
    error_message = "charge_divisor must be an integer of 1 or more."
  }
}

variable "demo_enabled" {
  type        = bool
  default     = false
  description = "Let the public landing issue real tickets with a simulated clock. Never in a real parking lot."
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
