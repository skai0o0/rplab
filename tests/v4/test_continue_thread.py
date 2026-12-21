"""Pressing "Tiếp diễn": the thread of the latest exchange goes on (rplab/pipeline/thread.py).

Live, 12-14 to 12-21, 56 of 58 presses gave a single message. Once two characters had answered the
player's line, every press counted as one more chain turn of that line and stopped there; the turn
went to someone who had not spoken since that line (a bystander), or to the first background hook;
and it passed on only to someone called by name who had not spoken yet, so two people could not go
back and forth. The Writer was told to react to the player's action, though the player did nothing.
"""

import copy
import unittest

from rplab.domains import hooks as hooks_lib
from rplab.pipeline import orchestrator, thread, v3_pipeline
from tests.v4.test_director import ANH, BINH, NGAN, Run, plan, step

TASK = '"Ngân, dạy Bình làm bài tập đi."'
SILENT = "im lặng để cảnh tự diễn tiếp"  # writer.flow_silent


def press(run, force=None):
    """The Continue button: no words, no speaker."""
    run.decision, run.state, _ = v3_pipeline.route_v3_turn(
        "", "", "", run.pack, run.state, run.history, source="user", new_user_turn=False,
        options=run.options, direct_fn=run.direct_fn, force=force,
    )
    return run.decision


def beat(run, *texts):
    """One press and the chain the client plays after it, the n-th turn written as ``texts[n]``.
    Returns the speakers and the last handoff."""
    press(run)
    speakers, handoff = [], {}
    for i, text in enumerate(texts):
        speakers.append(run.decision["speaker"])
        handoff = run.commit(text)["handoff"]
        if not handoff.get("next_speaker") or i == len(texts) - 1:
            break
        run.chain()
    return speakers, handoff


def task_given():
    """The player gives Ngân a task with Bình; Ngân says yes. Ánh is in the room too."""
    run = Run(None, text=TASK, targets=(NGAN,))
    run.commit('"Ừ, để em."')
    return run


def zone4(run):
    return orchestrator.compile_turn(run.pack, run.state, run.history, run.decision, [], {})[0][-1]["content"]


class OnePressOneBeat(unittest.TestCase):
    def test_the_task_plays_out_between_the_two(self):
        run = task_given()
        first = press(run)["_script_beat"]
        self.assertEqual((first["actor"], first["targets"], first.get("carry_on")), (NGAN, [BINH], True))
        run = task_given()
        speakers, handoff = beat(run, '*Ngân kéo ghế ngồi cạnh Bình.* "Đưa vở đây chị xem."',
                                 '"Dạ, bài này em chưa hiểu."', '"Để chị giảng lại từ đầu."')
        self.assertEqual(speakers, [NGAN, BINH, NGAN])  # chain_max 2: the press and two follow-ups
        self.assertEqual(handoff["stop_reason"], "beat_complete")

    def test_presses_in_a_row_keep_passing_the_turn(self):
        run = task_given()
        beat(run, '*Ngân kéo ghế ngồi cạnh Bình.* "Đưa vở đây chị xem."', '"Dạ, bài này khó quá."',
             '"Để chị giảng lại từ đầu."')
        # The next press starts where the beat stopped, and gets its own two follow-ups.
        speakers, _ = beat(run, '"Dạ, chị giảng đi."', '"Nhìn đây nè."', '"À, em hiểu rồi."')
        self.assertEqual(speakers, [BINH, NGAN, BINH])
        self.assertEqual(run.history[-1]["v3_meta"]["stage1_source"], "thread")

    def test_no_bystander_and_no_background_hook(self):
        def restless(st):
            st["entities"][ANH]["mood"] = "anxious"
            st["entities"][ANH]["silence_turns"] = 5

        run = Run(None, text=TASK, targets=(NGAN,), state_edit=restless)
        run.commit('"Ừ, để em."')
        hooks = hooks_lib.generate_hooks(run.pack, copy.deepcopy(run.state), run.history, scene_loc="phong_302",
                                         atoms=[], current_turn=3)
        self.assertTrue(hooks)  # an idle scene would start one of these
        for _ in range(2):
            speakers, _ = beat(run, '"A."', '"B."', '"C."')
            self.assertNotIn(ANH, speakers)
        self.assertNotIn("autonomous_hook", [m.get("v3_meta", {}).get("stage1_source") for m in run.history])

    def test_alone_with_the_player_one_message_then_back_to_them(self):
        run = Run(None, text='"Ngân ơi, nay đi học không?"', targets=(NGAN,))
        run.commit('"Có chứ."')
        speakers, handoff = beat(run, '*Ngân xếp sách vào cặp.*', '"x"')
        self.assertEqual(speakers, [NGAN])
        self.assertEqual(handoff["stop_reason"], "thread_done")


