"""Turn and provider-request snapshots (see harness.py). RPLAB_UPDATE_SNAPSHOTS=1 rewrites them."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

from tests.golden import harness
from tests.golden.scenes import PROVIDER_SCENES, SCENES

UPDATE = os.environ.get("RPLAB_UPDATE_SNAPSHOTS") == "1"


def provider_view(record: dict) -> dict:
    """Requests only, without the prompt text: what goes over the wire for each provider setup."""
    out = []
    for call in record["requests"]:
        body = call.get("body")
        if isinstance(body, dict):
            body = {k: (f"<{len(v)} items>" if k in ("messages", "contents", "input") and isinstance(v, list) else v)
                    for k, v in body.items() if k not in ("state", "questions", "systemInstruction")}
        out.append({**call, "body": body})
    return {"scene": record["scene"], "title": record["title"], "requests": out}


class SnapshotTests(unittest.TestCase):
    def check(self, scene, view=lambda r: r):
        with tempfile.TemporaryDirectory() as tmp:
            record = view(harness.play(scene, Path(tmp)))
        path = harness.snapshot_path(scene.id)
        text = harness.dump(record)
        if UPDATE or not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
            if not UPDATE:
                self.fail(f"Snapshot mới được tạo: {path.name}. Chạy lại để so.")
            return
        expected = json.loads(path.read_text(encoding="utf-8"))
        actual = json.loads(text)
        if expected != actual:
            path.with_suffix(".actual.json").write_text(text, encoding="utf-8")
            self.fail(f"{scene.id} đổi so với snapshot: {harness.first_difference(expected, actual)}\n"
                      f"Bản mới: {path.with_suffix('.actual.json').name}")

    def test_turn_scenes(self):
        for scene in SCENES:
            with self.subTest(scene=scene.id):
                self.check(scene)

    def test_provider_requests(self):
        for scene in PROVIDER_SCENES:
            with self.subTest(scene=scene.id):
                self.check(scene, provider_view)


if __name__ == "__main__":
    unittest.main()
