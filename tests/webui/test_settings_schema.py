"""Every option the engine reads is in the settings schema, and none of them is an API key."""

from __future__ import annotations

import re
import unittest
from pathlib import Path

from rplab.storage import settings

ROOT = Path(__file__).resolve().parents[2]
# ``o.get("name")`` and its spellings for the turn options across the engine and the server.
OPTION_READ = re.compile(
    r'\b(?:o|opts|options|opt|req_opts|fb_opts|call_opts|base_cmd_opts)\.get\(\s*"([a-z_0-9]+)"'
)


def option_reads() -> dict[str, set[str]]:
    found: dict[str, set[str]] = {}
    for folder in ("rplab", "web"):
        for path in (ROOT / folder).rglob("*.py"):
            for m in OPTION_READ.finditer(path.read_text(encoding="utf-8")):
                found.setdefault(m.group(1), set()).add(str(path.relative_to(ROOT)))
    return found


class SettingsSchemaTests(unittest.TestCase):
    def test_every_option_read_is_a_known_setting(self):
        unknown = {k: sorted(v) for k, v in option_reads().items() if k not in settings.KNOWN}
        self.assertEqual(unknown, {}, "add the option to rplab/storage/settings.py KNOWN, or stop reading it")

    def test_no_api_key_is_read_from_the_options(self):
        self.assertFalse(set(option_reads()) & set(settings.SECRETS))
        self.assertFalse(settings.KNOWN & set(settings.SECRETS))

    def test_a_saved_row_keeps_only_known_options(self):
        from rplab.storage import db
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "s.db")
            db.init_db(path)
            db.save_settings("group", {"model": "m", "extract_api_key": "k", "gate": True}, db_path=path)
            self.assertEqual(db.get_settings("group", db_path=path), {"model": "m", "settings_version": 1})
            self.assertEqual(db.get_settings("other", db_path=path), {})


if __name__ == "__main__":
    unittest.main()
