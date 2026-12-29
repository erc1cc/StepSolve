variable "region" {
  description = "AWS region for everything except the CloudFront certificate."
  type        = string
  default     = "us-west-2"
}

variable "github_repo" {
  description = "The GitHub repository allowed to deploy, as owner/name."
  type        = string
  validation {
    condition     = can(regex("^[A-Za-z0-9_.@-]+/[A-Za-z0-9_.@-]+$", var.github_repo))
    error_message = "Use the form owner/name, for example octocat/stepsolve."
  }
}

variable "alert_email" {
  description = "Where AWS Budgets sends the $8 and $12 alerts."
  type        = string
}

variable "monthly_budget_usd" {
  description = "Budget the alerts are measured against (80% and 120% of it)."
  type        = number
  default     = 10
}

variable "instance_type" {
  description = "Graviton (arm64) instance. t4g.micro has 1 GiB, enough for this stack."
  type        = string
  default     = "t4g.micro"
}

variable "use_spot" {
  description = "Run the instance on Spot (about a third of the price). If AWS reclaims the capacity the instance stops and starts again later, keeping its disk and address."
  type        = bool
  default     = true
}

variable "root_volume_gb" {
  description = "Root disk size. Images, Postgres and logs fit in 12 GiB."
  type        = number
  default     = 12
}

variable "domain_name" {
  description = "Optional custom domain (e.g. stepsolve.example.com) whose Route 53 hosted zone is in this account. Empty: use the cloudfront.net address."
  type        = string
  default     = ""
}

variable "hosted_zone_name" {
  description = "Route 53 hosted zone for domain_name (e.g. example.com). Needed only with domain_name."
  type        = string
  default     = ""
}

variable "ocr_image_tag" {
  description = "Image tag of the self-hosted image reader (phase 8), as the Deploy workflow's ocr job prints it. Empty: no function, and pictures are read by Claude only."
  type        = string
  default     = ""
}

variable "embed_region" {
  description = "Region for Amazon Titan Text Embeddings V2 (phase 7). Same region as the server and the Bedrock project, which can't use other regions."
  type        = string
  default     = "us-east-2"
}

variable "demo_fleet_tag" {
  description = "Image tag (a deployed commit) for the demo fleet of phase 10. Empty: no fleet. `make fleet-on` sets it for one apply; leave it out of terraform.tfvars, so that any ordinary apply turns the fleet off."
  type        = string
  default     = ""
}
