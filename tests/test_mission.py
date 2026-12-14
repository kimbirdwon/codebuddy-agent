import json
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from botocore.exceptions import ClientError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lambda"))
from shared.github_api import GitHubClient
from shared.delivery import once
from tools import jira
import tools_executor
from test_v2 import orchestrator, delivery


@patch.dict(os.environ, REPOSITORY="demo/app", INSTALLATION_ID="42", AGENT_ID="demo",
            AGENT_ALIAS_ID="test", DELIVERY_TABLE="demo", JIRA_PROJECT="LAB")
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

    @patch("shared.delivery.delivered", return_value=False)
    def test_slack_before_comment(self, delivered):
        send = Mock()
        with self.assertRaises(ValueError):
            once({"pr": 7, "sha": "abc"}, "slack", send)
        send.assert_not_called()

    def test_metrics_decode_split_utf8(self):
        stats = {"KBLookups": 0, "ToolCalls": 0}
        data = "리뷰".encode()
        events = [{"chunk": {"bytes": data[:1]}}, {"chunk": {"bytes": data[1:]}}]
        self.assertEqual(orchestrator.extract_completion_text(events, stats), "리뷰")

    def test_invalid_priority(self):
        with self.assertRaises(ValueError):
            jira.issue_fields("Title", "Body", "Unknown", 7)

    @patch("shared.delivery.boto3.resource")
    def test_duplicate_and_distinct_pr(self, resource):
        table = resource.return_value.Table.return_value
        table.put_item.side_effect = [None, ClientError(
            {"Error": {"Code": "ConditionalCheckFailedException"}}, "PutItem"), None]
        table.get_item.return_value = {"Item": {"receipt": json.dumps({"key": "LAB-1"})}}
        send = Mock(return_value={"key": "LAB-1"})
        for pr in [7, 7, 8]:
            once({"pr": pr, "sha": "abc"}, "jira", send)
        self.assertEqual(send.call_count, 2)
        self.assertNotEqual(table.put_item.call_args_list[0], table.put_item.call_args_list[-1])

    @patch("shared.app.secret", return_value="fixture")
    @patch("tools.jira.secret", return_value='{"site":"demo.atlassian.net","email":"demo","token":"fixture"}')
    @patch("tools.jira.requests.post")
    @patch("tools_executor.post_pr_comment", return_value={"id": 13})
    @patch("tools_executor.send_slack_message", return_value={"ok": True})
    @patch("shared.delivery.boto3.resource")
    def test_simulated_review(self, resource, slack, comment, post, credentials, webhook):
        table = resource.return_value.Table.return_value
        state = {}
        def update(Key, ExpressionAttributeValues, **kwargs):
            state[Key["id"]] = {"receipt": ExpressionAttributeValues[":r"]}
        table.update_item.side_effect = update
        table.get_item.side_effect = lambda Key, **kw: {"Item": state.get(Key["id"], {})}
        post.return_value.status_code = 201
        post.return_value.json.return_value = {"key": "LAB-1"}

        def simulate(**kwargs):
            attrs = kwargs["sessionState"]["sessionAttributes"]
            trace = [{"knowledgeBaseLookupInput": {}}]
            for path, body in [
                ("/jira/ticket", {"summary": "Empty input", "description": "Division by zero"}),
                ("/pull-request/comment", {"owner": "demo", "repo": "app", "pull_number": 7,
                                           "body": "SEC-01 · LAB-1"}),
                ("/slack/message", {"text": "ignored"}),
            ]:
                event = {"sessionAttributes": attrs, "apiPath": path, "body": body}
                self.assertEqual(tools_executor.handler(event, None)["response"]["httpStatusCode"], 200)
                trace.append({"actionGroupInvocationInput": {}})
            events = [{"trace": {"trace": {"orchestrationTrace": {"invocationInput": item}}}} for item in trace]
            return {"completion": events + [{"chunk": {"bytes": b"ok"}}]}

        with patch.object(orchestrator, "lambda_client") as queue, patch.object(
            orchestrator, "bedrock_agent_runtime"
        ) as runtime:
            runtime.invoke_agent.side_effect = simulate
            orchestrator.handler(delivery(), Mock(invoked_function_arn="local"))
            job = json.loads(queue.invoke.call_args.kwargs["Payload"])
            self.assertEqual(orchestrator.handler(job, None)["statusCode"], 200)
        self.assertEqual(post.call_args.kwargs["json"]["fields"]["project"]["key"], "LAB")
        comment.assert_called_once()
        slack.assert_called_once()
        self.assertEqual(list(state), ["7:abc:jira", "7:abc:comment", "7:abc:slack"])
