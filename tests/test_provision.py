import unittest
from unittest.mock import Mock, patch
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lambda"))
import provision
from shared import scope


class Deployment(unittest.TestCase):
    @patch("provision.requests.put")
    @patch("provision.ingest")
    def test_delete_does_not_ingest_or_remove_documents(self, ingest, send):
        provision.handler(dict(StackId="stack", RequestId="request", LogicalResourceId="sync",
                               RequestType="Delete", ResponseURL="https://example.invalid"), Mock())
        ingest.assert_not_called()
        send.assert_called_once()

    @patch("provision.time.sleep")
    @patch("provision.index_request")
    def test_index_readiness(self, request, sleep):
        ready = Mock(ok=True)
        ready.json.return_value = {"idx": provision.MAPPING}
        request.side_effect = [Mock(ok=False, status_code=403), Mock(ok=False, status_code=404),
                               Mock(ok=True), ready]
        provision.ensure_index({"Endpoint": "https://example.invalid", "IndexName": "idx"}, float("inf"))
        self.assertEqual([call.args[0] for call in request.call_args_list], ["GET", "GET", "PUT", "GET"])

    @patch("provision.boto3.client")
    def test_sync_requires_two_files(self, client):
        service = client.return_value
        service.get_ingestion_job.return_value = {"ingestionJob": {"status": "COMPLETE", "statistics": {
            "numberOfDocumentsScanned": 1, "numberOfDocumentsFailed": 0}}}
        with self.assertRaises(RuntimeError):
            provision.ingest({"KnowledgeBaseId": "kb", "DataSourceId": "ds"}, float("inf"), "request")

    @patch.dict("os.environ", REPOSITORY="demo/app")
    @patch("shared.app.secret", return_value="fixture")
    def test_scope_expiry_and_tampering(self, secret):
        token = scope.review_scope(7)
        with self.assertRaises(PermissionError):
            scope.verify_scope("8" + token[1:])
        with patch("shared.scope.time.time", return_value=1e12), self.assertRaises(PermissionError):
            scope.verify_scope(token)
