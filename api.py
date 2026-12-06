import csv
import io
import os
import re
from datetime import datetime, timezone
from urllib.parse import quote, unquote
from uuid import uuid4

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError
from fastapi import FastAPI, File, Request, UploadFile
from fastapi.responses import JSONResponse


def client(endpoint):
    return boto3.client(
        "s3", endpoint_url=endpoint,
        aws_access_key_id=os.getenv("S3_ACCESS_KEY", "minioadmin"),
        aws_secret_access_key=os.getenv("S3_SECRET_KEY", "minioadmin"),
        region_name=os.getenv("S3_REGION", "ru-central1"),
        config=Config(signature_version="s3v4", s3={"addressing_style": "path"}),
    )


bucket = os.getenv("S3_BUCKET", "docvault")
s3 = client(os.getenv("S3_ENDPOINT", "http://localhost:9000"))
signer = client(os.getenv("S3_PUBLIC_ENDPOINT", "http://localhost:9000"))
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)


def objects(prefix=""):
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefix):
        yield from page.get("Contents", [])


@app.middleware("http")
async def authenticate(request: Request, call_next):
    keys = request.headers.getlist("x-api-key")
    if len(keys) != 1 or not re.fullmatch(r"[A-Za-z0-9_-]+", keys[0]):
        return JSONResponse({"error": "UNAUTHORIZED"}, status_code=401)
    request.state.owner = keys[0]
    return await call_next(request)


@app.exception_handler(ClientError)
async def s3_error(request: Request, error: ClientError):
    code = error.response["Error"]["Code"]
    if code in {"NoSuchKey", "NotFound", "404"}:
        return JSONResponse({"error": "NOT_FOUND"}, status_code=404)
    if code in {"AccessDenied", "403"}:
        return JSONResponse({"error": "FORBIDDEN"}, status_code=403)
    return JSONResponse({"error": "STORAGE_UNAVAILABLE"}, status_code=503)


@app.post("/api/v1/documents", status_code=201)
def upload_document(request: Request, file: UploadFile = File(...)):
    filename = file.filename or ""
    if file.content_type != "application/pdf" or not filename.lower().endswith(".pdf"):
        return JSONResponse({"error": "UNSUPPORTED_FORMAT"}, status_code=415)
    owner = request.state.owner
    doc_id = str(uuid4())
    metadata = {"owner": owner, "filename": filename}
    if not filename.isascii():
        metadata["filename"] = quote(filename, safe="")
        metadata["filename-encoding"] = "percent-utf8"
    s3.put_object(
        Bucket=bucket, Key=f"docs/{owner}/originals/{doc_id}.pdf", Body=file.file,
        ContentType="application/pdf", Metadata=metadata,
        Tagging="type=original&visibility=private",
    )
    return {"doc_id": doc_id, "filename": filename}


@app.get("/api/v1/documents")
def list_documents(request: Request):
    prefix = f"docs/{request.state.owner}/originals/"
    documents = []
    for obj in objects(prefix):
        name = obj["Key"][len(prefix):]
        if not name.endswith(".pdf") or "/" in name:
            continue
        metadata = s3.head_object(Bucket=bucket, Key=obj["Key"]).get("Metadata", {})
        filename = metadata.get("filename", name)
        if metadata.get("filename-encoding") == "percent-utf8":
            filename = unquote(filename)
        documents.append({
            "doc_id": name.removesuffix(".pdf"), "filename": filename,
            "size": obj["Size"], "uploaded_at": obj["LastModified"].isoformat(),
        })
    return {"documents": documents}


@app.get("/api/v1/documents/{doc_id}/url")
def download_url(request: Request, doc_id: str):
    if not re.fullmatch(r"[A-Za-z0-9_-]+", doc_id):
        return JSONResponse({"error": "NOT_FOUND"}, status_code=404)
    owner = request.state.owner
    key = f"docs/{owner}/originals/{doc_id}.pdf"
    head = s3.head_object(Bucket=bucket, Key=key)
    if head.get("Metadata", {}).get("owner") != owner:
        return JSONResponse({"error": "FORBIDDEN"}, status_code=403)
    url = signer.generate_presigned_url(
        "get_object", Params={"Bucket": bucket, "Key": key}, ExpiresIn=3600,
    )
    return {"url": url, "expires_in": 3600}


@app.post("/api/v1/analytics/rebuild")
def rebuild_analytics():
    output = io.StringIO(newline="")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(["owner", "type", "size_bytes"])
    for obj in objects():
        key = obj["Key"]
        head = s3.head_object(Bucket=bucket, Key=key)
        tags = {t["Key"]: t["Value"] for t in s3.get_object_tagging(Bucket=bucket, Key=key)["TagSet"]}
        parts = key.split("/")
        fallback = parts[1] if len(parts) > 2 and parts[0] == "docs" else "system"
        owner = head.get("Metadata", {}).get("owner") or fallback
        writer.writerow([owner, tags.get("type", "unknown"), head["ContentLength"]])
    day = datetime.now(timezone.utc).date().isoformat()
    key = f"analytics/{day}/audit_report.csv"
    s3.put_object(Bucket=bucket, Key=key, Body=output.getvalue().encode(), ContentType="text/csv")
    return {"status": "ok", "key": key}
