# Tools Lambda: get_case, list_case_documents, create_review_task.
# Build the package first:  ./scripts/build_lambda.sh

variable "tools_lambda_zip" {
  description = "Path to the built tools Lambda package"
  type        = string
  default     = "../../build/tools_lambda.zip"
}

data "aws_iam_policy_document" "lambda_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["lambda.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "tools_lambda" {
  name                 = "${local.prefix}-tools-lambda"
  permissions_boundary = aws_iam_policy.workload_boundary.arn
  assume_role_policy   = data.aws_iam_policy_document.lambda_assume.json
}

# Least privilege: read cases and users; read and conditionally write review tasks. Nothing else.
data "aws_iam_policy_document" "tools_lambda" {
  statement {
    sid       = "ReadCasesAndUsers"
    actions   = ["dynamodb:GetItem"]
    resources = [aws_dynamodb_table.cases.arn, aws_dynamodb_table.users.arn]
  }
  statement {
    sid       = "ReadAppeals"
    actions   = ["dynamodb:GetItem", "dynamodb:Query"]
    resources = [aws_dynamodb_table.appeals.arn, "${aws_dynamodb_table.appeals.arn}/index/claim_id-index"]
  }
  statement {
    sid       = "ReviewTasks"
    actions   = ["dynamodb:GetItem", "dynamodb:PutItem"]
    resources = [aws_dynamodb_table.review_tasks.arn]
  }
  statement {
    sid       = "Logs"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${aws_cloudwatch_log_group.tools_lambda.arn}:*"]
  }
}

resource "aws_iam_role_policy" "tools_lambda" {
  name   = "tools-access"
  role   = aws_iam_role.tools_lambda.id
  policy = data.aws_iam_policy_document.tools_lambda.json
}

resource "aws_cloudwatch_log_group" "tools_lambda" {
  name              = "/aws/lambda/${local.prefix}-tools"
  retention_in_days = 14 # keep costs and retained data small
}

resource "aws_lambda_function" "tools" {
  function_name    = "${local.prefix}-tools"
  description      = "Claims tools behind AgentCore Gateway (deployed by CI from main)"
  role             = aws_iam_role.tools_lambda.arn
  runtime          = "python3.12"
  architectures    = ["x86_64"]
  handler          = "agent_platform.lambda_handler.handler"
  filename         = var.tools_lambda_zip
  source_code_hash = filebase64sha256(var.tools_lambda_zip)
  timeout          = 10
  memory_size      = 256

  environment {
    variables = {
      CLAIMS_BACKEND = "dynamodb"
      CLAIMS_ENV     = var.environment
    }
  }

  depends_on = [aws_cloudwatch_log_group.tools_lambda, aws_iam_role_policy.tools_lambda]
}

output "tools_lambda_name" {
  value = aws_lambda_function.tools.function_name
}

output "tools_lambda_arn" {
  value = aws_lambda_function.tools.arn
}
