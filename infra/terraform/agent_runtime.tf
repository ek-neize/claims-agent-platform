# Code bucket and execution role for the claims intake agent on AgentCore Runtime.
# The runtime itself is created by scripts/deploy_runtime.py (same reasoning as the Gateway).

variable "kb_id" {
  description = "Bedrock Knowledge Base ID for policy retrieval"
  type        = string
  default     = "WQ7SPLEP03"
}

variable "model_profile_id" {
  description = "Bedrock inference profile used for drafting"
  type        = string
  default     = "us.anthropic.claude-sonnet-4-6"
}

locals {
  account_id   = data.aws_caller_identity.current.account_id
  runtime_name = "claims_intake_${var.environment}"
  # The us. profile routes to these foundation models; the model name is the profile ID without "us."
  model_name = replace(var.model_profile_id, "us.", "")
}

# ---------------------------------------------------------------------------
# Deployment packages (one object per release, so every release is traceable)
# ---------------------------------------------------------------------------
resource "aws_s3_bucket" "agent_code" {
  bucket = "${local.prefix}-agent-code-${local.account_id}"
}

resource "aws_s3_bucket_public_access_block" "agent_code" {
  bucket                  = aws_s3_bucket.agent_code.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_versioning" "agent_code" {
  bucket = aws_s3_bucket.agent_code.id
  versioning_configuration {
    status = "Enabled"
  }
}

# ---------------------------------------------------------------------------
# Execution role: what the running agent may do, and nothing more
# ---------------------------------------------------------------------------
data "aws_iam_policy_document" "agent_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["bedrock-agentcore.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [local.account_id]
    }
    condition {
      test     = "ArnLike"
      variable = "aws:SourceArn"
      values   = ["arn:aws:bedrock-agentcore:${var.region}:${local.account_id}:*"]
    }
  }
}

resource "aws_iam_role" "agent" {
  name                 = "${local.prefix}-agent-runtime-role"
  permissions_boundary = aws_iam_policy.workload_boundary.arn
  assume_role_policy   = data.aws_iam_policy_document.agent_assume.json
}

data "aws_iam_policy_document" "agent" {
  statement {
    sid       = "ReadDeploymentPackage"
    actions   = ["s3:GetObject", "s3:GetObjectVersion"]
    resources = ["${aws_s3_bucket.agent_code.arn}/*"]
  }
  statement {
    sid       = "Logs"
    actions   = ["logs:CreateLogGroup", "logs:DescribeLogStreams", "logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["arn:aws:logs:${var.region}:${local.account_id}:log-group:/aws/bedrock-agentcore/runtimes/*"]
  }
  statement {
    sid       = "DescribeLogGroups"
    actions   = ["logs:DescribeLogGroups"]
    resources = ["arn:aws:logs:${var.region}:${local.account_id}:log-group:*"]
  }
  statement {
    sid       = "Tracing"
    actions   = ["xray:PutTraceSegments", "xray:PutTelemetryRecords", "xray:GetSamplingRules", "xray:GetSamplingTargets"]
    resources = ["*"]
  }
  statement {
    sid       = "Metrics"
    actions   = ["cloudwatch:PutMetricData"]
    resources = ["*"]
    condition {
      test     = "StringEquals"
      variable = "cloudwatch:namespace"
      values   = ["bedrock-agentcore"]
    }
  }
  statement {
    sid = "WorkloadIdentity"
    actions = ["bedrock-agentcore:GetWorkloadAccessToken", "bedrock-agentcore:GetWorkloadAccessTokenForJWT",
    "bedrock-agentcore:GetWorkloadAccessTokenForUserId"]
    resources = [
      "arn:aws:bedrock-agentcore:${var.region}:${local.account_id}:workload-identity-directory/default",
      "arn:aws:bedrock-agentcore:${var.region}:${local.account_id}:workload-identity-directory/default/workload-identity/claims_*_${var.environment}-*",
    ]
  }
  statement {
    sid     = "DraftingModelOnly"
    actions = ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"]
    resources = [
      "arn:aws:bedrock:*:${local.account_id}:inference-profile/${var.model_profile_id}",
      "arn:aws:bedrock:*::foundation-model/${local.model_name}*",
    ]
  }
  statement {
    sid       = "PolicyRetrieval"
    actions   = ["bedrock:Retrieve"]
    resources = ["arn:aws:bedrock:${var.region}:${local.account_id}:knowledge-base/${var.kb_id}"]
  }
  statement {
    sid       = "Guardrail"
    actions   = ["bedrock:ApplyGuardrail"]
    resources = ["arn:aws:bedrock:${var.region}:${local.account_id}:guardrail/*"]
  }
  statement {
    sid       = "ToolsGateway"
    actions   = ["bedrock-agentcore:InvokeGateway"]
    resources = ["arn:aws:bedrock-agentcore:${var.region}:${local.account_id}:gateway/claims-agent-${var.environment}-gateway-*"]
  }
}

resource "aws_iam_role_policy" "agent" {
  name   = "agent-runtime-access"
  role   = aws_iam_role.agent.id
  policy = data.aws_iam_policy_document.agent.json
}

output "agent_role_arn" {
  value = aws_iam_role.agent.arn
}

output "agent_code_bucket" {
  value = aws_s3_bucket.agent_code.bucket
}

output "agent_runtime_name" {
  value = local.runtime_name
}
