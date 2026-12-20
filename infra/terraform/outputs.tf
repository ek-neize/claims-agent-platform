output "cases_table" {
  value = aws_dynamodb_table.cases.name
}

output "users_table" {
  value = aws_dynamodb_table.users.name
}

output "review_tasks_table" {
  value = aws_dynamodb_table.review_tasks.name
}

output "appeals_table" {
  value = aws_dynamodb_table.appeals.name
}
