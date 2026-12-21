# Lesson 6A: Terraform state lives in S3, not on one laptop.
#  * the bucket is created once by scripts/bootstrap_state.sh (versioned, encrypted, TLS only)
#  * use_lockfile = true: S3-native locking, so two runs (you and CI) cannot change state at once
#    (needs Terraform >= 1.10; the older DynamoDB lock table is deprecated)
# Backend blocks cannot use variables, so the bucket name is written out.
terraform {
  backend "s3" {
    bucket       = "claims-agent-dev-tfstate-565393061818"
    key          = "claims-agent-platform/dev/terraform.tfstate"
    region       = "ca-central-1"
    encrypt      = true
    use_lockfile = true
  }
}
