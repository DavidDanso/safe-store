# ADR-007: Regional Amazon SNS Topics and `notBreaching` Missing-Data Handling for Storage Alarms

## Context
CloudWatch alarms on `AWS/S3` `BucketSizeBytes` in `us-east-1` and `eu-west-1` initially had no `alarm_actions` and left `treat_missing_data` at its default (`missing`). As a result, alarms notified nobody when triggered, and empty buckets sat in `INSUFFICIENT_DATA` because S3 does not emit `BucketSizeBytes` for empty buckets.

## Decision
Add one Amazon SNS topic per region (`<project_name>-primary-storage-alerts` in `us-east-1` and `<project_name>-backup-storage-alerts` in `eu-west-1`), wire each CloudWatch alarm's `alarm_actions` to its local-region topic, expose an optional `alert_email` variable for email subscriptions, and set `treat_missing_data = "notBreaching"` on both alarms.

## Why
CloudWatch alarms can only invoke SNS topics in the same AWS region, so monitoring both buckets requires one topic per region (and confirming one SNS email per region when `alert_email` is set). Setting `treat_missing_data = "notBreaching"` keeps newly deployed or empty buckets in `OK` rather than `INSUFFICIENT_DATA` while still transitioning to `ALARM` and firing SNS once real daily `BucketSizeBytes` datapoints exceed the threshold (verified live in T6 in [`TEST_RESULTS.md`](../TEST_RESULTS.md)).

## Revisit if
Alerts need to route to a centralized incident platform (e.g., PagerDuty, Slack via AWS Chatbot, or EventBridge cross-region routing) instead of per-region SNS email subscriptions.
