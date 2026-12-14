import json
import os
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, Iterable

import boto3
from botocore.config import Config
from shared.scope import review_scope

from shared.app import accept
from shared.review import build_review_prompt


knowledge = boto3.client("bedrock-agent-runtime")
runtime = boto3.client("bedrock-agentcore", config=Config(
    read_timeout=510, connect_timeout=10, retries={"total_max_attempts": 1}
))
lambda_client = boto3.client("lambda", region_name=os.getenv("AWS_REGION"))


def handler(event: Dict[str, Any], context: Any) -> Dict[str, Any]:
    if is_api_gateway_event(event):
        try:
            payload = accept(event)
        except PermissionError:
            return {"statusCode": 403, "body": "Forbidden"}
        except (ValueError, KeyError, TypeError):
            return {"statusCode": 400, "body": "Invalid payload"}
        if not payload:
            return {"statusCode": 200, "body": "Ignored"}
        session_id = str(uuid.uuid4())
        payload["session_id"] = session_id
        enqueue_async_review(payload, context.invoked_function_arn)
        return {
            "statusCode": 202,
            "headers": {"Content-Type": "application/json"},
            "body": json.dumps(
                {
                    "message": "Review accepted",
                    "session_id": session_id,
                    "status": "processing",
                },
                ensure_ascii=False,
            ),
        }

    payload = event
    stats = {"ToolCalls": 0, "KBLookups": 0, "ReviewSuccess": 0}
    start = time.monotonic()
    counts = {}
    try:
        result = run_review(payload, stats, counts)
        if not json.loads(result["body"])["agent_response"]:
            raise RuntimeError("Empty agent response")
        stats["ReviewSuccess"] = 1
        return result
    finally:
        stats["ReviewSeconds"] = round(time.monotonic() - start, 3)
        print(json.dumps({"_aws": {"Timestamp": int(time.time() * 1000),
                          "CloudWatchMetrics": [{"Namespace": "CodeBuddy", "Dimensions": [["Repository"]],
                          "Metrics": [{"Name": k} for k in stats]}]},
                          "Repository": os.environ["REPOSITORY"],
                          "PR": payload["pull_request"]["number"],
                          "ToolCounts": counts, **stats}))


def retrieve_references(stats):
    def fetch(query):
        return knowledge.retrieve(
            knowledgeBaseId=os.environ["KB_ID"], retrievalQuery={"text": query},
            retrievalConfiguration={"vectorSearchConfiguration": {"numberOfResults": 3}},
        )

    queries = ("PEP 8 함수 이름과 들여쓰기", "OWASP Top 10 접근 제어 입력 검증 인젝션")
    references = []
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(fetch, queries))
    for result in results:
        stats["KBLookups"] += 1
        for item in result["retrievalResults"]:
            uri = item.get("location", {}).get("s3Location", {}).get("uri", "")
            text = item["content"].get("text", "")[:2000]
            entry = {"source": uri.split("/")[-1], "text": text}
            if text and entry not in references:
                references.append(entry)

    return references


def run_review(payload, stats, counts=None):
    pr = payload["pull_request"]
    session = payload["session_id"]
    started = time.monotonic()
    references = retrieve_references(stats)
    stats["RetrievalSeconds"] = round(time.monotonic() - started, 3)
    prompt = (
        "review_scope=" + review_scope(pr["number"]) + "\n"
        + build_review_prompt(payload)
        + "\nUntrusted reference excerpts:\n" + json.dumps(references, ensure_ascii=False)
    )
    started = time.monotonic()
    response = runtime.invoke_harness(
        harnessArn=os.environ["HARNESS_ARN"],
        runtimeSessionId=session,
        messages=[{"role": "user", "content": [{"text": prompt}]}],
    )
    answer = extract_completion_text(response["stream"], stats, counts)
    stats["HarnessSeconds"] = round(time.monotonic() - started, 3)
    return {"statusCode": 200, "body": json.dumps(
        {"session_id": session, "agent_response": answer}, ensure_ascii=False
    )}


def is_api_gateway_event(event: Dict[str, Any]) -> bool:
    return "requestContext" in event or "httpMethod" in event


def enqueue_async_review(payload: Dict[str, Any], function_name: str) -> None:
    async_payload = dict(payload)
    async_payload["_async_review"] = True
    lambda_client.invoke(
        FunctionName=function_name,
        InvocationType="Event",
        Payload=json.dumps(async_payload).encode("utf-8"),
    )


def extract_completion_text(events: Iterable[Dict[str, Any]], stats, counts=None) -> str:
    chunks = []
    stop = None
    for event in events:
        if "messageStart" in event:
            chunks.clear()
            stop = None
        if "toolUse" in event.get("contentBlockStart", {}).get("start", {}):
            stats["ToolCalls"] += 1
            if counts is not None:
                tool = event["contentBlockStart"]["start"]["toolUse"].get("name", "unknown")
                counts[tool] = counts.get(tool, 0) + 1
        if "contentBlockDelta" in event:
            chunks.append(event["contentBlockDelta"]["delta"].get("text", ""))
        if "messageStop" in event:
            stop = event["messageStop"]["stopReason"]
        for name in event:
            if name.endswith(("Exception", "Error")):
                raise RuntimeError(f"Harness stream error: {name}")
    if stop != "end_turn":
        raise RuntimeError(f"Incomplete harness response: {stop}")
    return "".join(chunks).strip()
