#!/usr/bin/env bash
# One-time: create the S3 bucket that holds Terraform's state (Lesson 6A).
#
# Why a script and not Terraform? Terraform needs somewhere to keep its state before it
# can create anything, including the bucket that will hold its state. So this one
# bucket is created once, by hand, and everything else is managed by Terraform.
# Safe to run twice: it checks first and only adds what is missing.
set -euo pipefail

REGION="ca-central-1"
ACCOUNT="$(aws sts get-caller-identity --query Account --output text)"
BUCKET="claims-agent-dev-tfstate-${ACCOUNT}"

if aws s3api head-bucket --bucket "$BUCKET" 2>/dev/null; then
  echo "bucket exists: $BUCKET"
else
  aws s3api create-bucket --bucket "$BUCKET" --region "$REGION" \
    --create-bucket-configuration LocationConstraint="$REGION" >/dev/null
  echo "created: $BUCKET"
fi

# Versioning: every state change is kept, so a bad apply can be rolled back to the previous state file.
aws s3api put-bucket-versioning --bucket "$BUCKET" --versioning-configuration Status=Enabled
aws s3api put-bucket-encryption --bucket "$BUCKET" --server-side-encryption-configuration \
  '{"Rules":[{"ApplyServerSideEncryptionByDefault":{"SSEAlgorithm":"AES256"}}]}'
aws s3api put-public-access-block --bucket "$BUCKET" --public-access-block-configuration \
  BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true
# State can contain resource details; refuse any request that is not over TLS.
aws s3api put-bucket-policy --bucket "$BUCKET" --policy "{
  \"Version\": \"2012-10-17\",
  \"Statement\": [{\"Sid\": \"DenyInsecureTransport\", \"Effect\": \"Deny\", \"Principal\": \"*\", \"Action\": \"s3:*\",
    \"Resource\": [\"arn:aws:s3:::${BUCKET}\", \"arn:aws:s3:::${BUCKET}/*\"],
    \"Condition\": {\"Bool\": {\"aws:SecureTransport\": \"false\"}}}]
}"
echo "versioning, encryption, public access block and TLS-only policy set on $BUCKET"
