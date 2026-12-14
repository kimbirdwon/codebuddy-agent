import os
from typing import Any, Dict, Optional

import requests


class GitHubClient:
    def __init__(self, token: Optional[str] = None, base_url: Optional[str] = None) -> None:
        self.base_url = (base_url or os.getenv("GITHUB_API_URL", "https://api.github.com")).rstrip("/")
        self.session = requests.Session()
        self.session.headers.update(
            {
                "Accept": "application/vnd.github+json",
                "User-Agent": "codebuddy-agent",
            }
        )
        if token:
            self.session.headers["Authorization"] = f"Bearer {token}"

    def _request(self, method: str, path: str, **kwargs: Any) -> Dict[str, Any]:
        response = self.session.request(method, f"{self.base_url}{path}", timeout=30, **kwargs)
        response.raise_for_status()
        if response.content:
            return response.json()
        return {}

    def get_pull_request(self, owner, repo, pull_number, chunk=0):
        path = f"/repos/{owner}/{repo}/pulls/{pull_number}"
        pr = self._request("GET", path)
        files = self._request("GET", path + "/files?per_page=100")
        pages = [[]]
        remaining = 10000
        omitted = pr.get("changed_files", len(files)) > len(files)
        skipped = 0
        for item in files:
            patch = item.get("patch")
            if not patch:
                skipped += 1
                continue
            while patch:
                if not remaining or len(pages[-1]) >= 20:
                    pages.append([])
                    remaining = 10000
                part, patch = patch[:remaining], patch[remaining:]
                remaining -= len(part)
                pages[-1].append({"filename": item["filename"], "patch": part})
        if not 0 <= chunk < len(pages):
            raise ValueError("Invalid chunk")
        more = chunk + 1 < len(pages)
        return {
            "number": pull_number,
            "title": pr.get("title"),
            "body": pr.get("body") or "",
            "state": pr.get("state"),
            "author": (pr.get("user") or {}).get("login"),
            "created_at": pr.get("created_at"),
            "updated_at": pr.get("updated_at"),
            "changed_files": pr.get("changed_files", len(files)),
            "additions": pr.get("additions"),
            "deletions": pr.get("deletions"),
            "diff_url": pr.get("diff_url"),
            "files": pages[chunk],
            "skipped": skipped,
            "next_chunk": chunk + 1 if more else None,
            "incomplete": more or omitted or bool(skipped),
        }

    def post_pull_request_comment(self, owner: str, repo: str, pull_number: int, body: str) -> Dict[str, Any]:
        comment = self._request(
            "POST",
            f"/repos/{owner}/{repo}/issues/{pull_number}/comments",
            json={"body": body},
        )
        return {
            "id": comment["id"],
            "html_url": comment["html_url"],
            "created_at": comment["created_at"],
        }