class WhoGoesNext(unittest.TestCase):
    def test_a_name_called_out_brings_a_third_in(self):
        run = task_given()
        speakers, _ = beat(run, '*Ngân quay sang Ánh.* "Ánh ơi, cho mượn cây bút."', '"Nè."')
        self.assertEqual(speakers, [NGAN, ANH])

    def test_someone_the_player_spoke_to_answers_first(self):
        run = Run(None, text='"Ngân, Bình, hai đứa làm bài đi."', targets=(NGAN, BINH), options={"chain_max": 0})
        first = run.decision["speaker"]
        run.commit('"Dạ."')
        other = BINH if first == NGAN else NGAN
        dec = press(run)
        self.assertEqual((dec["speaker"], dec["_script_beat"]["targets"]), (other, ["user"]))
        self.assertFalse(dec["_silent"])  # answering the player is not watching in silence
        self.assertNotIn(SILENT, zone4(run))

    def test_a_waiting_script_step_plays_first(self):
        run = Run(plan(step(ANH), step(NGAN, targets=(ANH,), action="react")))
        self.assertEqual(run.commit('"Chốt rồi."')["handoff"]["next_speaker"], NGAN)
        dec = press(run)  # instead of the queue bar's own button
        self.assertEqual((dec["speaker"], dec["_script_beat"].get("index")), (NGAN, 1))
        self.assertNotEqual(dec["_script_beat"].get("engine"), "thread")
        self.assertFalse(dec["_silent"])

    def test_a_task_texted_to_someone_away_plays_where_they_are(self):
        def away(st):
            st["entities"][NGAN]["location_id"] = "can_tin"
            st["entities"][BINH]["location_id"] = "can_tin"

        run = Run(None, text='*Nhắn cho Ngân* "Ngân dạy Bình làm bài giúp tui nha"', targets=(NGAN,),
                  text_state="remote_dm", state_edit=away)
        run.commit("Ok để t lo")
        dec = press(run)
        self.assertEqual((dec["speaker"], dec["_script_beat"]["location"], dec["_script_beat"]["targets"]),
                         (NGAN, "can_tin", [BINH]))
        reply = run.commit('*Ngân kéo ghế cạnh Bình, mở vở ra.* "Bài nào khó, chỉ chị xem."')
        self.assertEqual(reply["handoff"]["next_speaker"], BINH)
        self.assertEqual(run.chain()["_script_beat"]["via"], "in_person")


class WriterAndRegenerate(unittest.TestCase):
    def test_the_writer_is_told_the_player_watches(self):
        run = task_given()
        press(run)
        run.commit('*Ngân kéo ghế ngồi cạnh Bình.* "Đưa vở đây chị xem."')
        run.chain()
        z4 = zone4(run)
        self.assertIn(SILENT, z4)
        self.assertNotIn("Lượt phản ứng tiếp nối", z4)  # writer.flow_continue: react to the player
        self.assertIn("đã có người đáp", z4)
        self.assertNotIn("vừa khởi xướng", z4)
        self.assertTrue(z4.rstrip().endswith(")") and "(Viết lượt của" in z4.split("\n\n")[-1])

    def test_regenerating_a_beat_message_plays_its_step_again(self):
        run = task_given()
        state0, history0 = copy.deepcopy(run.state), copy.deepcopy(run.history)
        played = press(run)["_script_beat"]
        # The server's regenerate: the state before that message, the speaker kept.
        state = copy.deepcopy(state0)
        thread.replay(state, history0, played)
        dec, _, _ = v3_pipeline.route_v3_turn(
            "", "", "", run.pack, state, history0, source="user", force=played["actor"], options=run.options,
            direct_fn=run.direct_fn,
        )
        again = dec["_script_beat"]
        self.assertEqual((again["actor"], again["targets"], again["engine"]), (played["actor"], played["targets"], "thread"))
        self.assertTrue(dec["_silent"])


if __name__ == "__main__":
    unittest.main()
