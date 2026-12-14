import json
import os
import time
import uuid
from typing import Any, Dict, Iterable

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError, EventStreamError

from shared.app import accept
from shared.delivery import delivered
from shared.review import build_review_prompt


bedrock_agent_runtime = boto3.client(
    "bedrock-agent-runtime",
    region_name=os.getenv("AWS_REGION"),
    config=Config(read_timeout=300, connect_timeout=10),
)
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

    payload = extract_request_payload(event)
    pr = payload["pull_request"]
    attrs = {"pr": str(pr["number"]), "sha": pr["head"]["sha"]}
    stats = {"ToolCalls": 0, "KBLookups": 0, "ReviewSuccess": 0}
    start = time.monotonic()
    try:
        result = run_review(payload, attrs, stats)
        if not all(delivered(attrs, kind) for kind in ("comment", "slack")):
            raise RuntimeError("Missing GitHub or Slack delivery receipt")
        stats["ReviewSuccess"] = 1
        return result
    finally:
        stats["ReviewSeconds"] = round(time.monotonic() - start, 3)
        print(json.dumps({"_aws": {"Timestamp": int(time.time() * 1000),
                          "CloudWatchMetrics": [{"Namespace": "CodeBuddy", "Dimensions": [["Repository"]],
                          "Metrics": [{"Name": k} for k in stats]}]},
                          "Repository": os.environ["REPOSITORY"], **stats}))


def run_review(payload, attrs, stats):
    pr_context = build_pr_context(payload)
    prompt = build_agent_prompt(pr_context)
    session_id = payload.get("session_id") or str(uuid.uuid4())

    max_retries = 3
    agent_text = ""
    last_error = None

    for attempt in range(max_retries):
        try:
            response = bedrock_agent_runtime.invoke_agent(
                agentId=os.environ["AGENT_ID"],
                agentAliasId=os.environ["AGENT_ALIAS_ID"],
                sessionId=session_id,
                inputText=prompt,
                enableTrace=True,
                sessionState={"sessionAttributes": attrs},
            )
            agent_text = extract_completion_text(response.get("completion", []), stats)
            last_error = None
            break
        except (ClientError, EventStreamError) as exc:
            last_error = exc
            if attempt == max_retries - 1 or not should_retry_dependency_failure(exc):
                raise
            time.sleep(2 ** attempt)

    if last_error is not None:
        raise last_error

    return {
        "statusCode": 200,
        "headers": {"Content-Type": "application/json"},
        "body": json.dumps(
            {
                "message": "Review completed",
                "session_id": session_id,
                "agent_response": agent_text,
                "pull_request": pr_context.get("pull_request", {}),
            },
            ensure_ascii=False,
        ),
    }


def extract_request_payload(event: Dict[str, Any]) -> Dict[str, Any]:
    body = event.get("body")
    if isinstance(body, str) and body:
        return json.loads(body)
    if isinstance(body, dict):
        return body
    return event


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


def build_pr_context(payload: Dict[str, Any]) -> Dict[str, Any]:
    repository = payload.get("repository", {})
    pull_request = payload.get("pull_request", {})
    changed_files = payload.get("files", [])

    if not pull_request and payload.get("pr_url"):
        pull_request = {
            "html_url": payload["pr_url"],
            "title": payload.get("title", ""),
            "body": payload.get("description", ""),
            "number": payload.get("pull_number", "unknown"),
            "base": {"ref": payload.get("base_branch", "")},
            "head": {"ref": payload.get("head_branch", "")},
            "user": {"login": payload.get("author", "unknown")},
        }

    return {
        "repository": repository,
        "pull_request": pull_request,
        "changed_files": changed_files,
    }


def build_agent_prompt(pr_context: Dict[str, Any]) -> str:
    prefix = os.getenv(
        "AGENT_INSTRUCTION_PREFIX",
        "Use tools when needed to inspect pull request details, changed files, comments, complexity, test drafts, and refactoring suggestions.",
    )
    return f"{prefix}\n\n{build_review_prompt(pr_context)}"


def extract_completion_text(events: Iterable[Dict[str, Any]], stats) -> str:
    chunks = []
    for event in events:
        trace = event.get("trace", {}).get("trace", {}).get("orchestrationTrace", {})
        invocation = trace.get("invocationInput", {})
        stats["ToolCalls"] += int("actionGroupInvocationInput" in invocation)
        stats["KBLookups"] += int("knowledgeBaseLookupInput" in invocation)
        chunk = event.get("chunk")
        if not chunk:
            continue
        data = chunk.get("bytes", b"")
        if isinstance(data, (bytes, bytearray)):
            chunks.append(data)
        elif isinstance(data, str):
            chunks.append(data.encode())
    return b"".join(chunks).decode().strip()


def should_retry_dependency_failure(exc: Exception) -> bool:
    text = str(exc).lower()
    return "dependencyfailedexception" in text or "received failed response from api execution" in text
