# The instance: Amazon Linux 2023 on Graviton, Docker plus Compose, nothing else.
# The app is started by the Deploy workflow (deploy/deploy.sh over SSM), not here.

data "aws_ssm_parameter" "al2023_arm64" {
  name = "/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-arm64"
}

resource "aws_iam_role" "instance" {
  name = "${local.name}-instance"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "ec2.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })
}

resource "aws_iam_role_policy_attachment" "ssm_core" {
  role       = aws_iam_role.instance.name
  policy_arn = "arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore"
}

resource "aws_iam_role_policy" "instance" {
  name = "app"
  role = aws_iam_role.instance.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid      = "EcrLogin"
        Effect   = "Allow"
        Action   = "ecr:GetAuthorizationToken"
        Resource = "*"
      },
      {
        Sid    = "EcrPull"
        Effect = "Allow"
        Action = [
          "ecr:BatchGetImage",
          "ecr:GetDownloadUrlForLayer",
          "ecr:BatchCheckLayerAvailability",
        ]
        Resource = [for r in aws_ecr_repository.app : r.arn]
      },
      {
        Sid      = "ReadSecrets"
        Effect   = "Allow"
        Action   = "ssm:GetParameter"
        Resource = "arn:aws:ssm:${var.region}:${local.account_id}:parameter/stepsolve/*"
      },
      {
        Sid      = "DecryptSecrets"
        Effect   = "Allow"
        Action   = "kms:Decrypt"
        Resource = "*"
        Condition = {
          StringEquals = { "kms:ViaService" = "ssm.${var.region}.amazonaws.com" }
        }
      },
      {
        Sid      = "ReadDeployFiles"
        Effect   = "Allow"
        Action   = "s3:GetObject"
        Resource = "${aws_s3_bucket.ops.arn}/deploy/*"
      },
      {
        Sid      = "ListDeployFiles"
        Effect   = "Allow"
        Action   = "s3:ListBucket"
        Resource = aws_s3_bucket.ops.arn
        Condition = {
          StringLike = { "s3:prefix" = ["deploy/*"] }
        }
      },
      {
        # Nightly: the Postgres backup, and the day's usage events (phase 9).
        Sid    = "WriteBackups"
        Effect = "Allow"
        Action = "s3:PutObject"
        Resource = [
          "${aws_s3_bucket.ops.arn}/backups/*",
          "${aws_s3_bucket.ops.arn}/analytics/*",
        ]
      },
      {
        # The API sends jobs and checks the queue's depth; the worker receives, retries
        # and deletes them, and sends AI requests; the AI service receives those and
        # sends check jobs. The dead-letter queue is left to people.
        Sid    = "SolveQueue"
        Effect = "Allow"
        Action = [
          "sqs:GetQueueUrl",
          "sqs:GetQueueAttributes",
          "sqs:SendMessage",
          "sqs:ReceiveMessage",
          "sqs:DeleteMessage",
          "sqs:ChangeMessageVisibility",
        ]
        Resource = [aws_sqs_queue.jobs.arn, aws_sqs_queue.ai.arn]
      },
      {
        Sid    = "JobState"
        Effect = "Allow"
        Action = [
          "dynamodb:GetItem",
          "dynamodb:PutItem",
          "dynamodb:UpdateItem",
          "dynamodb:DeleteItem",
          "dynamodb:DescribeTable",
        ]
        Resource = aws_dynamodb_table.jobs.arn
      },
      {
        # Phase 7: Claude Haiku 5.5 through Claude in Amazon Bedrock (the bedrock-mantle
        # endpoint), which authorizes calls on the account's projects. The app names the
        # model (LLM_MODEL) and caps its own spending; AWS Budgets watches the bill.
        Sid      = "ProposeMethods"
        Effect   = "Allow"
        Action   = ["bedrock-mantle:CreateInference", "bedrock-mantle:Get*", "bedrock-mantle:List*"]
        Resource = "arn:aws:bedrock-mantle:${var.region}:${local.account_id}:project/*"
      },
      {
        # Accepting the model's terms through Bedrock on first use, as AWS's own
        # AmazonBedrockMantleInferenceAccess policy allows, and only through Bedrock.
        Sid      = "ModelSubscription"
        Effect   = "Allow"
        Action   = ["aws-marketplace:Subscribe", "aws-marketplace:ViewSubscriptions"]
        Resource = "*"
        Condition = {
          StringEquals = { "aws:CalledViaLast" = "bedrock-mantle.amazonaws.com" }
        }
      },
      {
        # Embeddings for the textbook corpus and for each new problem: one model only.
        Sid      = "Embed"
        Effect   = "Allow"
        Action   = "bedrock:InvokeModel"
        Resource = "arn:aws:bedrock:${var.embed_region}::foundation-model/amazon.titan-embed-text-v2:0"
      },
      {
        # Phase 8: spoken problems. Live transcription only (it stores nothing), and AWS
        # offers no narrower resource for it. The app caps the minutes per month.
        Sid      = "Transcribe"
        Effect   = "Allow"
        Action   = "transcribe:StartStreamTranscriptionWebSocket"
        Resource = "*"
      },
      {
        # Phase 8: the backup image reader (ocr.tf). Harmless while it doesn't exist.
        Sid      = "InvokeOcr"
        Effect   = "Allow"
        Action   = "lambda:InvokeFunction"
        Resource = "arn:aws:lambda:${var.region}:${local.account_id}:function:${local.name}-ocr"
      },
    ]
  })
}

resource "aws_iam_instance_profile" "instance" {
  name = "${local.name}-instance"
  role = aws_iam_role.instance.name
}

resource "aws_instance" "app" {
  ami                    = data.aws_ssm_parameter.al2023_arm64.value
  instance_type          = var.instance_type
  subnet_id              = aws_subnet.public.id
  vpc_security_group_ids = [aws_security_group.app.id]
  iam_instance_profile   = aws_iam_instance_profile.instance.name
  user_data              = file("${path.module}/user_data.sh")

  dynamic "instance_market_options" {
    for_each = var.use_spot ? [1] : []
    content {
      market_type = "spot"
      spot_options {
        spot_instance_type             = "persistent"
        instance_interruption_behavior = "stop"
      }
    }
  }

  root_block_device {
    volume_type           = "gp3"
    volume_size           = var.root_volume_gb
    encrypted             = true
    delete_on_termination = true
  }

  metadata_options {
    http_tokens = "required" # IMDSv2 only
    # 2 lets the app's containers (one hop further, behind Docker's bridge) get the
    # instance role's credentials for SQS and DynamoDB. The solver itself still can't:
    # its sandbox forbids opening sockets (stepsolve_sandbox.seccomp).
    http_put_response_hop_limit = 2
  }

  credit_specification {
    cpu_credits = "standard" # never bill for burst beyond the earned credits
  }

  tags = { Name = local.name }

  lifecycle {
    # A newer AMI shouldn't replace a running server; replace it on purpose with
    # `terraform apply -replace=aws_instance.app`.
    ignore_changes = [ami, user_data]
  }
}

# A fixed address: CloudFront's origin is this name, and it survives Spot stop/start.
# (An attached Elastic IP costs the same as any public IPv4 address.)
resource "aws_eip" "app" {
  domain   = "vpc"
  instance = aws_instance.app.id
  tags     = { Name = local.name }
}
