# ADR-006: Strict `AES256` Encryption Header Policy on Primary Bucket

## Context
The initial primary bucket policy (`EnforceEncryptionHeader`) denied `s3:PutObject` only when `s3:x-amz-server-side-encryption` was `Null`. Per AWS S3 Replication documentation, objects encrypted with SSE-KMS are not replicated unless both the replication rule (`source_selection_criteria`) and the replication IAM role are explicitly configured for KMS. Because SafeStore uses SSE-S3 ([ADR-002](./adr-002-sse-s3-vs-kms.md)) and has no KMS replication configuration, allowing `--sse aws:kms` uploads through the `Null` check would risk leaving KMS-encrypted objects unreplicated (note: the original KMS non-replication failure under the `Null` policy was not tested directly here).

## Decision
Replace the `Null` condition on `safestore_primary` with a strict `StringNotEquals` condition requiring `s3:x-amz-server-side-encryption = "AES256"` on `s3:PutObject`.

## Why
In AWS IAM policy evaluation, negated operators (`StringNotEquals`) evaluate to `true` both when the header is missing and when it has any value other than `AES256`. A single `Deny` statement therefore blocks unencrypted uploads, SSE-KMS uploads, and SSE-C uploads while allowing single-part and multipart `AES256` uploads (verified live in T1 in [`TEST_RESULTS.md`](../TEST_RESULTS.md)).

## Revisit if
SafeStore adopts SSE-KMS (alongside `source_selection_criteria` and KMS key permissions for replication), or if client workflows require headerless uploads relying solely on S3's built-in default SSE-S3 encryption.
