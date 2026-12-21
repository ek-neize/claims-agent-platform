# Lesson 6C: GitHub Actions deploys from main. Two tiers of change:
#
#   * workload tier (Lambda, tables, buckets, the workload roles' permissions): applied by CI
#   * identity tier (the CI and deploy roles, this boundary, the OIDC trust): applied by an admin
#
# The deploy role may create and change workload roles ONLY if they carry the workload boundary.
# The boundary allows no IAM administration, so a role the pipeline creates can never be more
# powerful than "change resources" - it cannot grant itself or anyone else new IAM powers.

locals {
  github_sub_prefix = "repo:ek-neize@103965253/claims-agent-platform@1488812118"
  workload_roles    = "arn:aws:iam::${data.aws_caller_identity.current.account_id}:role/${local.prefix}-*"
  identity_roles    = "arn:aws:iam::${data.aws_caller_identity.current.account_id}:role/${local.prefix}-github-*"
}

# ---------- the ceiling for every workload role ----------
resource "aws_iam_policy" "workload_boundary" {
  name        = "${local.prefix}-workload-boundary"
  description = "Permissions boundary for claims workload roles: anything except IAM/Organizations/account administration"
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid       = "EverythingButIdentityAdministration"
        Effect    = "Allow"
        NotAction = ["iam:*", "organizations:*", "account:*"]
        Resource  = "*"
      },
      {
        # SageMaker jobs need to pass their own role; nothing else in IAM.
        Sid      = "PassWorkloadRoles"
        Effect   = "Allow"
        Action   = ["iam:PassRole"]
        Resource = local.workload_roles
      },
    ]
  })
}

# ---------- the deploy role ----------
resource "aws_iam_role" "github_deploy" {
  name                 = "${local.prefix}-github-deploy"
  max_session_duration = 3600
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Federated = data.aws_iam_openid_connect_provider.github.arn }
      Action    = "sts:AssumeRoleWithWebIdentity"
      Condition = {
        StringEquals = {
          "${local.oidc_host}:aud" = "sts.amazonaws.com"
          # main ONLY: pull requests and other branches cannot deploy
          "${local.oidc_host}:sub" = "${local.github_sub_prefix}:ref:refs/heads/main"
        }
      }
    }]
  })
}

resource "aws_iam_role_policy_attachment" "github_deploy_poweruser" {
  role       = aws_iam_role.github_deploy.name
  policy_arn = "arn:aws:iam::aws:policy/PowerUserAccess" # all services except IAM administration
}

resource "aws_iam_role_policy" "github_deploy" {
  name = "deploy-guardrails"
  role = aws_iam_role.github_deploy.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid      = "ReadIam"
        Effect   = "Allow"
        Action   = ["iam:Get*", "iam:List*"]
        Resource = "*"
      },
      {
        # Create or change a workload role's permissions only when it carries the boundary.
        Sid    = "ManageBoundedWorkloadRoles"
        Effect = "Allow"
        Action = ["iam:CreateRole", "iam:PutRolePolicy", "iam:DeleteRolePolicy", "iam:AttachRolePolicy",
        "iam:DetachRolePolicy", "iam:PutRolePermissionsBoundary"]
        Resource  = local.workload_roles
        Condition = { StringEquals = { "iam:PermissionsBoundary" = aws_iam_policy.workload_boundary.arn } }
      },
      {
        Sid    = "MaintainWorkloadRoles"
        Effect = "Allow"
        Action = ["iam:UpdateRole", "iam:UpdateRoleDescription", "iam:UpdateAssumeRolePolicy",
        "iam:TagRole", "iam:UntagRole", "iam:DeleteRole", "iam:PassRole"]
        Resource = local.workload_roles
      },
      {
        Sid      = "NeverRemoveTheBoundary"
        Effect   = "Deny"
        Action   = ["iam:DeleteRolePermissionsBoundary"]
        Resource = "*"
      },
      {
        # Identity tier: readable (so plans work), never writable by the pipeline.
        Sid       = "IdentityTierIsAdminOnly"
        Effect    = "Deny"
        NotAction = ["iam:Get*", "iam:List*"]
        Resource = [
          local.identity_roles,
          aws_iam_policy.workload_boundary.arn,
          "arn:aws:iam::${data.aws_caller_identity.current.account_id}:oidc-provider/*",
        ]
      },
      {
        Sid    = "NoClaimData"
        Effect = "Deny"
        Action = ["dynamodb:GetItem", "dynamodb:BatchGetItem", "dynamodb:Query", "dynamodb:Scan",
        "dynamodb:GetRecords", "dynamodb:PartiQLSelect"]
        Resource = "arn:aws:dynamodb:${var.region}:${data.aws_caller_identity.current.account_id}:table/${local.prefix}-*"
      },
    ]
  })
}

output "github_deploy_role_arn" {
  value = aws_iam_role.github_deploy.arn
}

output "workload_boundary_arn" {
  value = aws_iam_policy.workload_boundary.arn
}
