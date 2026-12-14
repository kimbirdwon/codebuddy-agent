import json
import os
import re

import requests

from shared.app import secret


def issue_fields(summary, description, priority, number):
    if priority not in {"Low", "Medium", "High"} or not summary.strip() or not description.strip():
        raise ValueError("Invalid issue fields")
    url = f"https://github.com/{os.environ['REPOSITORY']}/pull/{int(number)}"
    return {
        "project": {"key": os.environ["JIRA_PROJECT"]},
        "issuetype": {"id": os.environ["JIRA_ISSUE_TYPE_ID"]},
        "summary": f"[PR #{number}] {summary.strip()[:180]}",
        "description": f"{url}\nCodeBuddy priority: {priority}\n\n{description.strip()[:1800]}",
    }


def create_jira_ticket(summary, description, number, priority="Medium"):
    fields = issue_fields(summary, description, priority, number)
    config = json.loads(secret("JIRA_SECRET"))
    host = config["site"]
    if not re.fullmatch(r"[a-zA-Z0-9-]+\.atlassian\.net", host):
        raise ValueError("Invalid Jira Cloud site")
    response = requests.post(
        f"https://{host}/rest/api/2/issue",
        auth=(config["email"], config["token"]),
        json={"fields": fields}, timeout=15, allow_redirects=False,
    )
    if response.status_code != 201:
        raise RuntimeError(f"Jira returned {response.status_code}")
    return {"key": response.json()["key"]}
