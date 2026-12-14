import hashlib
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from modules.conversion import (
    _merge_reconversion_archive,
    _write_archive_payloads_atomic,
)


class ReconvertArchiveTests(unittest.TestCase):
    def test_reconversion_replaces_only_xml_and_preserves_binary_and_editor_data(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            generated = root / "generated"
            (generated / "components").mkdir(parents=True)
            (generated / "vehicle.xml").write_bytes(
                b"<root><engines><Engine_A>shared</Engine_A></engines></root>"
            )
            (generated / "list.xml").write_bytes(b"<root><A01_Test><name>new</name></A01_Test></root>")
            (generated / "components" / "engines.xml").write_bytes(
                b"<root><shared><Engine_A><power>300</power></Engine_A></shared></root>"
            )
            (generated / "text" / "lc_messages").mkdir(parents=True)
            (generated / "text" / "lc_messages" / "A01_Test.xml").write_bytes(b"<ignored />")

            model_payload = b"existing-model-binary-payload"
            texture_payload = b"existing-texture-binary-payload"
            mo_payload = b"existing-mo-binary-payload"
            editor_payload = b'{"edited":true}'
            unrelated_xml = b"<keep-me />"
            old_manifest = {
                "metadata": {"nation": "ussr"},
                "custom_key": "preserve",
                "files": {},
            }
            existing = {
                "vehicle.xml": b"<root><engines><Old>shared</Old></engines></root>",
                "list.xml": b"<root><old /></root>",
                "components/engines.xml": b"<root><shared><Old><power>1</power></Old></shared></root>",
                "model/normal/hull.model": model_payload,
                "model/textures/hull.dds": texture_payload,
                "text.mo": mo_payload,
                "editor.json": editor_payload,
                "unrelated.xml": unrelated_xml,
                "sha.json": json.dumps(old_manifest).encode("utf-8"),
            }

            updated, changed_xml_count = _merge_reconversion_archive(
                existing,
                generated,
                {"sha256": "new-digest", "metadata": {"nation": "ussr"}},
            )

            self.assertEqual(changed_xml_count, 3)
            self.assertEqual(updated["vehicle.xml"], (generated / "vehicle.xml").read_bytes())
            self.assertEqual(updated["list.xml"], (generated / "list.xml").read_bytes())
            self.assertEqual(
                updated["components/engines.xml"],
                (generated / "components" / "engines.xml").read_bytes(),
            )
            self.assertEqual(updated["model/normal/hull.model"], model_payload)
            self.assertEqual(updated["model/textures/hull.dds"], texture_payload)
            self.assertEqual(updated["text.mo"], mo_payload)
            self.assertEqual(updated["editor.json"], editor_payload)
            self.assertEqual(updated["unrelated.xml"], unrelated_xml)

            manifest = json.loads(updated["sha.json"].decode("utf-8"))
            self.assertEqual(manifest["custom_key"], "preserve")
            self.assertEqual(manifest["sha256"], "new-digest")
            self.assertEqual(
                manifest["files"]["model/normal/hull.model"],
                hashlib.sha256(model_payload).hexdigest(),
            )

            archive_path = root / "existing.zip"
            _write_archive_payloads_atomic(archive_path, updated)
            with zipfile.ZipFile(archive_path, "r") as archive:
                self.assertEqual(archive.read("model/normal/hull.model"), model_payload)
                self.assertEqual(archive.read("editor.json"), editor_payload)


if __name__ == "__main__":
    unittest.main()
