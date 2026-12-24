import argparse
import mimetypes
import os
import sys
import uuid

import boto3
from botocore.exceptions import ClientError


def parse_args():
    parser = argparse.ArgumentParser(
        description="Verify SafeStore S3 soft-delete recovery via delete marker removal."
    )
    parser.add_argument(
        "--primary-bucket",
        required=True,
        help="Name of the primary S3 bucket (from: terraform output -raw primary_bucket_name)",
    )
    parser.add_argument(
        "--file",
        required=True,
        dest="source_file",
        help="Path to a local file to upload, delete, and recover",
    )
    parser.add_argument(
        "--region",
        default="us-east-1",
        help="AWS region of the primary bucket (default: us-east-1)",
    )
    return parser.parse_args()


def find_latest_delete_marker(s3_client, bucket, key):
    paginator = s3_client.get_paginator("list_object_versions")
    for page in paginator.paginate(Bucket=bucket, Prefix=key):
        for marker in page.get("DeleteMarkers", []):
            if marker["Key"] == key and marker.get("IsLatest"):
                return marker
    return None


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


def verify_recovery(s3_client, primary_bucket, key_name, file_content):
    # 2. Delete it (standard delete - creates a delete marker)
    print("2. Deleting test file (standard delete)...")
    try:
        s3_client.delete_object(Bucket=primary_bucket, Key=key_name)
        print("Delete request sent.")
    except ClientError as e:
        print(f"FAIL: Failed to delete test file: {e}")
        return False

    # 3. Confirm the file looks gone from a normal caller's perspective
    print("3. Verifying object is gone via head_object...")
    try:
        s3_client.head_object(Bucket=primary_bucket, Key=key_name)
        print("FAIL: Object is still accessible after delete.")
        return False
    except ClientError as e:
        status_code = e.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
        if status_code == 404:
            print("Confirmed: Object is gone (returned 404).")
        else:
            print(f"FAIL: Unexpected error checking deleted object: {e}")
            return False

    # 4. Find the current delete marker specifically (paginated)
    print("4. Listing object versions to find the current delete marker...")
    try:
        current_marker = find_latest_delete_marker(s3_client, primary_bucket, key_name)
    except ClientError as e:
        print(f"FAIL: Could not list object versions: {e}")
        return False

    if not current_marker:
        print("FAIL: No current delete marker found.")
        return False

    version_id = current_marker["VersionId"]
    print(f"Found current delete marker. VersionId: {version_id}")

    # 5. Delete the delete marker itself to restore the object
    print(f"5. Deleting delete marker (VersionId: {version_id}) to restore object...")
    try:
        s3_client.delete_object(
            Bucket=primary_bucket, Key=key_name, VersionId=version_id
        )
        print("Delete marker deleted.")
    except ClientError as e:
        print(f"FAIL: Could not delete marker: {e}")
        return False

    # 6. Confirm the file is accessible again
    print("6. Verifying object is restored via head_object...")
    try:
        response = s3_client.head_object(Bucket=primary_bucket, Key=key_name)
        print("Confirmed: Object is restored.")
    except ClientError as e:
        print(f"FAIL: Failed to restore object. Details: {e}")
        return False

    # 7. Prove the restored file matches the original bytes exactly
    print("7. Comparing restored object size and content...")
    restored_size = response["ContentLength"]
    expected_size = len(file_content)

    if restored_size != expected_size:
        print(
            f"FAIL: Size mismatch! Expected {expected_size} bytes, "
            f"got {restored_size} bytes."
        )
        return False

    try:
        restored_obj = s3_client.get_object(Bucket=primary_bucket, Key=key_name)
        restored_content = restored_obj["Body"].read()
    except ClientError as e:
        print(f"FAIL: Could not download restored object: {e}")
        return False

    if restored_content != file_content:
        print("FAIL: Content mismatch.")
        return False

    print("PASS: Restored file matches original exactly.")
    return True


def test_recovery(primary_bucket, source_file, region):
    try:
        with open(source_file, "rb") as f:
            file_content = f.read()
    except OSError as e:
        print(f"FAIL: Could not read source file '{source_file}': {e}")
        sys.exit(1)

    basename = os.path.basename(source_file)
    key_name = f"safestore-recovery-test/{uuid.uuid4().hex}-{basename}"
    s3_client = boto3.client("s3", region_name=region)

    print(f"Starting recovery test on bucket: {primary_bucket} ({region})")
    print(f"Test Key: {key_name}")

    # 1. Upload the file
    print(f"1. Uploading test file: {key_name}...")
    content_type, _ = mimetypes.guess_type(basename)
    if not content_type:
        content_type = "application/octet-stream"

    try:
        s3_client.put_object(
            Bucket=primary_bucket,
            Key=key_name,
            Body=file_content,
            ServerSideEncryption="AES256",
            ContentType=content_type,
        )
        print(f"Upload successful. Content-Type: {content_type}")
    except ClientError as e:
        print(f"FAIL: Could not upload test file: {e}")
        sys.exit(1)

    passed = False
    cleanup_ok = True
    try:
        passed = verify_recovery(s3_client, primary_bucket, key_name, file_content)
    finally:
        print("Cleaning up test object versions from primary bucket...")
        try:
            cleanup_primary_key(s3_client, primary_bucket, key_name)
            print("Primary bucket cleanup completed.")
            print(
                "Note: If CRR replicated the upload before cleanup, that copy remains "
                "in the backup bucket because version deletes are not replicated."
            )
        except ClientError as e:
            print(f"FAIL: Error during primary bucket cleanup: {e}")
            cleanup_ok = False

    if not (passed and cleanup_ok):
        sys.exit(1)


if __name__ == "__main__":
    cli_args = parse_args()
    test_recovery(
        primary_bucket=cli_args.primary_bucket,
        source_file=cli_args.source_file,
        region=cli_args.region,
    )
