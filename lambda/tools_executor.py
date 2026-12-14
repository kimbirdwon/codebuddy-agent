import hmac
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict

from shared.scope import signature, verify_scope
from tools.complexity import analyze_complexity
from tools.github_pr import (
    get_pull_request,
    post_pr_comment,
    send_slack_message,
    review_notification,
)
from tools.jira import create_jira_ticket
from tools.refactor import suggest_refactor
from tools.testgen import generate_unit_test


def handler(event: Dict[str, Any], context: Any) -> Dict[str, Any]:
    """Gateway supplies the input fields directly and the tool name in ClientContext."""
    name = context.client_context.custom["bedrockAgentCoreToolName"]
    operation = name.removeprefix("review___")
    start = time.monotonic()
    error = None
    try:
        return execute(operation, event)
    except Exception as exc:
        error = type(exc).__name__
        raise
    finally:
        print(json.dumps({"event": "tool_execution", "tool": operation, "error": error,
                          "durationMs": round((time.monotonic() - start) * 1000)}))


def execute(operation, event):
    args = dict(event)
    if operation in {"analyze_complexity", "generate_unit_test", "suggest_refactor"}:
        return dispatch_operation(operation, args)
    token = args.pop("review_scope")
    number = verify_scope(token)
    owner, repo = os.environ["REPOSITORY"].split("/")
    if operation in {"get_pull_request", "post_pr_comment"}:
        if (args["owner"], args["repo"], int(args["pull_number"])) != (owner, repo, number):
            raise PermissionError("Wrong repository or PR")
        if operation == "post_pr_comment" and token in args["body"]:
            raise ValueError("Remove private scope from comment")
    elif operation == "create_jira_ticket":
        if token in args["description"] or token in args["summary"]:
            raise ValueError("Remove private scope from issue")
        args["number"] = number
    elif operation == "send_slack_message":
        if not hmac.compare_digest(args.pop("receipt", ""), signature("posted", token)):
            raise PermissionError("Post the review before notifying Slack")
        args["text"] = review_notification(number, args["text"])
    else:
        raise ValueError("Unknown gateway tool")
    result = dispatch_operation(operation, args)
    if operation == "post_pr_comment":
        result["receipt"] = signature("posted", token)
    return result


def analyze_with_suggestions(code):
    result = analyze_complexity(code)
    failures = {}

    def generate(name, fn):
        started = time.monotonic()
        error = None
        try:
            output = fn(code)
            if not output or not all(output.values()):
                raise ValueError("Empty model output")
            return output
        except Exception as exc:
            error = type(exc).__name__
            raise
        finally:
            print(json.dumps({"event": "analysis_step", "tool": name, "error": error,
                              "durationMs": round((time.monotonic() - started) * 1000)}))

    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs = [(name, pool.submit(generate, name, fn)) for name, fn in (
            ("generate_unit_test", generate_unit_test), ("suggest_refactor", suggest_refactor))]
        for name, future in jobs:
            try:
                result.update(future.result())
            except Exception as exc:
                failures[name] = type(exc).__name__
    if failures:
        result["analysis_errors"] = failures
    return result


def dispatch_operation(operation: str, args: Dict[str, Any]) -> Dict[str, Any]:
    if operation in {"get_pull_request", "/pull-request"}:
        return get_pull_request(args["owner"], args["repo"], int(args["pull_number"]), int(args.get("chunk", 0)))

    if operation in {"create_jira_ticket", "/jira/ticket"}:
        return create_jira_ticket(args["summary"], args["description"], args["number"],
                                  args.get("priority", "Medium"))

    if operation in {"post_pr_comment", "/pull-request/comment"}:
        return post_pr_comment(args["owner"], args["repo"], int(args["pull_number"]), args["body"])

    if operation in {"send_slack_message", "/slack/message"}:
        return send_slack_message(args["text"])

    if operation in {"analyze_complexity", "/complexity/analyze"}:
        if args.get("include_suggestions") is True:
            return analyze_with_suggestions(args["code"])
        return analyze_complexity(args["code"])

    if operation in {"generate_unit_test", "/unit-test/generate"}:
        return generate_unit_test(args["code"])

    if operation in {"suggest_refactor", "/refactor/suggest"}:
        return suggest_refactor(args["code"], args.get("focus", "maintainability"))

    raise ValueError(f"Unsupported operation: {operation}")
