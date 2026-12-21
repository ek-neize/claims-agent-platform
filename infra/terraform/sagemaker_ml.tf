# Lesson 5B: storage, permissions and model registry for the rework-score pipeline.
# The pipeline definition itself is uploaded by ml/pipeline/run_pipeline.py, because it
# changes with the code (its S3 code prefix is a content hash).

locals {
  ml_region        = var.region
  ml_account       = data.aws_caller_identity.current.account_id # defined in gateway_iam.tf
  ml_bucket_name   = "claims-agent-dev-ml-${data.aws_caller_identity.current.account_id}"
  ml_package_group = "claims-rework-score"
  ml_image_account = "341280168497" # AWS-owned account hosting the SageMaker XGBoost image in ca-central-1
}

# ---------- bucket: data, code, pipeline run outputs, model artifacts ----------
resource "aws_s3_bucket" "ml" {
  bucket = local.ml_bucket_name
}

resource "aws_s3_bucket_public_access_block" "ml" {
  bucket                  = aws_s3_bucket.ml.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_server_side_encryption_configuration" "ml" {
  bucket = aws_s3_bucket.ml.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

resource "aws_s3_bucket_lifecycle_configuration" "ml" {
  bucket = aws_s3_bucket.ml.id
  rule {
    id     = "expire-run-outputs"
    status = "Enabled"
    filter {
      prefix = "runs/"
    }
    expiration {
      days = 90
    }
  }
}

# ---------- model registry ----------
resource "aws_sagemaker_model_package_group" "rework" {
  model_package_group_name        = local.ml_package_group
  model_package_group_description = "Rework score: orders the human review queue only (ADR-0003). Never a coverage decision."
}

# ---------- one role for the pipeline and the jobs it starts ----------
resource "aws_iam_role" "sagemaker_ml" {
  name                 = "claims-agent-dev-sagemaker-ml"
  permissions_boundary = aws_iam_policy.workload_boundary.arn
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "sagemaker.amazonaws.com" }
      Action    = "sts:AssumeRole"
      Condition = { StringEquals = { "aws:SourceAccount" = local.ml_account } }
    }]
  })
}

resource "aws_iam_role_policy" "sagemaker_ml" {
  name = "rework-pipeline"
  role = aws_iam_role.sagemaker_ml.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid      = "MlBucketList"
        Effect   = "Allow"
        Action   = ["s3:ListBucket"]
        Resource = aws_s3_bucket.ml.arn
      },
      {
        Sid      = "MlBucketObjects"
        Effect   = "Allow"
        Action   = ["s3:GetObject", "s3:PutObject"]
        Resource = "${aws_s3_bucket.ml.arn}/*"
      },
      {
        Sid      = "PullXgboostImage"
        Effect   = "Allow"
        Action   = ["ecr:BatchGetImage", "ecr:GetDownloadUrlForLayer", "ecr:BatchCheckLayerAvailability"]
        Resource = "arn:aws:ecr:${local.ml_region}:${local.ml_image_account}:repository/sagemaker-xgboost"
      },
      {
        Sid      = "EcrToken"
        Effect   = "Allow"
        Action   = ["ecr:GetAuthorizationToken"]
        Resource = "*"
      },
      {
        Sid      = "JobLogs"
        Effect   = "Allow"
        Action   = ["logs:CreateLogGroup", "logs:CreateLogStream", "logs:PutLogEvents", "logs:DescribeLogStreams"]
        Resource = "arn:aws:logs:${local.ml_region}:${local.ml_account}:log-group:/aws/sagemaker/*"
      },
      {
        Sid       = "JobMetrics"
        Effect    = "Allow"
        Action    = ["cloudwatch:PutMetricData"]
        Resource  = "*"
        Condition = { StringLike = { "cloudwatch:namespace" = "/aws/sagemaker/*" } }
      },
      {
        Sid    = "RunPipelineJobs"
        Effect = "Allow"
        Action = [
          "sagemaker:CreateProcessingJob", "sagemaker:DescribeProcessingJob", "sagemaker:StopProcessingJob",
          "sagemaker:CreateTrainingJob", "sagemaker:DescribeTrainingJob", "sagemaker:StopTrainingJob",
          "sagemaker:AddTags", "sagemaker:ListTags",
        ]
        Resource = [
          "arn:aws:sagemaker:${local.ml_region}:${local.ml_account}:processing-job/*",
          "arn:aws:sagemaker:${local.ml_region}:${local.ml_account}:training-job/*",
        ]
      },
      {
        Sid    = "RegisterModel"
        Effect = "Allow"
        Action = [
          "sagemaker:CreateModelPackage", "sagemaker:DescribeModelPackage",
          # the Register step calls CreateModelPackageGroup to make sure the group exists (found in run zo2n91361vf9)
          "sagemaker:CreateModelPackageGroup", "sagemaker:DescribeModelPackageGroup",
          "sagemaker:AddTags", "sagemaker:ListTags",
        ]
        Resource = [
          aws_sagemaker_model_package_group.rework.arn,
          "arn:aws:sagemaker:${local.ml_region}:${local.ml_account}:model-package/${local.ml_package_group}/*",
        ]
      },
      {
        Sid       = "PassOwnRoleToJobs"
        Effect    = "Allow"
        Action    = ["iam:PassRole"]
        Resource  = aws_iam_role.sagemaker_ml.arn
        Condition = { StringEquals = { "iam:PassedToService" = "sagemaker.amazonaws.com" } }
      },
    ]
  })
}

output "ml_bucket" {
  value = aws_s3_bucket.ml.bucket
}

output "sagemaker_ml_role_arn" {
  value = aws_iam_role.sagemaker_ml.arn
}

output "model_package_group" {
  value = aws_sagemaker_model_package_group.rework.model_package_group_name
}
