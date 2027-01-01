"""Offline dispatch tests: no live credentials, provider code, or real media."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, Mock

from bot_connectors import dispatch_all as dispatcher
from bot_connectors.base_connector import BaseSocialMediaConnector
from core import config


class DispatchPreviewTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.inbox = self.root / "inbox"
        self.inbox.mkdir()
        self.media = self.inbox / "synthetic.jpg"
        self.media.write_bytes(b"synthetic placeholder, no actual photo")
        self.sidecar = self.media.with_suffix(".jpg.json")
        self.sidecar.write_text(json.dumps({"caption": "A standout feature",
                                          "tags": ["#Demo"], "review_status": "draft"}),
                                encoding="utf-8")
        self.paths = patch.multiple(config, PACKAGE_ROOT=self.root, ALL_BOTS_DIR=self.inbox)
        self.paths.start()
        self.addCleanup(self.paths.stop)

    def ledger(self, platform="twitter"):
        return self.root / f"dispatched_{platform}.json"

    def test_default_preview_repeats_without_writing_or_initializing_provider(self):
        with (patch.object(dispatcher, "live_connector", side_effect=AssertionError("network")),
              patch.object(config, "ensure_workspace", side_effect=AssertionError("directory mutation"))):
            # Both runs must still show the pending item.
            first = dispatcher.dispatch_all(platforms=["twitter"])
            second = dispatcher.dispatch_all(platforms=["twitter"])
        self.assertEqual(first, second)
        self.assertEqual(first["twitter"][0]["status"], "simulated")
        self.assertEqual(first["twitter"][0]["review_status"], "draft")
        self.assertFalse(self.ledger().exists())

    def test_existing_preview_marker_is_not_real_publication_and_not_rewritten(self):
        old = {"published": {
            self.media.name: {"external_id": "DRY_RUN_ID", "dry_run": True},
            "real.jpg": {"external_id": "remote", "dry_run": False},
        }}
        ledger = self.ledger()
        ledger.write_text(json.dumps(old), encoding="utf-8")
        before = ledger.read_bytes()
        (self.inbox / "real.jpg").write_bytes(b"another synthetic fixture")
        result = dispatcher.dispatch_all(platforms=["twitter"])
        self.assertEqual([entry["file"] for entry in result["twitter"]], [self.media.name])
        self.assertEqual(ledger.read_bytes(), before)

    def test_dry_mark_published_direct_call_no_state(self):
        connector = BaseSocialMediaConnector("twitter", dry_run=True)
        connector.mark_published(self.media, "DRY_RUN_ID")
        self.assertFalse(self.ledger().exists())
        self.assertEqual(connector.dispatched_ledger, {"published": {}})

    def test_malformed_ledger_blocks_preview_instead_of_treating_as_empty(self):
        ledger = self.ledger()
        ledger.write_text("broken json", encoding="utf-8")
        result = dispatcher.dispatch_all(platforms=["twitter"])
        self.assertEqual(result["twitter"][0]["status"], "blocked")
        self.assertEqual(ledger.read_text(encoding="utf-8"), "broken json")

    def test_live_requires_platform_and_never_calls_for_unreviewed_metadata(self):
        with self.assertRaises(ValueError):
            dispatcher.dispatch_all(dry_run=False)
        connector = BaseSocialMediaConnector("twitter", dry_run=False)
        connector.post_image = Mock(side_effect=AssertionError("should never call provider"))
        result = connector.publish_pending_queue()
        self.assertEqual(result[0]["status"], "review_required")
        connector.post_image.assert_not_called()
        self.assertFalse(self.ledger().exists())

    def test_vocabulary_guard_invoked_via_real_preview_entry(self):
        self.sidecar.write_text(json.dumps({"caption": "killer app", "tags": []}),
                                encoding="utf-8")
        result = dispatcher.dispatch_all(platforms=["bluesky"])
        self.assertIn("breakthrough app", result["bluesky"][0]["text"])

    def test_malformed_source_metadata_is_held(self):
        self.sidecar.write_text(json.dumps({"caption": {"bad": 1}, "tags": []}),
                                encoding="utf-8")
        self.assertEqual(dispatcher.dispatch_all(platforms=["twitter"])["twitter"][0]["status"],
                         "review_required")


    def approve_fixture(self):
        self.sidecar.write_text(json.dumps({"caption": "reviewed caption", "tags": [],
                                          "source_ref": "synthetic-asset",
                                          "review_status": "approved"}), encoding="utf-8")

    def test_uncertain_delivery_claim_blocks_automatic_retry(self):
        self.approve_fixture()
        connector = BaseSocialMediaConnector("twitter", dry_run=False)
        def fake_send(path, text):
            record = json.loads(self.ledger().read_text(encoding="utf-8"))["published"][path.name]
            self.assertEqual(record["status"], "sending")
            return None
        connector.post_image = Mock(side_effect=fake_send)
        first = connector.publish_pending_queue()
        self.assertEqual(first[0]["status"], "uncertain")
        record = json.loads(self.ledger().read_text(encoding="utf-8"))["published"][self.media.name]
        self.assertEqual(record["status"], "uncertain")
        retry = BaseSocialMediaConnector("twitter", dry_run=False)
        retry.post_image = Mock(side_effect=AssertionError("duplicate delivery"))
        self.assertEqual(retry.publish_pending_queue(), [])
        retry.post_image.assert_not_called()

    def test_lock_blocks_competing_dispatch_and_preserves_ledger(self):
        self.approve_fixture()
        lock = self.ledger().with_suffix(".lock")
        lock.write_text("another dispatch", encoding="utf-8")
        connector = BaseSocialMediaConnector("twitter", dry_run=False)
        connector.post_image = Mock(side_effect=AssertionError("duplicate delivery"))
        with self.assertRaisesRegex(ValueError, "dispatch lock"):
            connector.publish_pending_queue()
        connector.post_image.assert_not_called()
        self.assertTrue(lock.exists())
        self.assertFalse(self.ledger().exists())

    def test_failed_claim_stops_before_provider(self):
        self.approve_fixture()
        connector = BaseSocialMediaConnector("twitter", dry_run=False)
        connector.post_image = Mock(side_effect=AssertionError("network"))
        with patch.object(connector, "_save_ledger", side_effect=OSError("synthetic disk error")):
            with self.assertRaises(OSError):
                connector.publish_pending_queue()
        connector.post_image.assert_not_called()

    def test_confirmed_delivery_persists_and_skips_rerun(self):
        self.approve_fixture()
        connector = BaseSocialMediaConnector("twitter", dry_run=False)
        connector.post_image = Mock(return_value="synthetic-remote-id")
        self.assertEqual(connector.publish_pending_queue()[0]["status"], "success")
        self.assertEqual(connector.publish_pending_queue(), [])
        connector.post_image.assert_called_once()
        self.assertFalse(self.ledger().with_suffix(".lock").exists())

    def test_cli_guard(self):
        with self.assertRaises(SystemExit) as error:
            dispatcher.main(["--live"])
        self.assertEqual(error.exception.code, 2)
        self.assertEqual(dispatcher.main(["--dry-run", "--platform", "twitter"]), 0)


if __name__ == "__main__":
    unittest.main()
