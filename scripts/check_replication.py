import argparse
import mimetypes
import sys
import time
import uuid

import boto3
from botocore.exceptions import ClientError

FILE_CONTENT = b"SafeStore replication verification content"


def parse_args():
    parser = argparse.ArgumentParser(
        description="Verify SafeStore S3 cross-region replication end-to-end."
    )
    parser.add_argument(
        "--primary-bucket",
        required=True,
        help="Name of the primary S3 bucket (from: terraform output -raw primary_bucket_name)",
    )
    parser.add_argument(
        "--backup-bucket",
        required=True,
        help="Name of the backup S3 bucket (from: terraform output -raw backup_bucket_name)",
    )
    parser.add_argument(
        "--primary-region",
        default="us-east-1",
        help="AWS region of the primary bucket (default: us-east-1)",
    )
    parser.add_argument(
        "--backup-region",
        default="eu-west-1",
        help="AWS region of the backup bucket (default: eu-west-1)",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=600,
        help="Maximum seconds to wait for replication (default: 600)",
    )
    parser.add_argument(
        "--sleep",
        type=int,
        default=5,
        help="Polling interval in seconds (default: 5)",
    )
    args = parser.parse_args()
    if args.timeout <= 0 or args.sleep <= 0:
        parser.error("--timeout and --sleep must be positive integers.")
    return args


def cleanup_primary_key(s3_client, bucket, key):
    paginator = s3_client.get_paginator("list_object_versions")
    for page in paginator.paginate(Bucket=bucket, Prefix=key):
        for version in page.get("Versions", []):
            if version["Key"] == key:
                s3_client.delete_object(
                    Bucket=bucket, Key=key, VersionId=version["VersionId"]
                )
        for marker in page.get("DeleteMarkers", []):
            if marker["Key"] == key:
                s3_client.delete_object(
                    Bucket=bucket, Key=key, VersionId=marker["VersionId"]
                )


def verify_replicated_object(
    s3_primary,
    s3_backup,
    primary_bucket,
    backup_bucket,
    key_name,
    timeout_seconds,
    sleep_seconds,
):
    # 2. Poll the backup bucket until the object appears or timeout expires
    print(
        f"\n2. Polling backup bucket for replicated file "
        f"(timeout {timeout_seconds}s, interval {sleep_seconds}s)..."
    )
    deadline = time.monotonic() + timeout_seconds
    attempt = 0
    backup_meta = None

    while True:
        attempt += 1
        print(f"Attempt {attempt}: Checking backup bucket...")
        try:
            backup_meta = s3_backup.head_object(Bucket=backup_bucket, Key=key_name)
            print("Found: File has replicated to the backup bucket.")
            break
        except ClientError as e:
            status_code = e.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
            if status_code == 404:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    print(
                        f"\nFAIL: Replication timed out after {timeout_seconds}s. "
                        "File never appeared in the backup bucket."
                    )
                    return False
                wait = min(sleep_seconds, remaining)
                print(f"Not found yet. Sleeping {wait:.0f}s...")
                time.sleep(wait)
            else:
                print(f"FAIL: Error checking backup bucket: {e}")
                return False

    # 3. Verify replicated size and content match the original upload
    print("\n3. Verifying replicated object size and content in backup bucket...")
    if backup_meta["ContentLength"] != len(FILE_CONTENT):
        print(
            f"FAIL: Backup size mismatch! Expected {len(FILE_CONTENT)} bytes, "
            f"got {backup_meta['ContentLength']} bytes."
        )
        return False

    try:
        backup_body = s3_backup.get_object(Bucket=backup_bucket, Key=key_name)[
            "Body"
        ].read()
    except ClientError as e:
        print(f"FAIL: Could not read replicated object from backup bucket: {e}")
        return False

    if backup_body != FILE_CONTENT:
        print("FAIL: Replicated object content does not match original.")
        return False
    print("Confirmed: Backup object size and content match original.")

    # 4. Poll x-amz-replication-status on the primary object until COMPLETED or deadline
    print("\n4. Polling replication status on the primary bucket...")
    status_attempt = 0
    while True:
        status_attempt += 1
        try:
            primary_meta = s3_primary.head_object(Bucket=primary_bucket, Key=key_name)
        except ClientError as e:
            print(f"FAIL: Error checking primary bucket metadata: {e}")
            return False

        replication_status = primary_meta.get("ReplicationStatus", "UNKNOWN")
        print(f"Status attempt {status_attempt}: ReplicationStatus = {replication_status}")

        if replication_status == "COMPLETED":
            print("\nPASS: Replication verified. Status is COMPLETED.")
            return True

        if replication_status == "FAILED":
            print("\nFAIL: Primary ReplicationStatus is FAILED.")
            return False

        remaining = deadline - time.monotonic()
        if remaining <= 0:
            print(
                f"\nFAIL: Timed out after {timeout_seconds}s waiting for primary "
                f"ReplicationStatus to reach COMPLETED (last status: '{replication_status}')."
            )
            return False

        wait = min(sleep_seconds, remaining)
        print(f"Status not yet COMPLETED. Sleeping {wait:.0f}s...")
        time.sleep(wait)


def test_replication(
    primary_bucket,
    backup_bucket,
    primary_region,
    backup_region,
    timeout_seconds,
    sleep_seconds,
):
    s3_primary = boto3.client("s3", region_name=primary_region)
    s3_backup = boto3.client("s3", region_name=backup_region)
    key_name = f"safestore-replication-test/replication_test_{uuid.uuid4().hex}.txt"

    print("Starting replication test.")
    print(f"Primary Bucket: {primary_bucket} ({primary_region})")
    print(f"Backup Bucket:  {backup_bucket} ({backup_region})")
    print(f"Test Key:       {key_name}")

    # 1. Upload a uniquely named test file to primary
    print("\n1. Uploading test file to primary bucket...")
    content_type, _ = mimetypes.guess_type(key_name)
    if not content_type:
        content_type = "application/octet-stream"

    try:
        s3_primary.put_object(
            Bucket=primary_bucket,
            Key=key_name,
            Body=FILE_CONTENT,
            ServerSideEncryption="AES256",
            ContentType=content_type,
        )
        print("Upload to primary successful.")
    except ClientError as e:
        print(f"FAIL: Could not upload to primary bucket. Details: {e}")
        sys.exit(1)

    passed = False
    cleanup_ok = True
    try:
        passed = verify_replicated_object(
            s3_primary=s3_primary,
            s3_backup=s3_backup,
            primary_bucket=primary_bucket,
            backup_bucket=backup_bucket,
            key_name=key_name,
            timeout_seconds=timeout_seconds,
            sleep_seconds=sleep_seconds,
        )
    finally:
        print("\nCleaning up test object versions from primary bucket...")
        try:
            cleanup_primary_key(s3_primary, primary_bucket, key_name)
            print("Primary bucket cleanup completed.")
            print(
                "Note: Any replicated copy in the backup bucket is intentionally "
                "retained because the backup bucket policy blocks direct deletes."
            )
        except ClientError as e:
            print(f"FAIL: Error during primary bucket cleanup: {e}")
            cleanup_ok = False

    if not (passed and cleanup_ok):
        sys.exit(1)


if __name__ == "__main__":
    cli_args = parse_args()
    test_replication(
        primary_bucket=cli_args.primary_bucket,
        backup_bucket=cli_args.backup_bucket,
        primary_region=cli_args.primary_region,
        backup_region=cli_args.backup_region,
        timeout_seconds=cli_args.timeout,
        sleep_seconds=cli_args.sleep,
    )
