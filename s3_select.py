import json
import urllib.request

import boto3
from botocore.config import Config

s3 = boto3.client(
    "s3", endpoint_url="http://minio:9000", aws_access_key_id="minioadmin",
    aws_secret_access_key="minioadmin", region_name="ru-central1",
    config=Config(signature_version="s3v4"),
)
request = urllib.request.Request(
    "http://api:8000/api/v1/analytics/rebuild", method="POST",
    headers={"X-API-Key": "user-12345"},
)
with urllib.request.urlopen(request) as response:
    key = json.load(response)["key"]


def select(sql):
    result = s3.select_object_content(
        Bucket="docvault", Key=key, ExpressionType="SQL", Expression=sql,
        InputSerialization={"CSV": {"FileHeaderInfo": "USE"}},
        OutputSerialization={"JSON": {"RecordDelimiter": "\n"}},
    )
    stream = result["Payload"]
    try:
        content = b"".join(event["Records"]["Payload"] for event in stream if "Records" in event)
    finally:
        stream.close()
    return [json.loads(line) for line in content.decode().splitlines() if line]


rows = select("SELECT * FROM S3Object")
for owner in sorted({row["owner"] for row in rows}):
    value = owner.replace("'", "''")
    result = select(f"SELECT COUNT(*) AS total_files FROM S3Object s WHERE s.owner = '{value}'")
    print(owner, result)
for kind in sorted({row["type"] for row in rows}):
    value = kind.replace("'", "''")
    result = select(f"SELECT SUM(CAST(s.size_bytes AS INT)) AS total_size FROM S3Object s WHERE s.type = '{value}'")
    print(kind, result)
