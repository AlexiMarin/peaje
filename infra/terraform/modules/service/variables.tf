variable "name" {
  type        = string
  description = "Resource name prefix, e.g. peaje-dev-pagos."
}

variable "component" {
  type        = string
  description = "Value of the Component tag (core, pey)."
}

variable "handler" {
  type = string
}

variable "zip_path" {
  type = string
}

variable "zip_hash" {
  type = string
}

variable "environment" {
  type    = map(string)
  default = {}
}

variable "routes" {
  type = list(string)
}

variable "policy_json" {
  type        = string
  description = "Extra IAM policy for the function (data access, secrets)."
}

variable "log_retention_days" {
  type = number
}

variable "throttle_rate" {
  type = number
}

variable "throttle_burst" {
  type = number
}

variable "disable_execute_api_endpoint" {
  type    = bool
  default = false
}

variable "timeout" {
  type    = number
  default = 20
}
