# SafeStore Test Results

Live verification results run against a disposable deployment of the committed branch code (`fix/code-review-round-1`, commit `c081c9d`) in an isolated Terraform directory outside the repository (`force_destroy = true`, `alarm_threshold_gb = 0.000001`, optional `alert_email` set). All account IDs, email addresses, and local paths have been redacted.

## Completed Tests (Deploy, T1–T6, T8)

| Test ID | What It Proves | Command / Method | UTC Timestamp | Result |
|---|---|---|---|---|
| **Deploy (Plan & Staged Apply)** | Clean full plan (`34` resources), staged primary deploy (`3` resources) followed by full apply (`31` remaining resources), and zero drift afterwards | `terraform plan` → staged `terraform apply -target=...` → full `terraform apply` → `terraform plan -detailed-exitcode` (`0` changes) | `2026-12-20T17:46:02Z` – `17:48:58Z` | **PASS** |
| **T1.1** | Primary bucket policy rejects uploads with no encryption header | `aws s3 cp` to primary with no `--sse` flag → exit `1` (`AccessDenied`) | `2026-12-20T17:55:48Z` | **PASS** |
| **T1.2** | Primary bucket policy rejects SSE-KMS uploads (per AWS docs, SSE-KMS objects are not replicated without KMS rule/IAM config) | `aws s3 cp` to primary with `--sse aws:kms` → exit `1` (`AccessDenied`) | `2026-12-20T17:55:52Z` | **PASS** |
| **T1.3** | Primary bucket policy rejects SSE-C uploads | `aws s3 cp` to primary with `--sse-c AES256` → exit `1` (`AccessDenied`) | `2026-12-20T17:55:54Z` | **PASS** |
| **T1.4** | Small `AES256` upload succeeds and replicates with byte-for-byte integrity | `aws s3 cp` (39 B) with `--sse AES256`; polled backup + `head-object` (`COMPLETED`); downloaded from backup and matched size (39 B) and SHA-256 (`01bf6435...5567`) | `2026-12-20T17:55:56Z` – `17:56:27Z` | **PASS** |
| **T1.5** | Multipart (`>8 MB`) `AES256` upload succeeds and replicates with matching size and SHA-256 | `aws s3 cp` 10 MiB (`10,485,760` B) with `--sse AES256` (multipart ETag `...-2`); polled backup + primary (`COMPLETED`); downloaded from backup and matched exact size and SHA-256 (`af651698...50a6`) | `2026-12-20T17:56:31Z` – `17:58:02Z` | **PASS** |
| **T2.1** | `recover.py` restores a soft-deleted object on primary and leaves primary clean | `python3 scripts/recover.py --primary-bucket <primary> --file <dummy> --region us-east-1` → exit `0`; `list-object-versions` confirmed `0` versions and `0` delete markers left under `safestore-recovery-test/` | `2026-12-20T17:58:48Z` | **PASS** |
| **T2.2** | `check_replication.py` verifies replication + body match + `COMPLETED` status and leaves primary clean | `python3 scripts/check_replication.py --primary-bucket <primary> --backup-bucket <backup> --primary-region us-east-1 --backup-region eu-west-1` → exit `0` (`Status attempt 1: COMPLETED`); `0` versions and `0` delete markers left in primary | `2026-12-20T17:59:11Z` | **PASS** |
| **T2.3** | `recover.py` fails non-zero on a nonexistent local file without polluting primary | `recover.py --file /nonexistent/...` → exit `1` (`No such file or directory`); `0` leftovers in primary | `2026-12-20T17:59:42Z` | **PASS** |
| **T2.4** | Both scripts fail non-zero on a nonexistent bucket name | `recover.py` and `check_replication.py` with invalid bucket name → both exit `1` (`NoSuchBucket`) | `2026-12-20T17:59:46Z` – `17:59:48Z` | **PASS** |
| **T2.5** | `check_replication.py` exits non-zero on timeout and cleans up primary | `check_replication.py --timeout 1 --sleep 1` → exit `1` (`Replication timed out after 1s`); `list-object-versions` confirmed `0` versions and `0` delete markers left in primary | `2026-12-20T17:59:50Z` | **PASS** |
| **T3** | Pre-existing objects uploaded before CRR are not backfilled, while post-CRR uploads replicate | Uploaded `pre-replication-test.txt` during staged deploy (`17:46:54Z`) before replication existed; finished apply; uploaded `post-replication-test.txt` (`18:00:46Z`). Checked `18:01:24Z`–`18:01:28Z`: post-file present in backup (`200 OK`, `COMPLETED`), pre-file absent in backup (`404 Not Found`, `0` versions) and no `ReplicationStatus` on primary | `2026-12-20T17:46:54Z` & `18:00:46Z` – `18:01:28Z` | **PASS** |
| **T4.1** | Standard delete (`aws s3 rm`) creates a delete marker on primary that does not replicate to backup *(note: waited 30 seconds before checking backup)* | Uploaded `t4-delete-test.txt` (`COMPLETED`), ran `aws s3 rm` on primary (`404` + `IsLatest` delete marker). After 30s, backup still returned `200 OK` with `0` delete markers and `v1` still `IsLatest` | `2026-12-20T18:02:04Z` – `18:02:40Z` | **PASS** |
| **T4.2** | Deleting an object by `VersionId` on primary does not remove the backup copy | `aws s3api delete-object --version-id <v1>` on primary (`0` versions left on primary); after 15s, backup `head-object` still returned `200 OK` with the same `VersionId` | `2026-12-20T18:02:45Z` – `18:03:05Z` | **PASS** |
| **T4.3–T4.5** | Backup bucket policy blocks direct `PutObject`, `DeleteObject`, and `DeleteObjectVersion` by the deployment IAM user | Direct `put-object`, `delete-object`, and `delete-object --version-id` against backup → all exit `254` (`AccessDenied`) | `2026-12-20T18:03:08Z` – `18:03:13Z` | **PASS** |
| **T5** | S3 server access logs deliver to both regional log buckets under prefix-scoped bucket policies | Baseline `0` logs at `18:08:07Z`. Re-checked via `aws s3api list-objects-v2` at ~4h: **58** log objects under `log/primary/` (newest `19:47:01Z`) and **49** log objects under `log/backup/` (newest `19:42:48Z`) | `2026-12-20T18:08:07Z` & `22:05:50Z` | **PASS** |
| **T6.0–T6.5** | Regional SNS subscriptions confirm, `treat_missing_data = "notBreaching"` keeps empty alarms `OK`, and `ALARM` transitions deliver email alerts | Verified both SNS subscriptions confirmed; initial alarm states `OK`/`OK`; `aws cloudwatch set-alarm-state --state-value ALARM` on both alarms → `describe-alarm-history` confirmed `Successfully executed action` on both SNS topics and both ALARM emails arrived; reset to `OK` *(on primary, CloudWatch's automatic `NonBreaching` re-evaluation recorded `ALARM → OK` at `18:08:50.795Z`, racing the manual reset at `18:08:49Z`–`18:08:52Z`)* | `2026-12-20T18:08:11Z` – `18:08:59Z` | **PASS** |
| **T6.6** | Both alarms transition `OK → ALARM` from real daily S3 `BucketSizeBytes` datapoints and execute SNS actions | `describe-alarms`, 48h `describe-alarm-history`, and midnight-UTC-aligned `get-metric-statistics` (`Period=86400` and `3600`, `StandardStorage`). Real S3 datapoint (`2026-12-21T00:00:00Z`): primary `10,486,265` B → `ALARM` at `2026-12-21T20:17:23Z` + SNS action succeeded; backup `10,486,324` B → `ALARM` at `2026-12-21T15:34:09Z` + SNS action succeeded (threshold `1,073.741824` B) | `2026-12-21T15:34:09Z` – `2026-12-22T03:27:49Z` | **PASS** |
| **T8** | Main stack tears down cleanly in one pass with `force_destroy = true`, leaving zero main-stack AWS resources | `terraform apply -var force_destroy=true` (exit `0`, `No changes`) → `terraform destroy -var force_destroy=true` (exit `0`, `34 destroyed` in 25s, including write-locked backup and non-empty logs buckets). Verified via AWS CLI: 4 buckets (`404`), IAM role & policy (`NoSuchEntity`), 2 CloudWatch alarms (`[]`), 2 SNS topics (`NotFound`) & subscriptions (`[]`) all removed | `2026-12-22T11:43:57Z` – `11:46:26Z` | **PASS** |

---

## In Progress

### T7 — Lifecycle Expiration (Noncurrent Versions & Lone Delete Marker)
- **Status:** **IN PROGRESS** (not yet passed).
- **Start time (UTC):** `2026-12-20T18:11:08Z` – `2026-12-20T18:11:30Z`.
- **Setup:** Standalone scratch versioned bucket in `us-east-1` (isolated Terraform directory and state outside the repo, `force_destroy = true`) using the same three rule blocks as `terraform/lifecycle.tf` primary with days set to `1`:
  - `expire-noncurrent-versions` (`NoncurrentDays = 1`)
  - `clean-up-primary-delete-markers` (`ExpiredObjectDeleteMarker = true`)
  - `abort-incomplete-multipart-uploads` (`DaysAfterInitiation = 1`)
- **Initial snapshot (`2026-12-20T18:11:32Z`):** `4` object versions (`key-1.txt` ×2, `key-2.txt` ×2) and `1` lone delete marker (`key-3-lone-delete-marker.txt`, underlying v1 deleted by `VersionId`).
- **What it will prove:** That S3 Lifecycle removes both noncurrent object versions and an orphaned expired delete marker while leaving current versions intact.
- **Latest check (`2026-12-22T11:36:12Z`):** All `4` versions and `1` delete marker were still present (~11.6 hours past the `2026-12-22T00:00Z` midnight UTC eligibility cutoff). Awaiting S3's asynchronous lifecycle sweep; scheduled for re-check after `2026-12-23`.

---

## Not Tested

The following scenarios have **not** been tested against live infrastructure and should not be assumed:

- **Regional failover and failback:** Reading from `eu-west-1` during a simulated `us-east-1` outage, writing during an outage, or syncing data back to `us-east-1` afterwards.
- **Bulk delete recovery:** Recovering many objects after an `aws s3 rm --recursive` (only single-object recovery was tested via `recover.py`).
- **SSE-KMS or SSE-C object replication:** Blocked on primary by `EnforceEncryptionHeader` (T1.2, T1.3) and not configured in the CRR rule or IAM policy.
- **Ransomware or compromised admin credentials:** Not tested; the backup write-lock is a same-account bucket policy and is not immutable against an admin principal.
- **Delete-marker replication enabled:** Disabled by design (`ADR-003`).
- **Default `force_destroy = false` teardown failure path:** Teardown in T8 was executed with `force_destroy = true`; the expected `BucketNotEmpty` failure when `force_destroy = false` was not explicitly triggered in this test run.
- **Multipart upload abort lifecycle rule (`7` days):** Configured in `terraform/lifecycle.tf` on all four buckets, not directly exercised with an abandoned multipart upload.
