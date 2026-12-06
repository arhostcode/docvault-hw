import io
import json
import subprocess
import time
from pathlib import Path

import boto3
from boto3.s3.transfer import TransferConfig
from botocore.config import Config


def mc(*args):
    subprocess.run(["mc", "--json", *args], check=True)


mc("alias", "set", "local", "http://minio:9000", "minioadmin", "minioadmin")
mc("alias", "set", "cold", "http://minio-cold:9000", "minioadmin", "minioadmin")
mc("mb", "--ignore-existing", "cold/docvault-cold")
mc("ilm", "tier", "add", "minio", "local", "COLD", "--endpoint", "http://minio-cold:9000",
   "--access-key", "minioadmin", "--secret-key", "minioadmin", "--bucket", "docvault-cold")
mc("admin", "config", "set", "local", "notify_webhook:primary",
   "enable=on", "endpoint=http://worker:8090", "queue_limit=10000")
mc("admin", "service", "restart", "local")
for _ in range(30):
    result = subprocess.run(
        ["mc", "alias", "set", "local", "http://minio:9000", "minioadmin", "minioadmin"],
        capture_output=True,
    )
    if result.returncode == 0:
        break
    time.sleep(1)
else:
    raise RuntimeError("MinIO did not start")
mc("event", "add", "local/docvault", "arn:minio:sqs::primary:webhook",
   "--event", "put", "--prefix", "docs/", "--suffix", ".pdf")

s3 = boto3.client(
    "s3", endpoint_url="http://minio:9000", aws_access_key_id="minioadmin",
    aws_secret_access_key="minioadmin", region_name="ru-central1",
    config=Config(signature_version="s3v4"),
)
bucket = "docvault"
root = Path(__file__).parent
pdf = (root / "docs/task.pdf").read_bytes()
s3.put_bucket_versioning(Bucket=bucket, VersioningConfiguration={"Status": "Enabled"})
for _ in range(3):
    result = s3.put_object(
        Bucket=bucket, Key="docs/user-12345/originals/contract.pdf", Body=pdf,
        ContentType="application/pdf", Metadata={"owner": "user-12345", "filename": "contract.pdf"},
        Tagging="type=original&visibility=private",
    )
    print("contract.pdf version:", result["VersionId"])
s3.put_object(Bucket=bucket, Key="public/example.txt", Body=b"Public example\n", ContentType="text/plain")
s3.put_bucket_policy(Bucket=bucket, Policy=(root / "config/bucket-policy.json").read_text())
s3.put_bucket_lifecycle_configuration(
    Bucket=bucket, LifecycleConfiguration=json.loads((root / "config/lifecycle.json").read_text()),
)

mib = 1024 * 1024
xref = pdf.rsplit(b"startxref", 1)[1].split()[0]
footer = b"\nstartxref\n" + xref + b"\n%%EOF\n"
big = pdf + b"\n%" + b" " * (50 * mib - len(pdf) - 2 - len(footer)) + footer
s3.upload_fileobj(
    io.BytesIO(big), bucket, "docs/user-12345/originals/big.pdf",
    ExtraArgs={"ContentType": "application/pdf",
               "Metadata": {"owner": "user-12345", "filename": "big.pdf"},
               "Tagging": "type=original&visibility=private"},
    Config=TransferConfig(multipart_threshold=5 * mib, multipart_chunksize=5 * mib),
)
head = s3.head_object(Bucket=bucket, Key="docs/user-12345/originals/big.pdf")
print("big.pdf:", head["ContentLength"], "bytes, ETag:", head["ETag"])
