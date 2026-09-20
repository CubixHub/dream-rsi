"""Unit tests for the SPEC S9 run state machine (dreamrsi step's compute_step)."""
from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))

from _util import init_toy_task, make_temp_dir, rmtree, listing

from dream_rsi import cli
from dream_rsi.config import Task
from dream_rsi.state import State
from dream_rsi.tree import read_json
from dream_rsi.engines import MockEngine


def new_task(revisions=1, target_iterations=1):
    tmp = make_temp_dir()
    root = os.path.join(tmp, ".dream-rsi")
    # revisions=1 means only the incumbent v0 is ever evaluated in "dream" (no developer agent
    # needed), which keeps this test to discovery-agent spawns only.
    task = init_toy_task(root, workers=1, rounds=1, replay_rounds=1, revisions=revisions)
    task.data["beta_sweep"] = [0.5]
    st = State(task.state_file())
    st.set(target_iterations=target_iterations)
    return tmp, task, st


class TestDryRunIsSideEffectFree(unittest.TestCase):
    def setUp(self):
        self.tmp, self.task, self.st = new_task()

    def tearDown(self):
        rmtree(self.tmp)

    def test_dry_does_not_mutate_state_or_files_mid_round(self):
        # start the iteration and materialize round 1's batch (non-dry): this is the "once an
        # iteration is started" precondition.
        a1 = cli.compute_step(self.task, self.st, dry=False, force=False)
        self.assertEqual(a1["action"], "spawn_discovery")

        root = self.task.root
        state_before = read_json(self.task.state_file())
        files_before = listing(root)

        # repeated dry calls while agents haven't run yet must not touch anything on disk, and
        # must keep describing the same pending action (round 1's batch is not re-materialized).
        first_dry = None
        for _ in range(3):
            dry_action = cli.compute_step(self.task, self.st, dry=True, force=False)
            self.assertEqual(dry_action["action"], "spawn_discovery")
            cells = sorted(c["cell"] for c in dry_action["cells"])
            if first_dry is None:
                first_dry = cells
            else:
                self.assertEqual(cells, first_dry)

        state_after = read_json(self.task.state_file())
        files_after = listing(root)
        self.assertEqual(state_before, state_after)
        self.assertEqual(files_before, files_after)

    def test_dry_never_mutates_at_any_point_through_a_full_run(self):
        """Interleave a dry preview before every real step, for the whole run: whatever boundary
        it lands on (mid-round wait, finalize, dream start, awaiting developer, select, done),
        the dry call must never change state.json or the file listing."""
        engine = MockEngine(self.task)
        cli.compute_step(self.task, self.st, dry=False, force=False)   # idle -> explore (not dry-safe itself)
        seen_actions = set()
        for _ in range(50):
            root = self.task.root
            state_before = read_json(self.task.state_file())
            files_before = listing(root)
            dry_action = cli.compute_step(self.task, self.st, dry=True, force=False)
            seen_actions.add(dry_action["action"])
            state_after = read_json(self.task.state_file())
            files_after = listing(root)
            self.assertEqual(state_before, state_after, dry_action)
            self.assertEqual(files_before, files_after, dry_action)
            if dry_action["action"] == "done":
                break
            real_action = cli.compute_step(self.task, self.st, dry=False, force=False)
            ra = real_action["action"]
            if ra == "spawn_discovery":
                engine.discovery(real_action)
            elif ra == "spawn_developer":
                engine.developer(real_action)
            # else ("done" or anything else): loop back around, the next dry preview will
            # observe and assert on it (and break the loop) at the top.
        self.assertIn("done", seen_actions)


def _drive_capturing_phases(task, st, engine, max_steps=200):
    phases = []
    for _ in range(max_steps):
        action = cli.compute_step(task, st, dry=False, force=False)
        phases.append(st["phase"])
        a = action["action"]
        if a == "done":
            return phases
        if a == "spawn_discovery":
            engine.discovery(action)
        elif a == "spawn_developer":
            engine.developer(action)
        else:
            raise AssertionError(f"unexpected action {a}: {action}")
    raise AssertionError("did not reach done")


class TestPhaseTransitions(unittest.TestCase):
    # revisions=2 forces the dream phase to pause at "spawn_developer" (a real return point),
    # so phase=="dream" is actually observable via st["phase"] between compute_step calls;
    # with revisions=1 the whole dream phase (evaluate incumbent -> select) completes inside a
    # single compute_step call and is never externally visible mid-way.
    def test_one_iteration_goes_explore_then_dream_then_done(self):
        tmp, task, st = new_task(revisions=2, target_iterations=1)
        try:
            phases = _drive_capturing_phases(task, st, MockEngine(task))
            self.assertIn("explore", phases)
            self.assertIn("dream", phases)
            self.assertEqual(phases[-1], "done")
            # explore must precede dream, which must precede done.
            self.assertLess(phases.index("explore"), phases.index("dream"))
            self.assertLess(phases.index("dream"), len(phases) - 1 if phases[-1] == "done" else len(phases))
            self.assertEqual(st["phase"], "done")
            self.assertEqual(st["completed_iterations"], 1)
        finally:
            rmtree(tmp)

    def test_two_iterations_alternate_explore_dream_explore_dream_done(self):
        tmp, task, st = new_task(revisions=2, target_iterations=2)
        try:
            phases = _drive_capturing_phases(task, st, MockEngine(task))
            # find the transition points: explore(1) -> dream(1) -> explore(2) -> dream(2) -> done
            first_dream = phases.index("dream")
            second_explore = next(i for i in range(first_dream, len(phases)) if phases[i] == "explore")
            second_dream = next(i for i in range(second_explore, len(phases)) if phases[i] == "dream")
            self.assertLess(0, first_dream)
            self.assertLess(first_dream, second_explore)
            self.assertLess(second_explore, second_dream)
            self.assertEqual(st["phase"], "done")
            self.assertEqual(st["completed_iterations"], 2)
        finally:
            rmtree(tmp)


class TestStepIsIdempotentAcrossReloads(unittest.TestCase):
    def test_recomputing_from_disk_gives_the_same_next_action(self):
        tmp, task, st = new_task()
        try:
            a1 = cli.compute_step(task, st, dry=False, force=False)
            self.assertEqual(a1["action"], "spawn_discovery")
            cells1 = sorted(c["cell"] for c in a1["cells"])

            # a completely fresh Task/State pair, re-derived purely from disk, must describe the
            # same pending action (dreamrsi step re-derives from files, never from memory: S9).
            task2 = Task.load(task.root)
            st2 = State(task2.state_file())
            a2 = cli.compute_step(task2, st2, dry=True, force=False)
            self.assertEqual(a2["action"], "spawn_discovery")
            self.assertEqual(sorted(c["cell"] for c in a2["cells"]), cells1)
        finally:
            rmtree(tmp)


if __name__ == "__main__":
    unittest.main()
