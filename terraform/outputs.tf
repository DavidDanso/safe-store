output "primary_bucket_name" {
  value       = aws_s3_bucket.safestore_primary.id
  description = "The name of the primary S3 bucket"
}

output "backup_bucket_name" {
  value       = aws_s3_bucket.safestore_backup.id
  description = "The name of the backup S3 bucket"
}

output "logs_bucket_name" {
  value       = aws_s3_bucket.safestore_logs.id
  description = "The name of the primary logs S3 bucket"
}

output "logs_backup_bucket_name" {
  value       = aws_s3_bucket.safestore_logs_backup.id
  description = "The name of the backup logs S3 bucket"
}

output "primary_bucket_arn" {
  value       = aws_s3_bucket.safestore_primary.arn
  description = "The ARN of the primary S3 bucket"
}

output "backup_bucket_arn" {
  value       = aws_s3_bucket.safestore_backup.arn
  description = "The ARN of the backup S3 bucket"
}

output "replication_role_arn" {
  value       = aws_iam_role.safestore_replication.arn
  description = "The ARN of the IAM replication role"
}

output "primary_alerts_topic_arn" {
  value       = aws_sns_topic.primary_alerts.arn
  description = "The ARN of the primary region SNS topic for CloudWatch storage alarms"
}

output "backup_alerts_topic_arn" {
  value       = aws_sns_topic.backup_alerts.arn
  description = "The ARN of the backup region SNS topic for CloudWatch storage alarms"
}
