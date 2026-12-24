# Route primary bucket logs to the logs bucket
resource "aws_s3_bucket_logging" "primary" {
  bucket        = aws_s3_bucket.safestore_primary.id
  target_bucket = aws_s3_bucket.safestore_logs.id
  target_prefix = "log/primary/"

  depends_on = [aws_s3_bucket_policy.safestore_logs]
}

# Route backup bucket logs to the logs bucket
resource "aws_s3_bucket_logging" "backup" {
  provider      = aws.backup
  bucket        = aws_s3_bucket.safestore_backup.id
  target_bucket = aws_s3_bucket.safestore_logs_backup.id
  target_prefix = "log/backup/"

  depends_on = [aws_s3_bucket_policy.safestore_logs_backup]
}

# SNS topics for CloudWatch storage alarm notifications (one per region)
resource "aws_sns_topic" "primary_alerts" {
  name = "${var.project_name}-primary-storage-alerts"
  tags = local.common_tags
}

resource "aws_sns_topic_subscription" "primary_alerts_email" {
  count     = var.alert_email != "" ? 1 : 0
  topic_arn = aws_sns_topic.primary_alerts.arn
  protocol  = "email"
  endpoint  = var.alert_email
}

resource "aws_sns_topic" "backup_alerts" {
  provider = aws.backup
  name     = "${var.project_name}-backup-storage-alerts"
  tags     = local.common_tags
}

resource "aws_sns_topic_subscription" "backup_alerts_email" {
  provider  = aws.backup
  count     = var.alert_email != "" ? 1 : 0
  topic_arn = aws_sns_topic.backup_alerts.arn
  protocol  = "email"
  endpoint  = var.alert_email
}

# Primary bucket storage alarm
resource "aws_cloudwatch_metric_alarm" "safestore_primary_storage" {
  alarm_name          = "${var.project_name}-primary-storage-threshold"
  comparison_operator = "GreaterThanOrEqualToThreshold"
  evaluation_periods  = 1
  metric_name         = "BucketSizeBytes"
  namespace           = "AWS/S3"
  period              = 86400 # 24 hours, as S3 storage metrics are updated daily
  statistic           = "Maximum"
  threshold           = var.alarm_threshold_gb * 1024 * 1024 * 1024 # GB to Bytes
  treat_missing_data  = "notBreaching"

  dimensions = {
    BucketName  = aws_s3_bucket.safestore_primary.id
    StorageType = "StandardStorage"
  }

  alarm_actions     = [aws_sns_topic.primary_alerts.arn]
  alarm_description = "Alarm if primary bucket storage size exceeds configured threshold"
  tags              = local.common_tags
}

# Backup bucket storage alarm
resource "aws_cloudwatch_metric_alarm" "safestore_backup_storage" {
  provider            = aws.backup
  alarm_name          = "${var.project_name}-backup-storage-threshold"
  comparison_operator = "GreaterThanOrEqualToThreshold"
  evaluation_periods  = 1
  metric_name         = "BucketSizeBytes"
  namespace           = "AWS/S3"
  period              = 86400 # 24 hours, as S3 storage metrics are updated daily
  statistic           = "Maximum"
  threshold           = var.alarm_threshold_gb * 1024 * 1024 * 1024 # GB to Bytes
  treat_missing_data  = "notBreaching"

  dimensions = {
    BucketName  = aws_s3_bucket.safestore_backup.id
    StorageType = "StandardStorage"
  }

  alarm_actions     = [aws_sns_topic.backup_alerts.arn]
  alarm_description = "Alarm if backup bucket storage size exceeds configured threshold"
  tags              = local.common_tags
}
