"""Private Windows test build, with synthetic model storage and no live service."""
import hashlib
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from temp_fixtures import TemporaryDirectory
from file_assistant.ui import Services
from tools.full_app import server_environment
from tools.build_portable import model_files, MODEL_MANIFEST


class BundleInputTests(unittest.TestCase):
    def test_only_the_selected_model_and_referenced_blobs_are_packaged(self):
        # A local Ollama profile can contain keys, logs and unrelated models.
        with TemporaryDirectory() as temp:
            root = Path(temp)
            manifest = root / MODEL_MANIFEST
            manifest.parent.mkdir(parents=True)
            blob = root / "blobs" / ("sha256-" + hashlib.sha256(b"model").hexdigest())
            blob.parent.mkdir()
            blob.write_bytes(b"model")
            (root / "id_ed25519").touch()
            (blob.parent / "other-model").touch()
            metadata = {"digest": blob.name.replace("-", ":"), "size": 5}
            manifest.write_text(json.dumps({"config": metadata, "layers": []}))
            self.assertEqual(set(model_files(root)), {manifest, blob})
            metadata["digest"] = "../id_ed25519"
            manifest.write_text(json.dumps({"config": metadata, "layers": []}))
            with self.assertRaises(ValueError):
                list(model_files(root))

    def test_both_local_options_share_only_verified_blobs(self):
        # The private build must include both tags once and skip unrelated profiles.
        from tools.build_portable import bundled_files
        with TemporaryDirectory() as temp:
            root = Path(temp)
            manifest = root / MODEL_MANIFEST
            manifest.parent.mkdir(parents=True)
            blob = root / "blobs" / ("sha256-" + hashlib.sha256(b"shared").hexdigest())
            blob.parent.mkdir()
            blob.write_bytes(b"shared")
            metadata = {"digest": blob.name.replace("-", ":"), "size": 6}
            for tag in ("4b", "9b", "other"):
                manifest.with_name(tag).write_text(json.dumps({"config": metadata, "layers": []}))
            self.assertCountEqual(bundled_files(root), [manifest, manifest.with_name("4b"), blob])

    def test_local_server_uses_private_settings(self):
        # Host configuration cannot select cloud operation or another model store.
        with patch.dict("os.environ", OLLAMA_HOST="0.0.0.0", OLLAMA_ORIGINS="*", OLLAMA_MODELS="other"):
            env = server_environment(Path("runtime"), Path("state"), 55123)
        self.assertEqual(env["OLLAMA_HOST"], "127.0.0.1:55123")
        self.assertEqual(env["OLLAMA_MODELS"], str(Path("runtime/models")))
        self.assertEqual(env["OLLAMA_NO_CLOUD"], "1")
        self.assertNotIn("OLLAMA_ORIGINS", env)
        self.assertEqual(env["OLLAMA_MAX_LOADED_MODELS"], "1")
        self.assertEqual(env["OLLAMA_NUM_PARALLEL"], "1")
        self.assertEqual(env["OLLAMA_CONTEXT_LENGTH"], "4096")

    def test_conversation_uses_the_bundled_endpoint(self):
        # Preserve the normal request validation and review path on the private port.
        with patch("file_assistant.ollama_client.request_conversation") as client:
            Services(Path("state"), endpoint="http://127.0.0.1:55123").converse(
                {}, "Group files", model="qwen3.5:9b", history=())
        self.assertEqual(client.call_args.kwargs["endpoint"], "http://127.0.0.1:55123")
        self.assertTrue(client.call_args.kwargs["candidate_review"])
