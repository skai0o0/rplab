import copy
import unittest

from iso_engine.agenda import is_planning, project, project_for_writer, writer_context


CALENDAR = {"mode": "calendar", "year": 2027, "month": 12, "day": 31, "hour": 23, "minute": 50}
COUNTER = {"mode": "day_counter", "day": 12, "hour": 23, "minute": 50}


def entry(turn, text, witnesses=("user", "vy"), clock=CALENDAR, **changes):
    event = {"actor_id": "user", "kind": "whisper", "text": text,
             "witnesses": list(witnesses), "clock": copy.deepcopy(clock), **changes}
    return {"speaker": "user", "turn_id": turn, "events": [event]}


class AgendaTests(unittest.TestCase):
    def test_writer_prioritizes_before_truncating_and_preserves_inspector_order(self):
        now = {"mode": "day_counter", "day": 13, "hour": 8, "minute": 0}
        history = [entry(1, "Hẹn gặp ở thư viện lúc 8 giờ hôm nay.", clock=now),
                   entry(2, "Hẹn gặp ở nhà ga lúc 9 giờ hôm nay.", clock=now)]
        history.extend(entry(i, "Tôi định đi đến sân trường ngày mai.", clock=now) for i in range(3, 115))
        self.assertEqual([x["turn_id"] for x in project_for_writer(history, ["vy"], now)][:2], [1, 2])
        self.assertEqual([x["turn_id"] for x in project(history, ["vy"], now)][:2], [114, 113])
        later = {**now, "hour": 10}
        self.assertFalse(any(x["turn_id"] in (1, 2) for x in project_for_writer(history, ["vy"], later)))

    def test_writer_shared_agenda_respects_private_change(self):
        history = [entry(1, "Hẹn gặp ở thư viện lúc 8 giờ ngày mai.", ("user", "vy", "tuan")),
                   entry(2, "Dời hẹn ở thư viện sang 9 giờ ngày mai.", ("user", "vy"))]
        self.assertEqual([x["turn_id"] for x in project_for_writer(history, ["vy"], CALENDAR)], [2])
        plans, superseded = writer_context(history, ["vy"], CALENDAR)
        self.assertEqual(plans, project_for_writer(history, ["vy"], CALENDAR))
        self.assertEqual(superseded, {(0, 0)})
        self.assertTrue(all(not key.startswith("_") for item in plans for key in item))
        self.assertEqual([x["turn_id"] for x in project_for_writer(history, ["tuan"], CALENDAR)], [1])
        self.assertEqual(project_for_writer(history, ["vy", "tuan"], CALENDAR), [])
        history.append(entry(3, "Hủy hẹn ở thư viện.", ("user", "vy")))
        self.assertEqual(project_for_writer(history, ["vy"], CALENDAR), [])

    def test_vietnamese_calendar_appointment_across_year(self):
        history = [entry(1, 'Tôi ghé tai Vy nói nhỏ “Mai gặp nhau lúc 8 giờ ở thư viện nhé.”')]
        before = copy.deepcopy(history)
        agenda = project(history, ["vy"], CALENDAR)
        self.assertEqual(agenda, [{"turn_id": 1, "event_index": 0, "kind": "appointment",
            "text": history[0]["events"][0]["text"], "created": CALENDAR,
            "due": {"mode": "calendar", "year": 2028, "month": 1, "day": 1, "hour": 8, "minute": 0},
            "status": "scheduled"}])
        self.assertEqual(history, before)
        self.assertEqual(project(history, ["tuan"], CALENDAR), [])

    def test_day_counter_and_due_past(self):
        history = [entry(1, "Hẹn gặp ở thư viện lúc 15:30 ngày mai.", clock=COUNTER)]
        due = {"mode": "day_counter", "day": 13, "hour": 15, "minute": 30}
        self.assertEqual(project(history, ["vy"], COUNTER)[0]["due"], due)
        self.assertEqual(project(history, ["vy"], due)[0]["status"], "due")
        self.assertEqual(project(history, ["vy"], {**due, "minute": 31})[0]["status"], "past")

    def test_intention_and_guard_does_not_execute_future_movement(self):
        self.assertTrue(is_planning("Tôi định đi đến thư viện ngày mai."))
        self.assertTrue(is_planning("Tôi đi đến thư viện ngày mai."))
        self.assertTrue(is_planning("Mai gặp nhau lúc 8 giờ nhé?"))
        self.assertFalse(is_planning("Tôi đi đến sân trường và hẹn Vy ngày mai."))
        self.assertFalse(is_planning("Tôi đi đến sân trường."))
        self.assertEqual(project([entry(1, "Tôi định đi đến thư viện ngày mai.")], ["vy"], CALENDAR)[0]["kind"], "intention")
        self.assertEqual(project([entry(1, "Tôi đi đến thư viện ngày mai.")], ["vy"], CALENDAR)[0]["kind"], "intention")

    def test_future_mentioned_before_movement_blocks_actual_move(self):
        for text in ("Ngày mai tôi đi đến sân trường và hẹn Vy lúc 8 giờ.",
                     "Mai tôi đi đến sân trường.", "mai tôi đi đến sân trường."):
            with self.subTest(text=text):
                self.assertTrue(is_planning(text))
        for text in ("Tôi gặp nhau ở sân trường.", "Hôm nay tôi đi đến sân trường.",
                     "Tôi đi đến sân trường và hẹn Vy ngày mai."):
            with self.subTest(text=text):
                self.assertFalse(is_planning(text))

    def test_reminder_without_complete_time_has_no_invented_due(self):
        for text in ("Hẹn gặp ở thư viện ngày mai.", "Hẹn gặp ở thư viện lúc 8 giờ."):
            with self.subTest(text=text):
                item = project([entry(1, text)], ["vy"], CALENDAR)[0]
                self.assertIsNone(item["due"])
                self.assertEqual(item["status"], "planned")
        timeless = {"mode": "timeless", "hour": 20, "minute": 0}
        item = project([entry(1, "Hẹn gặp ở thư viện lúc 8 giờ ngày mai.", clock=timeless)], ["vy"], timeless)[0]
        self.assertIsNone(item["due"])

    def test_reschedule_and_cancel_are_private_and_group_is_consistent(self):
        history = [entry(1, "Hẹn gặp ở thư viện lúc 8 giờ ngày mai.", ("user", "vy", "tuan")),
                   entry(2, "Dời hẹn ở thư viện sang 9 giờ ngày mai.", ("user", "vy"))]
        vy = project(history, ["vy"], CALENDAR)
        self.assertEqual([item["status"] for item in vy], ["scheduled", "rescheduled"])
        self.assertEqual(vy[0]["due"]["hour"], 9)
        self.assertEqual(vy[0]["replaces"], {"turn_id": 1, "event_index": 0})
        self.assertEqual(project(history, ["tuan"], CALENDAR)[0]["status"], "scheduled")
        self.assertEqual(project(history, ["vy", "tuan"], CALENDAR), [])
        history.append(entry(3, "Hủy hẹn ở thư viện.", ("user", "vy")))
        vy = project(history, ["vy"], CALENDAR)
        self.assertEqual([item["status"] for item in vy], ["cancelled", "cancelled", "rescheduled"])
        self.assertEqual(vy[0]["replaces"], {"turn_id": 2, "event_index": 0})
        self.assertEqual(project(history, ["vy", "tuan"], CALENDAR), [])

    def test_updates_require_one_matching_pending_appointment(self):
        history = [entry(1, "Hẹn gặp ở thư viện lúc 8 giờ ngày mai."),
                   entry(2, "Hẹn gặp ở nhà ga lúc 9 giờ ngày mai."),
                   entry(3, "Hủy hẹn."), entry(4, "Dời hẹn sang 10 giờ ngày mai.")]
        self.assertEqual([item["turn_id"] for item in project(history, ["vy"], CALENDAR)], [2, 1])
        history.append(entry(5, "Hủy hẹn ở thư viện."))
        found = project(history, ["vy"], CALENDAR)
        self.assertEqual(next(item for item in found if item["turn_id"] == 1)["status"], "cancelled")
        self.assertEqual(next(item for item in found if item["turn_id"] == 2)["status"], "scheduled")

    def test_different_viewers_must_know_both_update_and_source(self):
        history = [entry(1, "Hẹn gặp ở thư viện lúc 8 giờ ngày mai.", ("user", "vy")),
                   entry(2, "Dời hẹn ở thư viện sang 9 giờ ngày mai.", ("user", "vy", "tuan"))]
        self.assertEqual(project(history, ["tuan"], CALENDAR), [])
        self.assertEqual(project(history, ["vy", "tuan"], CALENDAR), [])

    def test_long_history_and_invalid_records_do_not_leak(self):
        history = [entry(1, "Hẹn gặp ở thư viện lúc 8 giờ ngày mai.")]
        history.extend(entry(i, "Chào mọi người", ("user", "vy", "tuan")) for i in range(2, 103))
        history += [entry(103, "Hẹn gặp ở sân lúc 9 giờ ngày mai.", actor_id="vy"),
                    {"speaker": "vy", "turn_id": 104, "events": [entry(1, "Hẹn gặp ngày mai lúc 8 giờ.")["events"][0]]},
                    {"speaker": "user", "turn_id": 105, "content": "Hẹn gặp ngày mai lúc 8 giờ.", "witnesses": ["vy"]},
                    entry(106, "Tôi nghĩ thầm hẹn gặp ngày mai lúc 8 giờ.", kind="speech"),
                    entry(107, "Hẹn gặp ngày mai lúc 8 giờ.", witnesses=("user", None))]
        self.assertEqual([item["turn_id"] for item in project(history, ["vy"], CALENDAR)], [1])
        self.assertEqual(project(history, ["tuan"], CALENDAR), [])
        self.assertEqual(project(history, [], CALENDAR), [])

    def test_questions_conditionals_negations_and_ambiguous_updates_ignored(self):
        variants = ("Mai gặp nhau lúc 8 giờ ở thư viện nhé?", "Nếu trời đẹp hẹn gặp ở thư viện lúc 8 giờ ngày mai.",
                    "Không hẹn gặp ở thư viện lúc 8 giờ ngày mai.", "Có thể hẹn gặp lúc 8 giờ ngày mai.",
                    "Hẹn gặp ở thư viện hoặc nhà ga lúc 8 giờ ngày mai.",
                    "Hẹn gặp lúc 25 giờ ngày mai.", "Hẹn gặp lúc 8 giờ và 9 giờ ngày mai.")
        for text in variants:
            with self.subTest(text=text):
                self.assertEqual(project([entry(1, text)], ["vy"], CALENDAR), [])

    def test_compound_words_are_not_plans(self):
        for text in ("Tôi đi đến điểm hẹn.", "Tôi đi đến chỗ hẹn.",
                     "Tôi đi đến nơi cố định.", "Tôi đi đến nơi quy định.",
                     "Tôi đi đến nơi ổn định."):
            with self.subTest(text=text):
                self.assertFalse(is_planning(text))
                self.assertEqual(project([entry(1, text)], ["vy"], CALENDAR), [])

    def test_future_change_is_intention_and_does_not_change_appointment(self):
        initial = entry(1, "Hẹn gặp ở thư viện lúc 8 giờ ngày mai.")
        for text in ("Tôi định hủy hẹn.", "Tôi sẽ dời hẹn ở thư viện sang 9 giờ ngày mai."):
            with self.subTest(text=text):
                items = project([initial, entry(2, text)], ["vy"], CALENDAR)
                self.assertEqual(items[0]["kind"], "intention")
                self.assertEqual(items[1]["status"], "scheduled")

    def test_unsupported_change_references_do_not_mutate_appointment(self):
        initial = entry(1, "Hẹn gặp ở thư viện lúc 8 giờ ngày mai.")
        for text in ("Hủy hẹn với Tuấn.", "Hủy hẹn lúc 9 giờ ngày mai.",
                     "Dời hẹn với Tuấn sang 9 giờ ngày mai.",
                     "Dời hẹn lúc 7 giờ sang 9 giờ ngày mai.",
                     "Hủy hẹn ở nhà ga."):
            with self.subTest(text=text):
                items = project([initial, entry(2, text)], ["vy"], CALENDAR)
                self.assertEqual(len(items), 1)
                self.assertEqual(items[0]["status"], "scheduled")

    def test_person_named_mai_does_not_supply_a_due_date(self):
        item = project([entry(1, "Hẹn Mai lúc 8 giờ.")], ["vy"], CALENDAR)[0]
        self.assertIsNone(item["due"])
        self.assertEqual(item["status"], "planned")
        item = project([entry(1, "Mai gặp nhau lúc 8 giờ.")], ["vy"], CALENDAR)[0]
        self.assertEqual(item["due"]["day"], 1)
        self.assertEqual(item["due"]["year"], 2028)


if __name__ == "__main__":
    unittest.main()
