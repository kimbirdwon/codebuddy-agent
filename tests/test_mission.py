import json
import os
import sys
import unittest
from threading import Barrier
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lambda"))
from shared.github_api import GitHubClient
from tools import jira
import tools_executor
from test_v2 import orchestrator, delivery, gateway, answer, scope


@patch.dict(os.environ, REPOSITORY="demo/app", INSTALLATION_ID="42", HARNESS_ARN="demo",
            KB_ID="test", JIRA_PROJECT="LAB", JIRA_ISSUE_TYPE_ID="12345")
class Mission(unittest.TestCase):
    def test_chunks(self):
        client = GitHubClient()
        data = "x = 1\n" * 5000
        files = [{"filename": "app.py", "patch": data}, {"filename": "photo.png"}]
        with patch.object(client, "_request", side_effect=[{}, files] * 3):
            pages = [client.get_pull_request("demo", "app", 7, n) for n in range(3)]
        self.assertEqual("".join(page["files"][0]["patch"] for page in pages), data)
        self.assertEqual([page["next_chunk"] for page in pages], [1, 2, None])
        self.assertEqual(pages[0]["skipped"], 1)

    def test_empty(self):
        client = GitHubClient()
        with patch.object(client, "_request", side_effect=[{}, []]):
            page = client.get_pull_request("demo", "app", 7)
        self.assertEqual(page["files"], [])
        self.assertFalse(page["incomplete"])

    @patch("shared.app.secret", return_value="fixture")
    def test_invalid_url(self, secret):
        event = delivery()
        with patch("shared.app.json.loads", return_value={
            "installation": {"id": 42}, "repository": {"full_name": "demo/app"},
            "action": "opened", "pull_request": {"number": 7, "html_url": "invalid"}
        }):
            self.assertEqual(orchestrator.handler(event, None)["statusCode"], 400)

    @patch("shared.app.secret", return_value="fixture")
    def test_slack_before_comment(self, secret):
        with patch.object(tools_executor, "send_slack_message") as send:
            with self.assertRaises(PermissionError):
                gateway("send_slack_message", review_scope=scope.review_scope(7), text="hi")
            send.assert_not_called()

    def test_metrics_decode_stream(self):
        stats = {"ToolCalls": 0}
        events = [{"contentBlockStart": {"start": {"toolUse": {}}}}] + answer("리뷰")
        self.assertEqual(orchestrator.extract_completion_text(events, stats), "리뷰")
        self.assertEqual(stats["ToolCalls"], 1)
        for event in [{"runtimeClientError": {}}, {"messageStop": {"stopReason": "timeout_exceeded"}}]:
            with self.assertRaises(RuntimeError):
                orchestrator.extract_completion_text([event], stats)

    def test_jira_fields(self):
        fields = jira.issue_fields("Title", "Body", "High", 7)
        self.assertEqual(fields["issuetype"], {"id": "12345"})
        self.assertNotIn("priority", fields)
        self.assertEqual(fields["description"], "https://github.com/demo/app/pull/7\nCodeBuddy priority: High\n\nBody")

    def test_invalid_priority(self):
        with self.assertRaises(ValueError):
            jira.issue_fields("Title", "Body", "Unknown", 7)

    def test_parallel_retrieval_preserves_order(self):
        gate = Barrier(2, timeout=3)
        def fetch(**kwargs):
            gate.wait()
            name = kwargs["retrievalQuery"]["text"].split()[0]
            return {"retrievalResults": [{"content": {"text": name}}] * 2}
        stats = {"KBLookups": 0}
        with patch.object(orchestrator.knowledge, "retrieve", side_effect=fetch):
            rows = orchestrator.retrieve_references(stats)
        self.assertEqual([r["text"] for r in rows], ["PEP", "OWASP"])
        self.assertEqual(stats["KBLookups"], 2)

    def test_combined_analysis_is_optional_and_parallel(self):
        gate = Barrier(2, timeout=3)
        def generate(key):
            def task(code):
                gate.wait()
                return {key: code}
            return task
        code = "def price(): return 1"
        with patch.object(tools_executor, "generate_unit_test", side_effect=generate("test_code")) as test, \
             patch.object(tools_executor, "suggest_refactor", side_effect=generate("suggestion")) as fix:
            basic = gateway("analyze_complexity", code=code)
            combined = gateway("analyze_complexity", code=code, include_suggestions=True)
        test.assert_called_once_with(code)
        fix.assert_called_once_with(code)
        self.assertEqual(combined, dict(basic, test_code=code, suggestion=code))

    def test_partial_generation_keeps_successful_output(self):
        with patch.object(tools_executor, "generate_unit_test", side_effect=TimeoutError("private")), \
             patch.object(tools_executor, "suggest_refactor", return_value={"suggestion":"fix"}):
            result = gateway("analyze_complexity", code="def f(): pass", include_suggestions=True)
        self.assertEqual(result["analysis_errors"], {"generate_unit_test": "TimeoutError"})
        self.assertEqual(result["suggestion"], "fix")

    def test_count_repeated_requests_without_logging_arguments(self):
        stats, counts = {"ToolCalls": 0}, {}
        event = {"contentBlockStart": {"start": {"toolUse": {"name": "review___get_pull_request"}}}}
        orchestrator.extract_completion_text([event, event] + answer("ok"), stats, counts)
        self.assertEqual(counts, {"review___get_pull_request": 2})
        self.assertEqual(stats["ToolCalls"], sum(counts.values()))

    @patch("builtins.print")
    def test_tool_error_log_redacts_input(self, log):
        with patch.object(tools_executor, "analyze_complexity", side_effect=ValueError("private")):
            with self.assertRaises(ValueError):
                gateway("analyze_complexity", code="private")
        line = log.call_args.args[0]
        self.assertNotIn("private", line)
        self.assertEqual(json.loads(line)["error"], "ValueError")

    @patch("shared.app.secret", return_value="fixture")
    @patch("tools.jira.secret", return_value='{"site":"demo.atlassian.net","email":"demo","token":"fixture"}')
    @patch("tools.jira.requests.post")
    @patch("tools_executor.post_pr_comment", return_value={"id": 13})
    @patch("tools_executor.send_slack_message", return_value={"ok": True})
    def test_simulated_review(self, slack, comment, post, credentials, webhook):
        post.return_value.status_code = 201
        post.return_value.json.return_value = {"key": "LAB-1"}

        def simulate(**kwargs):
            token = kwargs["messages"][0]["content"][0]["text"].splitlines()[0].split("=")[1]
            issue = gateway("create_jira_ticket", review_scope=token, summary="Empty input",
                            description="Division by zero")
            result = gateway("post_pr_comment", review_scope=token, owner="demo", repo="app",
                             pull_number=7, body="PEP 8 · " + issue["key"])
            gateway("send_slack_message", review_scope=token, text="완료", receipt=result["receipt"])
            return {"stream": answer("ok")}

        with patch.object(orchestrator, "lambda_client") as queue, patch.object(
            orchestrator, "runtime"
        ) as runtime:
            orchestrator.knowledge.retrieve.return_value = {"retrievalResults": []}
            runtime.invoke_harness.side_effect = simulate
            orchestrator.handler(delivery(), Mock(invoked_function_arn="local"))
            job = json.loads(queue.invoke.call_args.kwargs["Payload"])
            self.assertEqual(orchestrator.handler(job, None)["statusCode"], 200)
        self.assertEqual(post.call_args.kwargs["json"]["fields"]["project"]["key"], "LAB")
        comment.assert_called_once()
        slack.assert_called_once()
