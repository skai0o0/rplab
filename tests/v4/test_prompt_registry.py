"""The prompt registry is the one place prompts live, and the Studio cannot break what the engine parses."""
import json
import pathlib
import re
import tempfile
import unittest
from unittest.mock import patch

from rplab.domains import relocate
from rplab.epistemic import atoms, scenes
from rplab.pipeline import npc_adapt, offscreen, prompt_catalog, stage1_logic
from rplab.storage import prompts

ROOT = pathlib.Path(__file__).resolve().parents[2]
_REF = re.compile(r"prompts\.(?:get_text|render|compose|get_item)\(\s*[\"']([a-z_0-9.]+)[\"']")


def _code():
    return "\n".join(p.read_text(encoding="utf-8") for d in ("rplab", "web") for p in (ROOT / d).rglob("*.py"))


class _CustomFile(unittest.TestCase):
    """Each test gets its own empty prompts_custom.json; the owner's real file is never read or written."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.custom = pathlib.Path(self.temp.name) / "prompts_custom.json"
        for p in (patch.object(prompts, "CUSTOM_PATH", str(self.custom)), patch.object(prompts, "DATA_DIR", self.temp.name),
                  patch.dict(prompts._CACHE, {"def_mtime": None, "cust_mtime": None, "default": None, "custom": {}, "merged": None})):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self.temp.cleanup)

    def write_custom(self, items):
        self.custom.write_text(json.dumps({"version": 1, "items": items}, ensure_ascii=False), encoding="utf-8")
        prompts._CACHE["merged"] = None


class RegistryShape(unittest.TestCase):
    def setUp(self):
        self.data = json.loads((ROOT / "prompts" / "prompts_default.json").read_text(encoding="utf-8"))
        self.items = self.data["items"]

    def test_every_item_is_used_and_every_used_key_exists(self):
        code = _code()
        slots = {k for it in self.items.values() for k in (it.get("slots") or {}).values()}
        self.assertEqual([k for k in self.items if f'"{k}"' not in code and k not in slots], [])
        self.assertEqual(sorted(k for k in set(_REF.findall(code)) if k not in self.items), [])

    def test_every_item_sits_in_a_known_group(self):
        groups = {g["id"] for g in self.data["groups"]}
        self.assertEqual([k for k, it in self.items.items() if it.get("group") not in groups], [])

    def test_kinds_and_slots_hold_together(self):
        for key, it in self.items.items():
            kind = it.get("kind") or "text"
            self.assertIn(kind, ("text", "rules", "frame"), key)
            slots = it.get("slots") or {}
            if slots:
                self.assertEqual(kind, "frame", key)
            for slot, sub in slots.items():
                self.assertIn(sub, self.items, key)
                self.assertIn((self.items[sub].get("kind") or "text"), ("rules", "frame"), f"{key} -> {sub}")
                self.assertIn("{" + slot + "}", it["text"], key)
            allowed = set(it.get("placeholders") or ()) | set(slots)
            self.assertEqual(prompts.validate_placeholders(it["text"], allowed), [], key)
            if kind == "rules":
                self.assertTrue(any(sub == key for o in self.items.values() for sub in (o.get("slots") or {}).values()),
                                f"{key} is rules but no frame holds it")

    def test_retired_prefixes_name_no_live_key(self):
        for prefix in self.data.get("retired") or {}:
            self.assertEqual([k for k in self.items if k.startswith(prefix)], [], prefix)

    def test_no_system_prompt_constant_is_left_in_code(self):
        code = _code()
        for name in ("STAGE1_SYSTEM_PROMPT", "ATOMIZE_SYSTEM_PROMPT", "ADAPT_SYSTEM_PROMPT", "CREATOR_RULES",
                     "DIRECTOR_SECTION", "WORLD_ONLY_SECTION", "_CONCISE_COT_GUARD"):
            self.assertNotIn(name, code)


class Compose(_CustomFile):
    def test_a_filled_piece_is_not_read_again_for_placeholders(self):
        self.write_custom({"logic.rules": {"text": "R0 giữ nguyên {director} và {rules} như chữ."}})
        system = stage1_logic.system_prompt(direct=True)
        self.assertIn("R0 giữ nguyên {director} và {rules} như chữ.", system)
        self.assertIn(prompts.get_text("logic.director_rules"), system)

    def test_each_rules_edit_reaches_every_prompt_that_uses_it(self):
        rules = [k for k, it in prompts.get_studio_payload()["items"].items() if it["kind"] == "rules"]
        marker = "ĐÁNH-DẤU-STUDIO"
        self.write_custom({k: {"text": f"{marker} {k}"} for k in rules})
        seen = set()
        for entry in prompt_catalog.assembled():
            for key in entry["uses"]:
                if key in rules:
                    self.assertIn(f"{marker} {key}", entry["text"], entry["id"])
                    seen.add(key)
        self.assertEqual(sorted(set(rules) - seen), [])

    def test_catalog_matches_what_the_engine_sends(self):
        tail = "\n" + prompts.get_text("common.json_only")
        by_id = {e["id"]: e["text"] for e in prompt_catalog.assembled()}
        self.assertEqual(by_id["logic_director"], stage1_logic.system_prompt(direct=True) + tail)
        self.assertEqual(by_id["logic_plain"], stage1_logic.system_prompt() + tail)
        self.assertEqual(by_id["atoms"], atoms.atomize_system_prompt() + tail)
        self.assertEqual(by_id["summary"], scenes.summary_system_prompt() + tail)
        self.assertEqual(by_id["offscreen"], offscreen.system_prompt() + tail)
        self.assertEqual(by_id["adapt"], npc_adapt.adapt_system_prompt() + tail)
        self.assertEqual(by_id["relocate"], relocate.system_prompt() + tail)


class StudioGuards(_CustomFile):
    def test_a_frame_cannot_be_saved(self):
        with self.assertRaisesRegex(ValueError, "khung cấu trúc"):
            prompts.save_custom({"logic.frame": {"text": "x"}})
        self.assertFalse(self.custom.exists())

    def test_a_frame_override_left_in_the_file_is_ignored(self):
        before = stage1_logic.system_prompt()
        self.write_custom({"logic.frame": {"text": "hỏng"}, "common.json_only": {"text": "hỏng"}})
        self.assertEqual(stage1_logic.system_prompt(), before)
        self.assertNotEqual(prompts.get_text("common.json_only"), "hỏng")

    def test_rules_cannot_be_emptied_but_can_be_edited_and_reset(self):
        with self.assertRaisesRegex(ValueError, "không được để trống"):
            prompts.save_custom({"memory.atoms_rules": {"text": "  \n"}})
        payload = prompts.save_custom({"memory.atoms_rules": {"text": "Luật mới."}})
        self.assertTrue(payload["items"]["memory.atoms_rules"]["is_custom"])
        self.assertIn("Luật mới.", atoms.atomize_system_prompt())
        payload = prompts.reset_custom(["memory.atoms_rules"])
        self.assertFalse(payload["items"]["memory.atoms_rules"]["is_custom"])

    def test_payload_marks_kinds_and_where_a_piece_goes(self):
        items = prompts.get_studio_payload()["items"]
        self.assertTrue(items["logic.frame"]["locked"])
        self.assertEqual(items["logic.rules"]["kind"], "rules")
        self.assertFalse(items["logic.rules"]["locked"])
        self.assertEqual(items["logic.rules"]["part_of"], [{"frame": "logic.frame", "slot": "rules"}])
        self.assertEqual(items["writer.core_rules"]["kind"], "text")

    def test_edits_on_keys_the_engine_dropped_are_listed_and_can_be_removed(self):
        self.write_custom({"post_render.scene_vibe": {"text": "cũ"}, "writer.core_rules": {"text": "mới"}})
        payload = prompts.get_studio_payload()
        self.assertEqual([r["key"] for r in payload["retired"]], ["post_render.scene_vibe"])
        self.assertTrue(payload["retired"][0]["note"])
        self.assertEqual(payload["custom_count"], 1)
        payload = prompts.reset_custom(["post_render.scene_vibe"])
        self.assertEqual(payload["retired"], [])
        self.assertTrue(payload["items"]["writer.core_rules"]["is_custom"])


if __name__ == "__main__":
    unittest.main()
