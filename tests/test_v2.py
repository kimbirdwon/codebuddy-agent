import base64
import hashlib
import hmac
import json
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lambda"))
from shared import app, scope
from shared.github_api import GitHubClient
import tools_executor

with patch("boto3.client"):
    import orchestrator


def gateway(name, **args):
    context = Mock()
    context.client_context.custom = {"bedrockAgentCoreToolName": "review___" + name}
    return tools_executor.handler(args, context)


def answer(text):
    return [{"contentBlockDelta": {"delta": {"text": text}}},
            {"messageStop": {"stopReason": "end_turn"}}]


def delivery(action="opened"):
    body = json.dumps({"installation": {"id": 42}, "repository": {"full_name": "demo/app"},
                       "action": action, "pull_request": {"number": 7, "title": "Review", "head": {"sha": "abc"},
                       "html_url": "https://github.com/demo/app/pull/7"},
                       "_async_review": True})
    signature = hmac.new(b"fixture", body.encode(), hashlib.sha256).hexdigest()
    return {"httpMethod": "POST", "body": body,
            "headers": {"X-GitHub-Event": "pull_request", "X-Hub-Signature-256": "sha256=" + signature}}


@patch.dict(os.environ, REPOSITORY="demo/app", INSTALLATION_ID="42", APP_ID="19",
            HARNESS_ARN="agent", KB_ID="kb")
