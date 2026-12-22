# SafeStore

SafeStore is a Terraform-built dual-region S3 backup system that makes accidental single-object deletion recoverable via S3 Versioning and maintains an asynchronous cross-region replica in `eu-west-1`.

## Contents

- [Problem Statement](#problem-statement)
- [Architecture](#architecture)
- [Recovery and Limitations](#recovery-and-limitations)
- [Prerequisites](#prerequisites)
- [Setup / Deployment](#setup--deployment)
- [Repository Structure](#repository-structure)
- [Usage](#usage)
- [Key Design Decisions](#key-design-decisions)
- [Testing](#testing)
- [Cost](#cost)
- [Teardown](#teardown)

## Problem Statement

A developer ran `aws s3 rm --recursive` on the wrong folder. No versioning or backup existed, and the data was permanently lost. SafeStore was built by David Danso (David Danso Cloud Labs) to make that specific failure mode recoverable.

## Architecture

```mermaid
flowchart LR
    Client["Clients / Operator"] -->|"HTTPS + AES256"| Primary

    subgraph PrimaryRegion["us-east-1 (Primary Region)"]
        Primary["Primary S3 Bucket<br/>Versioned | SSE-S3 (AES256) | PAB<br/>Lifecycle: 30d noncurrent, 7d MPU, DM cleanup"]
        PrimaryLogs["Primary Logs Bucket<br/>SSE-S3 | PAB<br/>Lifecycle: 90d expiry, 7d MPU"]
        PrimaryAlarm["CloudWatch Alarm<br/>BucketSizeBytes (daily, notBreaching)"]
        PrimarySNS["Amazon SNS<br/>primary-storage-alerts"]

        Primary -->|"Access logs (log/primary/)"| PrimaryLogs
        Primary -->|"Daily metric"| PrimaryAlarm
        PrimaryAlarm -->|"Alarm action"| PrimarySNS
    end

    Role["IAM Replication Role (Global)<br/>Trust: s3.amazonaws.com<br/>Read primary | ReplicateObject, ReplicateTags"]

    Primary -->|"Async CRR (one-way)<br/>No delete markers | No backfill"| Backup
    Role -.->|"Authorizes CRR"| Backup

    subgraph BackupRegion["eu-west-1 (Backup Region)"]
        Backup["Backup S3 Bucket<br/>Versioned | SSE-S3 | PAB | Write-Locked*<br/>Lifecycle: 90d noncurrent, 7d MPU, DM cleanup"]
        BackupLogs["Backup Logs Bucket<br/>SSE-S3 | PAB<br/>Lifecycle: 90d expiry, 7d MPU"]
        BackupAlarm["CloudWatch Alarm<br/>BucketSizeBytes (daily, notBreaching)"]
        BackupSNS["Amazon SNS<br/>backup-storage-alerts"]

        Backup -->|"Access logs (log/backup/)"| BackupLogs
        Backup -->|"Daily metric"| BackupAlarm
        BackupAlarm -->|"Alarm action"| BackupSNS
    end

    PrimarySNS -->|"Optional email"| Email["Operator Email"]
    BackupSNS -->|"Optional email"| Email
```

> \* **Write-Locked:** Backup bucket policy denies `PutObject`, `DeleteObject`, and `DeleteObjectVersion` for all principals except the replication role (same-account policy; see [Recovery and Limitations](#recovery-and-limitations)). The legacy static image remains at [`./docs/architecture.png`](./docs/architecture.png) for history but predates the 90-day backup retention, SNS alerts, and `s3:ReplicateDelete` removal.

SafeStore provisions infrastructure across two AWS regions: `us-east-1` (primary) and `eu-west-1` (backup).

- **Primary Bucket** (`safestore-primary-<account-id>-us-east-1`): versioning enabled, SSE-S3 (`AES256`) default encryption, and all Public Access Block settings enabled. Bucket policy denies non-HTTPS requests and denies `s3:PutObject` unless `s3:x-amz-server-side-encryption` equals `AES256` (rejecting unencrypted, SSE-KMS, and SSE-C uploads).
- **Backup Bucket** (`safestore-backup-<account-id>-eu-west-1`): versioning enabled, SSE-S3 (`AES256`) default encryption, Public Access Block enabled. Bucket policy denies non-HTTPS requests and blocks `PutObject`, `DeleteObject`, and `DeleteObjectVersion` for all principals except the replication role.
- **Primary Logs Bucket** (`safestore-logs-primary-<account-id>-us-east-1`): receives S3 server access logs for the primary bucket under `log/primary/` (policy scoped to `logging.s3.amazonaws.com`, `aws:SourceAccount`, primary bucket ARN, and `/log/primary/*`).
- **Backup Logs Bucket** (`safestore-logs-backup-<account-id>-eu-west-1`): receives S3 server access logs for the backup bucket under `log/backup/` (policy scoped to `logging.s3.amazonaws.com`, `aws:SourceAccount`, backup bucket ARN, and `/log/backup/*`). Two separate log buckets are required because AWS requires access-log delivery to remain in the same region as the source bucket.
- **Replication**: one-way asynchronous Cross-Region Replication (CRR) from primary to backup, authorized by a dedicated IAM role (`<project_name>-replication-role`) that `s3.amazonaws.com` can assume, with read permissions on primary and `s3:ReplicateObject` / `s3:ReplicateTags` on backup (`s3:ReplicateDelete` is intentionally omitted because delete markers are not replicated).
- **Lifecycle Management**:
  - Primary expires noncurrent versions after **30 days**, cleans up expired delete markers, and aborts incomplete multipart uploads after **7 days**.
  - Backup expires noncurrent versions after **90 days**, cleans up expired delete markers, and aborts incomplete multipart uploads after **7 days**.
  - Both logs buckets expire log objects after **90 days** and abort incomplete multipart uploads after **7 days**.
- **Monitoring & Alerts**: CloudWatch alarms watch `AWS/S3` `BucketSizeBytes` (`StandardStorage`, reported once per day) on both primary and backup with `treat_missing_data = "notBreaching"`. Each alarm publishes to a regional Amazon SNS topic (`<project_name>-primary-storage-alerts` in `us-east-1`, `<project_name>-backup-storage-alerts` in `eu-west-1`). Setting the optional `alert_email` variable creates one email subscription per region (each requires clicking a separate AWS confirmation email).

## Recovery and Limitations

- **Single-key recovery is proven; bulk recovery is untested** — [`scripts/recover.py`](./scripts/recover.py) verifies single-object delete-marker removal on primary (T2). Recovering many keys after a bulk `aws s3 rm --recursive` is not automated by `recover.py` and has not been tested.
- **No failover runbook or tested failback** — objects that finished replicating remain readable in `eu-west-1` if `us-east-1` becomes unavailable, but failover is manual, the backup bucket blocks writes (`PutObject`), and failing back to `us-east-1` has not been tested.
- **No RPO guarantee** — SafeStore uses standard asynchronous CRR without S3 Replication Time Control (RTC), so AWS provides no replication time SLA; objects uploaded right before a regional outage may not replicate in time.
- **Backup write-lock is not immutable** — `DenyWriteExceptReplicationRole` is a same-account S3 bucket policy. Any same-account admin or root principal with `s3:DeleteBucketPolicy`, `s3:PutBucketPolicy`, or `s3:PutBucketLifecycleConfiguration` can bypass or remove it. SafeStore does not protect against compromised admin credentials or admin-level ransomware (which require S3 Object Lock in Compliance mode and/or cross-account isolation).
- **Replication IAM trust-policy conditions deferred** — unused `s3:ReplicateDelete` was removed from the replication role policy, but `aws:SourceAccount` / `aws:SourceArn` conditions on `assume_role_policy` were intentionally deferred because AWS documentation does not confirm that S3 live replication sends those context keys, and adding them unverified could break replication.
- **Does not backfill existing objects** — objects uploaded before replication was configured are not replicated to backup (verified in T3).
- **Does not replicate delete markers or version-ID deletes** — deleting an object in primary creates a delete marker locally (or removes a specific version) without propagating to backup (verified in T4).
- **Does not consolidate logs into a single bucket** — AWS requires access-log target buckets to be in the same region as the source bucket.
- **Does not alert in real time** — CloudWatch reports S3 `BucketSizeBytes` once per day, not continuously.

## Prerequisites

- AWS account with access to `us-east-1` and `eu-west-1`
- A dedicated IAM user for deployment — not root — with MFA enabled
- AWS CLI installed and configured
- Terraform `>= 1.5` (AWS provider `hashicorp/aws ~> 6.0`)
- Python 3.x with dependencies from [`scripts/requirements.txt`](./scripts/requirements.txt) (`pip install -r scripts/requirements.txt`)
- IAM permissions to create S3 buckets/policies, IAM roles/policies, CloudWatch alarms, and SNS topics/subscriptions

## Setup / Deployment

1. Clone the repository:
```bash
git clone https://github.com/DavidDanso/safe-store.git
cd safe-store
```

2. Copy the example variables file in [`terraform/`](./terraform) and fill in your values:
```bash
cp terraform/terraform.tfvars.example terraform/terraform.tfvars
```

Edit `terraform/terraform.tfvars` (see [`terraform/terraform.tfvars.example`](./terraform/terraform.tfvars.example) for defaults and comments):
```hcl
primary_region     = "us-east-1"
backup_region      = "eu-west-1"
project_name       = "safestore"
environment        = "test"
account_id         = "YOUR_ACCOUNT_ID_HERE"
alarm_threshold_gb = 1
alert_email        = ""     # optional: triggers one SNS confirmation email per region
force_destroy      = false  # safety default; see Teardown before changing
```

3. Initialize, review, and apply Terraform:
```bash
cd terraform
terraform init
terraform plan
terraform apply
```

If you set `alert_email`, confirm **both** AWS SNS subscription emails (one for `us-east-1`, one for `eu-west-1`).

4. Install Python dependencies (from the repo root):
```bash
cd ..
pip install -r scripts/requirements.txt
```

5. Run the verification scripts using `terraform output -raw`:
```bash
PRIMARY_BUCKET=$(terraform -chdir=terraform output -raw primary_bucket_name)
BACKUP_BUCKET=$(terraform -chdir=terraform output -raw backup_bucket_name)

python3 scripts/recover.py \
  --primary-bucket "$PRIMARY_BUCKET" \
  --file /path/to/test-file.txt \
  --region us-east-1

python3 scripts/check_replication.py \
  --primary-bucket "$PRIMARY_BUCKET" \
  --backup-bucket "$BACKUP_BUCKET" \
  --primary-region us-east-1 \
  --backup-region eu-west-1
```

## Repository Structure

```
/terraform
  ├── main.tf, providers.tf, variables.tf, outputs.tf
  ├── s3.tf, iam.tf, policies.tf, lifecycle.tf, monitoring.tf
  └── terraform.tfvars.example
/scripts
  ├── recover.py
  ├── check_replication.py
  └── requirements.txt
/docs
  ├── adr-001-crr-vs-srr.md
  ├── adr-002-sse-s3-vs-kms.md
  ├── adr-003-delete-marker-replication.md
  ├── adr-004-no-retroactive-replication.md
  ├── adr-005-two-logs-buckets.md
  ├── adr-006-strict-aes256-bucket-policy.md
  ├── adr-007-regional-sns-alarm-notifications.md
  └── architecture.png
BUILD_LOG.md      → chronological log of deployment issues, fixes, and addenda
TEST_RESULTS.md   → live test results, timestamps, in-progress items, and untested scope
```

## Usage

### Recovery Verification — [`scripts/recover.py`](./scripts/recover.py)

```bash
python3 scripts/recover.py \
  --primary-bucket "$(terraform -chdir=terraform output -raw primary_bucket_name)" \
  --file /path/to/test-file.txt \
  --region us-east-1
```

1. Uploads the local file to primary under a unique key (`safestore-recovery-test/<uuid>-<filename>`) with `ServerSideEncryption='AES256'`.
2. Performs a standard delete, creating a delete marker.
3. Confirms `head_object` returns `404`.
4. Finds the current delete marker (`IsLatest`) via paginated `list_object_versions`.
5. Deletes the delete marker by `VersionId`, restoring the object.
6. Verifies the restored object's `ContentLength` and exact byte content match the original file.
7. Deletes all test versions and delete markers from primary in a `finally` block (exits non-zero on any failure).

### Replication Verification — [`scripts/check_replication.py`](./scripts/check_replication.py)

```bash
python3 scripts/check_replication.py \
  --primary-bucket "$(terraform -chdir=terraform output -raw primary_bucket_name)" \
  --backup-bucket "$(terraform -chdir=terraform output -raw backup_bucket_name)" \
  --primary-region us-east-1 \
  --backup-region eu-west-1 \
  --timeout 600 \
  --sleep 5
```

1. Uploads a uniquely named test object (`safestore-replication-test/replication_test_<uuid>.txt`) to primary with `AES256`.
2. Polls the backup bucket until the object appears or `--timeout` expires.
3. Verifies the replicated object's size and body bytes in backup match the original upload.
4. Polls primary `head_object` until `ReplicationStatus` reaches `COMPLETED` (failing on `FAILED` or deadline expiry).
5. Cleans up all test versions and delete markers from primary in a `finally` block and exits `0` on pass or `1` on any failure.

## Key Design Decisions

| Decision | Selection | Rationale |
|---|---|---|
| Delete Marker Replication | Disabled ([ADR-003](./docs/adr-003-delete-marker-replication.md)) | Prevents an accidental deletion on primary from propagating to backup. |
| Replication Strategy | Cross-Region Replication ([ADR-001](./docs/adr-001-crr-vs-srr.md)) | Same-Region Replication keeps both copies in one region; CRR places the replica in `eu-west-1`. |
| Retroactive Replication | Excluded ([ADR-004](./docs/adr-004-no-retroactive-replication.md)) | S3 replication does not backfill pre-existing objects by default; verified in T3. |
| Logging Architecture | Two regional log buckets ([ADR-005](./docs/adr-005-two-logs-buckets.md)) | AWS requires access-log target buckets to be in the same region as the source bucket. |
| Encryption Provider | SSE-S3 / AES256 ([ADR-002](./docs/adr-002-sse-s3-vs-kms.md), [ADR-006](./docs/adr-006-strict-aes256-bucket-policy.md)) | Avoids KMS key overhead and blocks `aws:kms` / SSE-C uploads on primary (per AWS docs, KMS/SSE-C objects are not replicated without dedicated configuration). |
| Storage Monitoring & Alerts | Regional CloudWatch alarms + SNS ([ADR-007](./docs/adr-007-regional-sns-alarm-notifications.md)) | Watches both primary and backup (`notBreaching` on missing data) and routes alerts to regional SNS topics. |

## Testing

Live verification results (with UTC timestamps and commands) are recorded in [`TEST_RESULTS.md`](./TEST_RESULTS.md):

- **PASS:** Deploy (`terraform plan`/`apply`/zero-drift), **T1** (upload/encryption matrix including 10 MiB multipart + SHA-256), **T2** (`recover.py` and `check_replication.py` positive and negative cases), **T3** (no-backfill of pre-existing object), **T4** (delete marker isolation, version-ID delete isolation, backup write-lock denials), **T5** (access log delivery in both regions), **T6** (SNS confirmation, manual and real metric-driven CloudWatch alarm triggers), and **T8** (main stack teardown with `force_destroy=true`).
- **IN PROGRESS:** **T7** (standalone scratch lifecycle bucket verifying noncurrent-version expiry and lone delete-marker cleanup with 1-day timers; started `2026-12-20T18:11Z`, awaiting S3's asynchronous sweep).

Chronological build notes and post-audit addenda are in [`BUILD_LOG.md`](./BUILD_LOG.md).

## Cost

SafeStore uses SSE-S3 (no KMS key charges), but running it is **not free** at scale. Ongoing AWS charges come from:

- **S3 Standard storage in two regions:** every replicated object is stored in both `us-east-1` and `eu-west-1`, plus noncurrent versions retained for 30 days (primary) / 90 days (backup) and access logs retained for 90 days in both logs buckets.
- **Cross-Region Replication data transfer:** inter-region Data Transfer OUT from `us-east-1` to `eu-west-1` per GB replicated.
- **S3 API requests:** `PUT`, `COPY`, `LIST`, and `GET` requests, including replication writes and server access log deliveries.
- **CloudWatch alarms:** AWS Always Free Tier covers 10 standard-resolution alarm metrics/month; alarms beyond that limit incur monthly per-alarm charges.
- **Amazon SNS email notifications:** AWS Free Tier covers the first 1,000 email notifications/month.

**Observed test-run spend:** Querying AWS Cost Explorer (`aws ce get-cost-and-usage`, filtered by activated cost-allocation tag `Project=SafeStore`) for `2026-12-20` to `2026-12-23` returned an estimated total of **$0.0008 USD** (`$0.000785` on `2026-12-20`, `$0.000018` on `2026-12-21`, `$0` on `2026-12-22`; `Estimated: true`) across ~42 hours of live testing with ~10 MiB of test data. Tagged spend may not include every charge (for example, untagged account-level or data-transfer line items), and estimated amounts can adjust until the billing period closes.

## Teardown

> **Warning:** Setting `force_destroy = true` and running `terraform destroy` **permanently deletes all objects, noncurrent versions, delete markers, and server access logs across all four buckets — including the backup bucket.** Terraform removes the backup bucket's write-lock policy before deleting the bucket. Only do this for disposable test environments or when you intend to wipe all data.

Because `force_destroy` defaults to `false` for safety, and because `recover.py`, `check_replication.py`, and S3 server access logging leave objects in the backup and logs buckets (both scripts clean only the primary bucket and leave replicated test copies in backup), tearing down a non-empty deployment requires enabling `force_destroy`:

1. Update the buckets in place with `force_destroy = true`, then destroy all infrastructure (verified end-to-end in [T8](./TEST_RESULTS.md)):
```bash
cd terraform
terraform apply -var force_destroy=true
terraform destroy -var force_destroy=true
```
*(Note: the default `force_destroy = false` failure path on non-empty buckets was not tested live in T8; S3 rejects `DeleteBucket` with `BucketNotEmpty` whenever any object, version, or delete marker remains.)*

2. Confirm nothing was left behind:
   - `aws s3 ls` — confirm all 4 buckets (primary, backup, primary logs, backup logs) are gone.
   - IAM (`aws iam get-role` / `get-policy`) — confirm `<project_name>-replication-role` and `<project_name>-replication-policy` are gone.
   - CloudWatch (`us-east-1` and `eu-west-1`) — confirm both `BucketSizeBytes` alarms are gone.
   - Amazon SNS (`us-east-1` and `eu-west-1`) — confirm both storage-alert topics and their email subscriptions are gone.


## Author
David Kofi Danso