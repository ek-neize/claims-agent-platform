# Lesson 6A: GitHub Actions signs in to AWS with short-lived OIDC tokens. No AWS keys stored anywhere.
#
# How it works: each workflow run gets a signed token from GitHub saying "I am repo X, on branch Y
# or a pull request". AWS checks the signature against this provider and, if the trust policy
# matches, hands out credentials that expire within the hour.

locals {
  github_repo       = "ek-neize/claims-agent-platform"
  tfstate_bucket    = "claims-agent-dev-tfstate-${data.aws_caller_identity.current.account_id}"
  tfstate_key       = "claims-agent-platform/dev/terraform.tfstate"
  oidc_host         = "token.actions.githubusercontent.com"
}

# The account already had a GitHub OIDC provider (AWS allows one per URL). We reference it
# instead of owning it, so destroying this project can never delete a provider others may use.
data "aws_iam_openid_connect_provider" "github" {
  url = "https://${local.oidc_host}"
}

# CI role: can LOOK at the infrastructure (for terraform plan), cannot change it,
# and cannot read claim data, prompts or logs even though "read-only" normally could.
resource "aws_iam_role" "github_ci" {
  name                 = "claims-agent-dev-github-ci"
  max_session_duration = 3600
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Federated = data.aws_iam_openid_connect_provider.github.arn }
      Action    = "sts:AssumeRoleWithWebIdentity"
      Condition = {
        # Only this repository (by its immutable GitHub IDs), and only pull requests or main.
        # Repos created after 2026-07-15 get this "owner@id/repo@id" subject format; the IDs are
        # never reused, so a deleted-and-recreated account or repo with the same name cannot match.
        StringEquals = {
          "${local.oidc_host}:aud" = "sts.amazonaws.com"
          "${local.oidc_host}:sub" = [
            "repo:ek-neize@103965253/claims-agent-platform@1488812118:pull_request",
            "repo:ek-neize@103965253/claims-agent-platform@1488812118:ref:refs/heads/main",
          ]
        }
      }
    }]
  })
}

resource "aws_iam_role_policy_attachment" "github_ci_readonly" {
  role       = aws_iam_role.github_ci.name
  policy_arn = "arn:aws:iam::aws:policy/ReadOnlyAccess"
}

resource "aws_iam_role_policy" "github_ci" {
  name = "ci-guardrails"
  role = aws_iam_role.github_ci.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid      = "TerraformStateLock"
        Effect   = "Allow"
        Action   = ["s3:PutObject", "s3:DeleteObject"]
        Resource = "arn:aws:s3:::${local.tfstate_bucket}/${local.tfstate_key}.tflock"
      },
      {
        # ReadOnlyAccess can read every item in every table. CI never needs claim data.
        Sid      = "DenyCaseData"
        Effect   = "Deny"
        Action   = ["dynamodb:GetItem", "dynamodb:BatchGetItem", "dynamodb:Query", "dynamodb:Scan",
                    "dynamodb:GetRecords", "dynamodb:PartiQLSelect"]
        Resource = "arn:aws:dynamodb:${var.region}:${data.aws_caller_identity.current.account_id}:table/claims-agent-*"
      },
      {
        # ...and every object in every bucket (policies, agent code, ML data). CI may read only the state file.
        Sid         = "DenyObjectReadsExceptState"
        Effect      = "Deny"
        Action      = ["s3:GetObject", "s3:GetObjectVersion"]
        NotResource = ["arn:aws:s3:::${local.tfstate_bucket}/*"]
      },
      {
        Sid    = "DenyModelsLogsSecrets"
        Effect = "Deny"
        Action = ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream", "bedrock:Retrieve",
                  "bedrock:RetrieveAndGenerate", "bedrock-agentcore:Invoke*", "logs:GetLogEvents",
                  "logs:FilterLogEvents", "logs:StartQuery", "secretsmanager:GetSecretValue"]
        Resource = "*"
      },
    ]
  })
}

output "github_ci_role_arn" {
  value = aws_iam_role.github_ci.arn
}
