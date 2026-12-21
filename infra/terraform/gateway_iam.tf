# IAM role that AgentCore Gateway assumes to call the tools Lambda.
# The Gateway itself is created by scripts/setup_gateway.py (see docs/adr note), using this role.

data "aws_caller_identity" "current" {}

data "aws_iam_policy_document" "gateway_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["bedrock-agentcore.amazonaws.com"]
    }
    # Only AgentCore acting for THIS account may assume the role (confused-deputy protection).
    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [data.aws_caller_identity.current.account_id]
    }
    condition {
      test     = "ArnLike"
      variable = "aws:SourceArn"
      values   = ["arn:aws:bedrock-agentcore:${var.region}:${data.aws_caller_identity.current.account_id}:*"]
    }
  }
}

resource "aws_iam_role" "gateway" {
  name                 = "${local.prefix}-gateway-role"
  permissions_boundary = aws_iam_policy.workload_boundary.arn
  assume_role_policy   = data.aws_iam_policy_document.gateway_assume.json
}

# The Gateway may invoke exactly one function: the tools Lambda.
data "aws_iam_policy_document" "gateway" {
  statement {
    sid     = "InvokeToolsLambda"
    actions = ["lambda:InvokeFunction"]
    # Built from known values, NOT aws_lambda_function.tools.arn: referencing the function made
    # Terraform defer this document whenever the code changed, so every code deploy showed this
    # policy as "removed -> known after apply" although it never actually changed (Lesson 6B).
    resources = ["arn:aws:lambda:${var.region}:${data.aws_caller_identity.current.account_id}:function:${local.prefix}-tools"]
  }
}

resource "aws_iam_role_policy" "gateway" {
  name   = "invoke-tools-lambda"
  role   = aws_iam_role.gateway.id
  policy = data.aws_iam_policy_document.gateway.json
}

# Resource-based permission on the function, naming the gateway role as the only extra caller.
resource "aws_lambda_permission" "gateway" {
  statement_id  = "AllowAgentCoreGatewayRole"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.tools.function_name
  principal     = aws_iam_role.gateway.arn
}

output "gateway_role_arn" {
  value = aws_iam_role.gateway.arn
}
