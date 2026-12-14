"""CloudShell: python3 check_deployment.py [--results]. No PR or notifications created."""
import argparse
import hashlib
import hmac
import json
import time
from pathlib import Path

import boto3
import requests

session = boto3.Session(region_name="ap-northeast-2")
stack = "codebuddy"
stamp = Path.home() / ".codebuddy-review-start"
failures = []


def check(label, operation):
    try:
        print("PASS", label, operation())
    except Exception as exc:
        failures.append(label)
        print("FAIL", label, type(exc).__name__,
              getattr(exc, "response", {}).get("Error", {}).get("Code", "")
              if isinstance(getattr(exc, "response", None), dict) else "",
              str(exc) if isinstance(exc, ValueError) and type(exc) is ValueError else "")


def require(condition, info):
    if not condition:
        raise ValueError(str(info))
    return info


def results():
    logs = session.client("logs")
    start = int(stamp.read_text()) if stamp.exists() else int((time.time()-3600)*1000)
    pages = logs.get_paginator("filter_log_events").paginate(
        logGroupName="/aws/lambda/codebuddy-review", startTime=start)
    rows = []
    keys = ["ReviewSuccess", "KBLookups", "ToolCalls", "ReviewSeconds"]
    for page in pages:
        for event in page["events"]:
            msg = event["message"].strip()
            if "[ERROR]" in msg:
                print("ERROR", event["timestamp"], msg.split("[ERROR]")[-1].split(":")[0][:60])
            if not msg.startswith("{"):
                continue
            try:
                row = json.loads(msg)
            except json.JSONDecodeError:
                continue
            if all(k in row for k in keys):
                rows.append(row)
                print(event["timestamp"], {k: row[k] for k in keys +
                      ["PR", "RetrievalSeconds", "HarnessSeconds", "ToolCounts"] if k in row})
    if not rows:
        raise SystemExit("No completed review yet. Check GitHub delivery and Lambda logs.")
    print("Attempts", len(rows), "Averages", {k: round(sum(r[k] for r in rows)/len(rows), 3) for k in keys})


def run():
    cf = session.client("cloudformation")
    s = cf.describe_stacks(StackName=stack)["Stacks"][0]
    require(s["StackStatus"] in ("CREATE_COMPLETE", "UPDATE_COMPLETE"), s["StackStatus"])
    out = {i["OutputKey"]: i["OutputValue"] for i in s["Outputs"]}
    params = {i["ParameterKey"]: i["ParameterValue"] for i in s["Parameters"]}
    url = out["ReviewApiUrl"]
    print("NEW Webhook URL", url)
    print("Repository", params["Repository"], "KB", out["KnowledgeBaseId"])
    ctrl = session.client("bedrock-agentcore-control")

    def harness():
        status = ctrl.get_harness(harnessId=out["HarnessArn"].split("/")[-1])["harness"]["status"]
        return require(status == "READY", status)

    def tools():
        gateway = out["GatewayUrl"].split("//")[1].split(".")[0]
        g = ctrl.get_gateway(gatewayIdentifier=gateway)
        require(g["status"] == "READY", g["status"])
        target = next(t for t in ctrl.list_gateway_targets(gatewayIdentifier=gateway)["items"]
                      if t["name"] == "review")
        t = ctrl.get_gateway_target(gatewayIdentifier=gateway, targetId=target["targetId"])
        require(t["status"] == "READY", t["status"])
        schema = t["targetConfiguration"]["mcp"]["lambda"]["toolSchema"]["inlinePayload"]
        names = sorted(i["name"] for i in schema)
        return require(names == sorted("get_pull_request post_pr_comment send_slack_message analyze_complexity generate_unit_test suggest_refactor create_jira_ticket".split()), names)

    def sync():
        jobs = session.client("bedrock-agent").list_ingestion_jobs(
            knowledgeBaseId=out["KnowledgeBaseId"], dataSourceId=out["DataSourceId"],
            sortBy={"attribute":"STARTED_AT","order":"DESCENDING"})["ingestionJobSummaries"]
        job = jobs[0]
        stats = job["statistics"]
        return require(job["status"] == "COMPLETE" and stats["numberOfDocumentsFailed"] == 0
                       and stats["numberOfDocumentsScanned"] == 2, (job["status"], stats))

    def search(query, filename, evidence):
        items = session.client("bedrock-agent-runtime").retrieve(
            knowledgeBaseId=out["KnowledgeBaseId"], retrievalQuery={"text":query},
            retrievalConfiguration={"vectorSearchConfiguration":{"numberOfResults":3}})["retrievalResults"]
        first = items[0]
        uri = first["location"]["s3Location"]["uri"]
        return require(uri.endswith("/"+filename) and evidence in first["content"]["text"],
                       (uri.split("/")[-1], round(first["score"],4), evidence))

    def webhook(signed):
        body = b"{}"
        headers = {"X-GitHub-Event":"ping","Content-Type":"application/json"}
        if signed:
            key = session.client("secretsmanager").get_secret_value(
                SecretId=params["WebhookSecretArn"])["SecretString"]
            headers["X-Hub-Signature-256"] = "sha256="+hmac.new(key.encode(),body,hashlib.sha256).hexdigest()
        r = requests.post(url, data=body, headers=headers, timeout=30, allow_redirects=False)
        expected = (200,"Ignored") if signed else (403,"Forbidden")
        return require((r.status_code,r.text.strip()) == expected, r.status_code)

    check("Harness", harness)
    check("Gateway tools", tools)
    check("Ingestion", sync)
    check("PEP8", lambda: search("Python 함수명 규칙","pep8.txt","snake_case"))
    check("OWASP", lambda: search("접근 권한 제어 실패","owasp-top10.txt","A01:2021"))
    check("Unsigned ping", lambda: webhook(False))
    check("Signed ping", lambda: webhook(True))
    if failures:
        raise SystemExit("Check: "+", ".join(failures))
    stamp.write_text(str(int(time.time()*1000)))
    print("Ready for GitHub PR")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--results", action="store_true")
    args = parser.parse_args()
    results() if args.results else run()
