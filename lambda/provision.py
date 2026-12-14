"""CloudFormation helpers for index readiness and initial KB ingestion."""
import hashlib
import json
import os
import time

import boto3
import requests
from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest

MAPPING = {
    "settings": {"index": {"knn": True}},
    "mappings": {"properties": {
        "embedding": {"type": "knn_vector", "dimension": 1024,
                      "method": {"engine": "faiss", "name": "hnsw", "space_type": "cosinesimil"}},
        "content": {"type": "text"},
        "metadata": {"type": "text", "index": False},
    }},
}


def index_request(method, url):
    body = json.dumps(MAPPING).encode() if method == "PUT" else b""
    req = AWSRequest(method=method, url=url, data=body, headers={"Content-Type": "application/json"})
    req.headers["x-amz-content-sha256"] = hashlib.sha256(body).hexdigest()
    creds = boto3.Session().get_credentials().get_frozen_credentials()
    SigV4Auth(creds, "aoss", os.environ["AWS_REGION"]).add_auth(req)
    return requests.request(method, url, data=body, headers=dict(req.headers), timeout=12)


def ensure_index(props, deadline):
    url = props["Endpoint"] + "/" + props["IndexName"]
    created = False
    while time.monotonic() < deadline:
        response = index_request("GET", url)
        if response.ok:
            mapping = response.json()[props["IndexName"]]["mappings"]["properties"]
            if mapping["embedding"]["dimension"] != 1024:
                raise ValueError("Vector dimension mismatch")
            time.sleep(30)  # KB validation can lag the first successful index read.
            return
        if response.status_code == 404 and not created:
            response = index_request("PUT", url)
            created = response.ok or "resource_already_exists_exception" in response.text
        if not created and response.status_code not in (401, 403, 404, 429, 500, 502, 503):
            response.raise_for_status()
        time.sleep(8)
    raise TimeoutError("OpenSearch index did not become readable")


def ingest(props, deadline, request_id):
    client = boto3.client("bedrock-agent")
    ids = {"knowledgeBaseId": props["KnowledgeBaseId"], "dataSourceId": props["DataSourceId"]}
    job = client.start_ingestion_job(**ids, clientToken=request_id)["ingestionJob"]
    while time.monotonic() < deadline:
        job = client.get_ingestion_job(**ids, ingestionJobId=job["ingestionJobId"])["ingestionJob"]
        if job["status"] == "COMPLETE":
            counts = job["statistics"]
            if counts["numberOfDocumentsScanned"] < 2 or counts["numberOfDocumentsFailed"]:
                raise RuntimeError("Check both S3 rule documents")
            return
        if job["status"] in ("FAILED", "STOPPED"):
            raise RuntimeError("Inspect KB ingestion job " + job["ingestionJobId"])
        time.sleep(10)
    raise TimeoutError("KB ingestion exceeded the provisioning window")


def handler(event, context):
    response = {key: event[key] for key in ("StackId", "RequestId", "LogicalResourceId")}
    response["PhysicalResourceId"] = event.get("PhysicalResourceId", event["RequestId"])
    response["Status"] = "SUCCESS"
    try:
        # The stack owns the collection. Never remove the supplied S3 bucket.
        if event["RequestType"] != "Delete":
            props = event["ResourceProperties"]
            deadline = time.monotonic() + context.get_remaining_time_in_millis() / 1000 - 75
            if event["ResourceType"] == "Custom::VectorIndex":
                ensure_index(props, deadline)
            else:
                ingest(props, deadline, event["RequestId"])
    except Exception as exc:
        response.update(Status="FAILED", Reason=str(exc)[:600])
    requests.put(event["ResponseURL"], data=json.dumps(response).encode(),
                 headers={"Content-Type": ""}, timeout=15).raise_for_status()
