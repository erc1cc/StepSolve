# The demo fleet (phase 10, optional): extra solver machines on Fargate, to show that more
# of them clear a queue faster. Off unless demo_fleet_tag is set; off means none of this
# exists. `make fleet-demo` starts the machines, measures, and stops them again.
#
# Fargate allows neither CAP_SYS_ADMIN nor privileged containers, so there the sandbox has
# rlimits and seccomp but no cgroups. That is fine for our own test problems and not good
# enough for a stranger's: the fleet therefore has a queue and a table of its own, and its
# role reaches nothing else. Students' problems never go there.

locals {
  fleet = var.demo_fleet_tag == "" ? 0 : 1
}

resource "aws_sqs_queue" "demo_dlq" {
  count                     = local.fleet
  name                      = "${local.name}-demo-dlq"
  message_retention_seconds = 86400
  sqs_managed_sse_enabled   = true
}

resource "aws_sqs_queue" "demo" {
  count                      = local.fleet
  name                       = "${local.name}-demo"
  visibility_timeout_seconds = 30
  message_retention_seconds  = 3600
  sqs_managed_sse_enabled    = true
  redrive_policy = jsonencode({
    deadLetterTargetArn = aws_sqs_queue.demo_dlq[0].arn
    maxReceiveCount     = 3
  })
}

resource "aws_dynamodb_table" "demo" {
  count        = local.fleet
  name         = "${local.name}-demo"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "id"
  attribute {
    name = "id"
    type = "S"
  }
  ttl {
    attribute_name = "expires_at"
    enabled        = true
  }
}

resource "aws_ecs_cluster" "demo" {
  count = local.fleet
  name  = "${local.name}-demo"
}

resource "aws_cloudwatch_log_group" "demo" {
  count             = local.fleet
  name              = "/ecs/${local.name}-demo"
  retention_in_days = 7
}

# Nothing may connect in; out only for AWS's own services, over HTTPS.
resource "aws_security_group" "demo" {
  count       = local.fleet
  name        = "${local.name}-demo"
  description = "Demo fleet: no way in, HTTPS out"
  vpc_id      = aws_vpc.main.id

  egress {
    description = "ECR, SQS, DynamoDB and CloudWatch"
    from_port   = 443
    to_port     = 443
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

data "aws_iam_policy_document" "demo_assume" {
  count = local.fleet
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["ecs-tasks.amazonaws.com"]
    }
  }
}

# For Fargate itself: pull the worker's image, write its logs.
resource "aws_iam_role" "demo_start" {
  count              = local.fleet
  name               = "${local.name}-demo-start"
  assume_role_policy = data.aws_iam_policy_document.demo_assume[0].json
}

resource "aws_iam_role_policy" "demo_start" {
  count = local.fleet
  name  = "start"
  role  = aws_iam_role.demo_start[0].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = "ecr:GetAuthorizationToken"
        Resource = "*"
      },
      {
        Effect = "Allow"
        Action = [
          "ecr:BatchGetImage",
          "ecr:GetDownloadUrlForLayer",
          "ecr:BatchCheckLayerAvailability",
        ]
        Resource = aws_ecr_repository.app["worker"].arn
      },
      {
        Effect   = "Allow"
        Action   = ["logs:CreateLogStream", "logs:PutLogEvents"]
        Resource = "${aws_cloudwatch_log_group.demo[0].arn}:*"
      },
    ]
  })
}

# For the worker: the demo queue and table, and nothing of the live site.
resource "aws_iam_role" "demo" {
  count              = local.fleet
  name               = "${local.name}-demo"
  assume_role_policy = data.aws_iam_policy_document.demo_assume[0].json
}

resource "aws_iam_role_policy" "demo" {
  count = local.fleet
  name  = "demo-queue"
  role  = aws_iam_role.demo[0].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect = "Allow"
        Action = [
          "sqs:GetQueueUrl",
          "sqs:ReceiveMessage",
          "sqs:DeleteMessage",
          "sqs:ChangeMessageVisibility",
        ]
        Resource = aws_sqs_queue.demo[0].arn
      },
      {
        Effect   = "Allow"
        Action   = ["dynamodb:GetItem", "dynamodb:UpdateItem"]
        Resource = aws_dynamodb_table.demo[0].arn
      },
    ]
  })
}

resource "aws_ecs_task_definition" "demo" {
  count                    = local.fleet
  family                   = "${local.name}-demo"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = 1024
  memory                   = 2048
  execution_role_arn       = aws_iam_role.demo_start[0].arn
  task_role_arn            = aws_iam_role.demo[0].arn

  runtime_platform {
    operating_system_family = "LINUX"
    cpu_architecture        = "ARM64"
  }

  container_definitions = jsonencode([{
    name                   = "worker"
    image                  = "${aws_ecr_repository.app["worker"].repository_url}:${var.demo_fleet_tag}"
    essential              = true
    user                   = "10001" # never root: there are no cgroups to set up
    readonlyRootFilesystem = true
    linuxParameters        = { capabilities = { drop = ["ALL"] } }
    # Keep in step with DOCKER_ENV in scripts/fleet_demo.py.
    environment = [
      { name = "AWS_DEFAULT_REGION", value = var.region },
      { name = "QUEUE_NAME", value = aws_sqs_queue.demo[0].name },
      { name = "JOBS_TABLE", value = aws_dynamodb_table.demo[0].name },
      { name = "REDIS_URL", value = "none" },
      { name = "AI", value = "off" },
      { name = "POOL_SIZE", value = "2" },
      { name = "EXIT_WHEN_IDLE_S", value = "300" }, # even if nobody stops it
    ]
    logConfiguration = {
      logDriver = "awslogs"
      options = {
        awslogs-group         = aws_cloudwatch_log_group.demo[0].name
        awslogs-region        = var.region
        awslogs-stream-prefix = "fleet"
      }
    }
  }])
}
