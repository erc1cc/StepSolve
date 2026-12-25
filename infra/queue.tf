# The solve-job queue and its state (phase 5). The app names these resources directly
# (QUEUE_NAME and JOBS_TABLE in deploy/compose.prod.yaml), so no new deploy variables.
#
#   API ──SendMessage──> stepsolve-jobs ──ReceiveMessage──> worker
#                             │ after 3 deliveries that never finish
#                             v
#                        stepsolve-jobs-dlq ──> alarm email
#
# Settings match packages/jobs/src/stepsolve_jobs/config.py (visibility 30 s, 3 deliveries),
# which creates the same queues on the local stand-ins.

resource "aws_sqs_queue" "jobs_dlq" {
  name                      = "${local.name}-jobs-dlq"
  message_retention_seconds = 1209600 # 14 days, the most SQS allows: time to look
  sqs_managed_sse_enabled   = true
}

resource "aws_sqs_queue" "jobs" {
  name                       = "${local.name}-jobs"
  visibility_timeout_seconds = 30   # longer than the sandbox's 10 s wall-clock limit
  message_retention_seconds  = 3600 # a job nobody took in an hour is long abandoned
  receive_wait_time_seconds  = 10   # long polling by default (the worker asks for 10 too)
  sqs_managed_sse_enabled    = true
  redrive_policy = jsonencode({
    deadLetterTargetArn = aws_sqs_queue.jobs_dlq.arn
    maxReceiveCount     = 3
  })
}

resource "aws_sqs_queue_redrive_allow_policy" "jobs_dlq" {
  queue_url = aws_sqs_queue.jobs_dlq.id
  redrive_allow_policy = jsonencode({
    redrivePermission = "byQueue"
    sourceQueueArns   = [aws_sqs_queue.jobs.arn]
  })
}

# One item per job; items delete themselves a day after creation (TTL on expires_at).
# On-demand billing: a few hundred solves a day cost well under a cent a month.
resource "aws_dynamodb_table" "jobs" {
  name         = "${local.name}-jobs"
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

  server_side_encryption {
    enabled = true # AWS-owned key: free
  }
}

# Anything in the dead-letter queue is a job that crashed the worker three times: worth
# an email. SNS asks alert_email to confirm the subscription first: click the link.
resource "aws_sns_topic" "alerts" {
  name = "${local.name}-alerts"
}

resource "aws_sns_topic_subscription" "alerts_email" {
  topic_arn = aws_sns_topic.alerts.arn
  protocol  = "email"
  endpoint  = var.alert_email
}

resource "aws_cloudwatch_metric_alarm" "dead_letters" {
  alarm_name          = "${local.name}-dead-letters"
  alarm_description   = "Solve jobs reached the dead-letter queue (see DEPLOY.md, Phase 5)."
  namespace           = "AWS/SQS"
  metric_name         = "ApproximateNumberOfMessagesVisible"
  dimensions          = { QueueName = aws_sqs_queue.jobs_dlq.name }
  statistic           = "Maximum"
  period              = 300
  evaluation_periods  = 1
  threshold           = 0
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alerts.arn]
  ok_actions          = [aws_sns_topic.alerts.arn]
}
