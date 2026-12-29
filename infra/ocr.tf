# The self-hosted image reader (phase 8, optional): an open-source model in a Lambda. The
# API calls it only when Claude can't read a picture (over the monthly cap, or down).
#
# A Lambda can't be created before its image exists, so this takes two steps: apply once
# (which makes the ECR repository), let the Deploy workflow push the image, then set
# ocr_image_tag and apply again. Without the second step everything else works.
#
# It costs nothing while idle, and Lambda's free tier covers thousands of pictures a month.

locals {
  ocr = var.ocr_image_tag == "" ? 0 : 1
}

resource "aws_iam_role" "ocr" {
  count = local.ocr
  name  = "${local.name}-ocr"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "lambda.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })
}

resource "aws_cloudwatch_log_group" "ocr" {
  count             = local.ocr
  name              = "/aws/lambda/${local.name}-ocr"
  retention_in_days = 14
}

# Its logs, and nothing else.
resource "aws_iam_role_policy" "ocr" {
  count = local.ocr
  name  = "logs"
  role  = aws_iam_role.ocr[0].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow"
      Action   = ["logs:CreateLogStream", "logs:PutLogEvents"]
      Resource = "${aws_cloudwatch_log_group.ocr[0].arn}:*"
    }]
  })
}

resource "aws_lambda_function" "ocr" {
  count         = local.ocr
  function_name = "${local.name}-ocr"
  role          = aws_iam_role.ocr[0].arn
  package_type  = "Image"
  image_uri     = "${aws_ecr_repository.app["ocr"].repository_url}:${var.ocr_image_tag}"
  architectures = ["arm64"]
  memory_size   = 3008 # CPU comes with memory: about two cores. New accounts stop here.
  timeout       = 30
  depends_on    = [aws_iam_role_policy.ocr]
}
