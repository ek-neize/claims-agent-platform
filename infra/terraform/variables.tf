variable "region" {
  description = "AWS Region for all resources (data residency: Canada)"
  type        = string
  default     = "ca-central-1"
}

variable "environment" {
  description = "Environment name used in resource names, e.g. dev or staging"
  type        = string
  default     = "dev"
}