class ReviewDemo(unittest.TestCase):
    @patch("shared.app.secret", return_value="fixture")
    def test_signed_webhook_to_agent(self, secret):
        with patch.object(orchestrator, "lambda_client") as queue, patch.object(
            orchestrator, "runtime"
        ) as runtime:
            response = orchestrator.handler(delivery(), Mock(invoked_function_arn="local"))
            self.assertEqual(response["statusCode"], 202)
            job = json.loads(queue.invoke.call_args.kwargs["Payload"])
            orchestrator.knowledge.retrieve.return_value = {"retrievalResults": [
                {"content": {"text": "snake_case"}, "location": {"s3Location": {"uri": "s3://demo/pep8.txt"}}}
            ]}
            runtime.invoke_harness.return_value = {"stream": answer("ok")}
            result = orchestrator.handler(job, None)
            call = runtime.invoke_harness.call_args.kwargs
            prompt = call["messages"][0]["content"][0]["text"]
            self.assertIn("demo/app", prompt)
            self.assertIn("pep8.txt", prompt)
            self.assertIn("review_scope=7.", prompt)
            self.assertEqual(call["runtimeSessionId"], job["session_id"])
            self.assertEqual(json.loads(result["body"])["agent_response"], "ok")

    @patch("shared.app.secret", return_value="fixture")
    def test_modified_body_denied_and_closed_ignored(self, secret):
        event = delivery()
        event["body"] += " "
        self.assertEqual(orchestrator.handler(event, None)["statusCode"], 403)
        self.assertEqual(orchestrator.handler(delivery("closed"), None)["statusCode"], 200)

    def test_app_token(self):
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                serialization.NoEncryption())
        with patch.object(app, "secret", return_value=pem.decode()), patch.object(app.requests, "post") as post:
            post.return_value.json.return_value = {"token": "temporary"}
            self.assertEqual(app.installation_token(), "temporary")
            args = post.call_args.kwargs
            self.assertEqual(args["json"], {"repositories": ["app"]})
            token = args["headers"]["Authorization"].split()[1]
            data, signature = token.rsplit(".", 1)
            key.public_key().verify(base64.urlsafe_b64decode(signature + "=="), data.encode(),
                                    padding.PKCS1v15(), hashes.SHA256())

    @patch("shared.app.secret", return_value="fixture")
    def test_other_pr_denied(self, secret):
        with patch.object(tools_executor, "post_pr_comment") as post:
            with self.assertRaises(PermissionError):
                gateway("post_pr_comment", owner="demo", repo="app", pull_number=8,
                        body="test", review_scope=scope.review_scope(7))
            post.assert_not_called()

    @patch("shared.app.secret", return_value="fixture")
    def test_slack_summary(self, secret):
        token = scope.review_scope(7)
        def notify(text):
            return gateway("send_slack_message", review_scope=token,
                           receipt=scope.signature("posted", token), text=text)

        with patch.object(tools_executor, "send_slack_message", return_value={}) as send:
            notify("경계값 확인 " * 60)
            message = send.call_args.args[0]
            self.assertIn("https://github.com/demo/app/pull/7", message)
            self.assertIn("상태: success", message)
            self.assertEqual(len(message.split("요약: ")[1]), 200)
            for unsafe in ["password=example", "<!channel>", "https://example.org", "ghp_example"]:
                notify(unsafe)
                self.assertNotIn(unsafe, send.call_args.args[0])
                self.assertIn("PR에서 확인", send.call_args.args[0])

    @patch("boto3.session.Session.client")
    def test_bedrock_tool_contracts(self, client):
        converse = client.return_value.converse
        converse.return_value = {"output": {"message": {"content": [{"text": "answer"}]}}}
        for path, key, temp, limit, cues in [
            ("/unit-test/generate", "test_code", 0.2, 2000, ["pytest", "경계값", "예외 상황"]),
            ("/refactor/suggest", "suggestion", 0.3, 3000, ["maintainability", "문제점 분석", "변경 이유"]),
        ]:
            result = tools_executor.dispatch_operation(path, {"code": "def f(): pass"})
            self.assertEqual(result, {key: "answer"})
            call = converse.call_args.kwargs
            self.assertEqual(call["inferenceConfig"], {"temperature": temp, "maxTokens": limit})
            for cue in cues:
                self.assertIn(cue, call["messages"][0]["content"][0]["text"])

    def test_pr_statistics_and_patch(self):
        pr = {"title": "Test", "user": {"login": "alice"}, "additions": 5, "deletions": 2,
              "changed_files": 1, "diff_url": "demo.diff"}
        client = GitHubClient()
        with patch.object(client, "_request", side_effect=[pr, [{"filename": "a.py", "patch": "+abc"}]]):
            result = client.get_pull_request("demo", "app", 7)
        self.assertEqual(result["author"], "alice")
        self.assertEqual(result["files"][0]["patch"], "+abc")
        for key in ("title", "additions", "deletions", "changed_files", "diff_url"):
            self.assertEqual(result[key], pr[key])

    def test_partial_diff(self):
        client = GitHubClient()
        with patch.object(client, "_request", side_effect=[{"changed_files": 2}, [{"filename": "x.py"}]]):
            self.assertTrue(client.get_pull_request("demo", "app", 7)["incomplete"])

    def test_schema_matches_deployment(self):
        root = Path(__file__).resolve().parents[1]
        template = (root / "cloudformation/template.yaml").read_text("utf8")
        from workshop.gateway_schema import definitions, render
        self.assertEqual(len(list(definitions())), 7)
        self.assertIn(render(), template)
        self.assertNotIn("AWS::Bedrock::Agent", template)
        self.assertIn("AWS::BedrockAgentCore::Harness", template)

    def test_harness_limits_tool_selection_to_review_target(self):
        template = (Path(__file__).resolve().parents[1] / "cloudformation/template.yaml").read_text("utf8")
        harness = template.split("\n  Harness:\n", 1)[1].split("\n  Review:", 1)[0]
        self.assertIn("AllowedTools: ['@*/review___*']", harness)
        self.assertIn("Name: review", template.split("\n  ReviewTarget:", 1)[1].split("\n  HarnessRole:", 1)[0])

    def test_review_harness_permissions(self):
        template = (Path(__file__).resolve().parents[1] / "cloudformation/template.yaml").read_text("utf8")
        review = template.split("\n  Review:\n", 1)[1].split("\n      Events:", 1)[0]
        self.assertRegex(review, r"Action: \[bedrock-agentcore:InvokeHarness, bedrock-agentcore:InvokeAgentRuntime\]\s+Resource: !GetAtt Harness\.Arn\s")
