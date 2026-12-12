import copy
import unittest

from iso_engine import background


def fixture():
    clock = {"mode": "day_counter", "day": 1, "hour": 8, "minute": 0}
    places = {"home": {"name": "Nhà", "travel_min": 0},
              "library": {"name": "thư viện", "travel_min": 10}}
    pack = {"cast": [{"char_id": "vy"}, {"char_id": "tuan"}], "locations": places,
            "characters": {"vy": {"meta": {"name": "Vy"}}, "tuan": {"meta": {"name": "Tuấn"}}}}
    state = {"clock": clock, "locations": copy.deepcopy(places), "entities": {
        "user": {"location_id": "home"}, "vy": {"location_id": "home"},
        "tuan": {"location_id": "library"}}}
    return pack, state


def command(pack, state, action, **kw):
    return background.command(pack, state, [], {"action": action, **kw})


def event(turn, text, witnesses, clock):
    return {"speaker": "user", "turn_id": turn, "events": [{"actor_id": "user", "kind": "speech",
            "text": text, "witnesses": witnesses, "clock": clock}]}


class BackgroundTests(unittest.TestCase):
    def test_schedule_transit_arrival_privacy_and_immutability(self):
        pack, original = fixture()
        saved = copy.deepcopy(original)
        state = command(pack, original, "schedule", minutes=5, actor_id="vy", location_id="library",
                        activity="Đọc sách", share="Chào Tuấn")
        self.assertEqual(original, saved)
        state = command(pack, state, "advance", minutes=5)
        self.assertEqual(state["entities"]["vy"]["transit"]["to"], "library")
        self.assertEqual(state["entities"]["vy"]["location_id"], "home")
        state = command(pack, state, "advance", minutes=10)
        self.assertEqual(state["entities"]["vy"]["location_id"], "library")
        share = next(x for x in state["background"]["log"] if x["kind"] == "share")
        self.assertEqual(share["witnesses"], ["tuan", "vy"])
        self.assertEqual(share["text"], "Chào Tuấn")
        self.assertEqual(state["entities"]["user"], original["entities"]["user"])

    def test_large_advance_matches_small_and_replay_is_idempotent(self):
        pack, state = fixture()
        state = command(pack, state, "schedule", minutes=5, actor_id="vy", location_id="library", activity="Đọc")
        once = command(pack, state, "advance", minutes=180)
        step = copy.deepcopy(state)
        for minutes in (5, 10, 25, 140):
            step = command(pack, step, "advance", minutes=minutes)
        self.assertEqual(once, step)
        before = copy.deepcopy(once)
        background.process(pack, once, [], state["clock"])
        self.assertEqual(once, before)

    def test_midnight_conflict_and_cancel(self):
        pack, state = fixture()
        state["clock"].update(hour=23, minute=58)
        state = command(pack, state, "schedule", minutes=2, actor_id="vy", location_id="library", activity="Đi")
        state = command(pack, state, "schedule", minutes=3, actor_id="vy", location_id="home", activity="Về")
        state = command(pack, state, "advance", minutes=4)
        self.assertEqual((state["clock"]["day"], state["clock"]["hour"], state["clock"]["minute"]), (2, 0, 2))
        self.assertTrue(any(x["kind"] == "conflict" for x in state["background"]["log"]))
        with self.assertRaises(ValueError):
            command(pack, state, "cancel", task_id="task:1")
        state = command(pack, state, "schedule", minutes=30, actor_id="tuan", location_id="home", activity="Về")
        state = command(pack, state, "cancel", task_id="task:3")
        self.assertFalse(any(x["id"] == "task:3" for x in state["background"]["queue"]))

    def test_hint_and_appointment_private_reschedule(self):
        pack, state = fixture()
        pack["cast"][1]["schedule_hint"] = {"afternoon": "home"}
        clock = copy.deepcopy(state["clock"])
        history = [event(1, "Hẹn Vy ở thư viện lúc 9 giờ hôm nay.", ["user", "vy", "tuan"], clock),
                   event(2, "Dời hẹn ở thư viện sang 10 giờ hôm nay.", ["user", "vy"], clock)]
        state = background.command(pack, state, history, {"action": "advance", "minutes": 125})
        self.assertEqual(state["entities"]["vy"]["location_id"], "library")
        arrivals = [x for x in state["background"]["log"] if x["kind"] == "arrival" and x["actor_id"] == "vy"]
        self.assertEqual(len(arrivals), 1)
        self.assertEqual(arrivals[0]["clock"]["hour"], 10)
        self.assertEqual(state["entities"]["tuan"]["location_id"], "library")
        state = background.command(pack, state, history, {"action": "advance", "minutes": 120})
        self.assertEqual(state["entities"]["tuan"]["location_id"], "home")

    def test_validation_and_disabled_noop(self):
        pack, state = fixture()
        original = copy.deepcopy(state)
        background.process(pack, state, [], state["clock"])
        self.assertEqual(state, original)
        for request in ({"action": "advance", "minutes": 0},
                        {"action": "advance", "minutes": True},
                        {"action": "schedule", "minutes": 1, "actor_id": "user", "location_id": "home", "activity": "x"},
                        {"action": "schedule", "minutes": 1, "actor_id": "vy", "location_id": "unknown", "activity": "x"}):
            with self.subTest(request=request), self.assertRaises(ValueError):
                background.command(pack, state, [], request)
        self.assertEqual(state, original)

    def test_simultaneous_zero_travel_and_arrival_share(self):
        pack, state = fixture()
        state = command(pack, state, "schedule", minutes=5, actor_id="vy", location_id="library",
                        activity="Gặp", share="Chào Tuấn")
        state = command(pack, state, "schedule", minutes=15, actor_id="tuan", location_id="library",
                        activity="Chờ", share="Chào Vy")
        state = command(pack, state, "advance", minutes=15)
        shares = [item for item in state["background"]["log"] if item["kind"] == "share"]
        self.assertEqual(len(shares), 2)
        self.assertTrue(all(item["witnesses"] == ["tuan", "vy"] for item in shares))
        self.assertEqual({(item["actor_id"], item["source_task_id"]) for item in shares},
                         {("vy", "task:1"), ("tuan", "task:2")})

    def test_arrival_before_departure_when_same_minute(self):
        pack, state = fixture()
        state = command(pack, state, "schedule", minutes=15, actor_id="vy", location_id="home", activity="Về")
        state = command(pack, state, "schedule", minutes=5, actor_id="vy", location_id="library", activity="Tới")
        state = command(pack, state, "advance", minutes=15)
        self.assertEqual(state["entities"]["vy"]["location_id"], "home")
        self.assertFalse(any(item["kind"] == "conflict" for item in state["background"]["log"]))

    def test_rescheduled_agenda_only_imports_latest_and_cancellation_removes_it(self):
        pack, state = fixture()
        clock = copy.deepcopy(state["clock"])
        history = [event(1, "Hẹn Vy ở thư viện lúc 9 giờ hôm nay.", ["user", "vy"], clock),
                   event(2, "Dời hẹn ở thư viện sang 10 giờ hôm nay.", ["user", "vy"], clock)]
        state = background.command(pack, state, history, {"action": "advance", "minutes": 1})
        self.assertEqual([item["id"] for item in state["background"]["queue"]], ["agenda:vy:2:0"])
        history.append(event(3, "Hủy hẹn ở thư viện.", ["user", "vy"], clock))
        state = background.command(pack, state, history, {"action": "advance", "minutes": 1})
        self.assertEqual(state["background"]["queue"], [])

    def test_player_movement_does_not_rewrite_earlier_witnesses(self):
        pack, state = fixture()
        state = command(pack, state, "schedule", minutes=5, actor_id="vy", location_id="library",
                        activity="Gặp", share="Lời nhắn")
        old = copy.deepcopy(state["clock"])
        state["clock"]["minute"] = 20
        state["entities"]["user"]["location_id"] = "library"
        background.process(pack, state, [], old)
        shared = next(item for item in state["background"]["log"] if item["kind"] == "share")
        self.assertNotIn("user", shared["witnesses"])

    def test_calendar_crosses_year(self):
        pack, state = fixture()
        state["clock"] = {"mode": "calendar", "year": 2027, "month": 12, "day": 31, "hour": 23, "minute": 55}
        state = command(pack, state, "advance", minutes=10)
        self.assertEqual((state["clock"]["year"], state["clock"]["month"], state["clock"]["day"],
                          state["clock"]["hour"], state["clock"]["minute"]), (2028, 1, 1, 0, 5))


if __name__ == "__main__":
    unittest.main()
