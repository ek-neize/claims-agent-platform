locals {
  prefix = "claims-agent-${var.environment}"
}

# Claim records with their documents (fictional data). Read by get_case / list_case_documents.
resource "aws_dynamodb_table" "cases" {
  name         = "${local.prefix}-cases"
  billing_mode = "PAY_PER_REQUEST" # no idle cost; pay per request
  hash_key     = "claim_id"

  attribute {
    name = "claim_id"
    type = "S"
  }
}

# Analysts and reviewers with role and queues (stands in for an identity provider's claims).
resource "aws_dynamodb_table" "users" {
  name         = "${local.prefix}-users"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "user_id"

  attribute {
    name = "user_id"
    type = "S"
  }
}

# Review tasks keyed by idempotency key. A conditional write makes creation idempotent.
resource "aws_dynamodb_table" "review_tasks" {
  name         = "${local.prefix}-review-tasks"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "idempotency_key"

  attribute {
    name = "idempotency_key"
    type = "S"
  }
}

# Appeals: prior decision + new evidence. Analysts ask by claim ID, hence the claim_id index.
resource "aws_dynamodb_table" "appeals" {
  name         = "${local.prefix}-appeals"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "appeal_id"

  attribute {
    name = "appeal_id"
    type = "S"
  }
  attribute {
    name = "claim_id"
    type = "S"
  }

  global_secondary_index {
    name            = "claim_id-index"
    hash_key        = "claim_id"
    projection_type = "ALL"
  }
}
