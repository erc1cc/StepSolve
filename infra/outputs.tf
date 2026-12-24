output "site_url" {
  description = "Where StepSolve is served."
  value       = local.use_domain ? "https://${var.domain_name}" : "https://${aws_cloudfront_distribution.main.domain_name}"
}

output "instance_id" {
  value = aws_instance.app.id
}

output "github_variables" {
  description = "Repository variables for the Deploy workflow (Settings > Secrets and variables > Actions > Variables)."
  value = {
    AWS_REGION      = var.region
    AWS_ROLE_ARN    = aws_iam_role.deploy.arn
    ECR_REGISTRY    = "${local.account_id}.dkr.ecr.${var.region}.amazonaws.com"
    SITE_BUCKET     = aws_s3_bucket.site.bucket
    OPS_BUCKET      = aws_s3_bucket.ops.bucket
    DISTRIBUTION_ID = aws_cloudfront_distribution.main.id
    INSTANCE_ID     = aws_instance.app.id
    SITE_URL        = local.use_domain ? "https://${var.domain_name}" : "https://${aws_cloudfront_distribution.main.domain_name}"
  }
}
