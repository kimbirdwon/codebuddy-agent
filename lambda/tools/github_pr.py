import os
import re
from typing import Dict

import requests

from shared.app import installation_token, secret
from shared.github_api import GitHubClient


def get_pull_request(owner: str, repo: str, pull_number: int, chunk: int = 0) -> Dict:
    github = GitHubClient(token=installation_token())
    return github.get_pull_request(owner, repo, pull_number, chunk)


def post_pr_comment(owner: str, repo: str, pull_number: int, body: str) -> Dict:
    github = GitHubClient(token=installation_token())
    return github.post_pull_request_comment(owner, repo, pull_number, body)


def review_notification(number: int, summary: str) -> str:
    # Drop the entire summary on common credential, code or link patterns.
    unsafe = re.search(
        r"(?i)https?://|www\.|[<>@]|~~~|\x60|gh[pousr]_|github_pat_|xox[baprs]-|"
        r"(?:AKIA|ASIA)[A-Z0-9]{16}|bearer\s|private key|password|secret|token|"
        r"api[_ -]?key|비밀번호|토큰|[A-Za-z0-9_+/=-]{32,}",
        summary,
    )
    excerpt = "자세한 내용은 PR에서 확인하세요." if unsafe else " ".join(summary.split())[:200]
    url = f"https://github.com/{os.environ['REPOSITORY']}/pull/{number}"
    return f"CodeBuddy 리뷰 완료\nPR: {url}\n상태: success\n요약: {excerpt}"


def send_slack_message(text: str) -> Dict:
    webhook = secret("SLACK_SECRET")
    if not webhook:
        raise ValueError("SLACK_WEBHOOK_URL is not configured")
    response = requests.post(webhook, json={"text": text, "mrkdwn": False, "unfurl_links": False, "unfurl_media": False}, timeout=15)
    response.raise_for_status()
    return {"ok": True, "status_code": response.status_code}
