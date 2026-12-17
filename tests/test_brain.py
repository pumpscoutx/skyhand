import asyncio

from skyhand.act.executor import Executor
from skyhand.act.quartz import DryRunBackend
from skyhand.brain import Brain, BrainConfig, timing_table
from skyhand.capture.ring import FrameRing
from skyhand.clock import SessionClock
from skyhand.decide.fake import FakeDecider
from skyhand.providers.fake import FakeProvider
from skyhand.safety.gate import SafetyGate
from skyhand.safety.killswitch import KillSwitch
from skyhand.types import DisplayGeometry, Frame

DISPLAY = DisplayGeometry(1, 0, 0, 1512, 982, 2.0)


def make(script, decider=None, delay=0.0, **cfg):
    clock = SessionClock()
    ring = FrameRing()
    ring.push(Frame(b"\xff\xd8jpeg", 1280, 831, clock.now(), display=DISPLAY))
    backend = DryRunBackend()
    ks = KillSwitch()
    provider = FakeProvider(script=script, chunk=5, delay_s=delay)
    decider = decider or FakeDecider({"risk": 0, "step_done": 0.9})
    brain = Brain(
        provider=provider,
        decider=decider,
        ring=ring,
        executor=Executor(backend, clock, ks),
        gate=SafetyGate(decider),
        clock=clock,
        killswitch=ks,
        config=BrainConfig(**{"max_turns": 3, **cfg}),
        printer=lambda msg: None,
    )
    return brain, provider, backend, decider


def test_commands_dispatch_while_model_is_still_streaming():
    script = "click 10 10\n" + "x" * 200 + "\ndone \"ok\"\n"
    brain, provider, backend, _ = make(script, delay=0.005)
    result = asyncio.run(brain.run("test"))
    assert result.status == "done"
    first = result.timings[0]
    # The click was dispatched long before the provider finished streaming.
    assert first.dispatched_t is not None
    assert provider.timing.done_at is not None
    assert brain.clock.from_mono(provider.timing.done_at) - first.dispatched_t > 0.1
    assert [e.kind for e in backend.posted][:3] == ["mouse_move", "mouse_down", "mouse_up"]


def test_context_carries_held_modifiers_and_confirmed_commands():
    scripts = ["hold shift\nclick 5 5\n", 'release shift\ndone "ok"\n']
    brain, provider, backend, _ = make(scripts)
    result = asyncio.run(brain.run("select things"))
    assert result.status == "done" and result.turns == 2
    second_ctx = provider.calls[1]["messages"][1].content
    assert "Held modifiers: shift" in second_ctx
    assert "click 5 5 (ok, simulated, would ask user)" in second_ctx
    assert "Mode: dry-run" in second_ctx
    assert brain.executor.held.describe() == "none"


def test_rejected_lines_feed_back_and_risky_commands_are_flagged():
    scripts = ["click 99999 1\n", 'type "pay now"\ndone "x"\n']
    decider = FakeDecider({"risk": 4})
    brain, provider, backend, _ = make(scripts, decider=decider)
    result = asyncio.run(brain.run("t"))
    ctx2 = provider.calls[1]["messages"][1].content
    assert "rejected 'click 99999 1'" in ctx2
    typed = [t for t in result.timings if t.command.startswith("type")][0]
    assert typed.extra["verdict"] == "confirm" and typed.extra["risk"] == 1.0
    assert "risk" in decider.calls[0]["questions"]


def test_live_mode_denies_unconfirmed_risky_action():
    brain, provider, backend, _ = make(['type "delete everything"\ndone "x"\n'], decider=FakeDecider({"risk": 4}))
    brain.cfg.dry_run = False
    brain.gate.live = True  # no confirm callback -> deny
    result = asyncio.run(brain.run("t"))
    assert backend.posted == []
    assert result.timings[0].extra["verdict"] == "deny"


def test_kill_switch_stops_run():
    brain, provider, backend, _ = make(["click 1 1\n" * 50], delay=0.01)

    async def go():
        async def kill():
            await asyncio.sleep(0.05)
            brain.killswitch.trigger("test")

        asyncio.create_task(kill())
        return await brain.run("t")

    result = asyncio.run(go())
    assert result.status == "stopped"
    assert len(result.timings) < 50


def test_step_done_verification_and_timing_table():
    brain, provider, backend, decider = make(['done "finished"\n'])
    result = asyncio.run(brain.run("t"))
    assert result.summary == "finished"
    assert any("step_done" in c["questions"] for c in decider.calls)
    table = timing_table(result.timings)
    assert "obs" in table and "done" in table


def test_no_commands_produces_feedback():
    brain, provider, backend, _ = make(["I think I should click.\n", 'done "ok"\n'])
    asyncio.run(brain.run("t"))
    assert "no valid command lines" in provider.calls[1]["messages"][1].content


def test_note_and_task_commands_update_store():
    brain, provider, backend, _ = make(['note "the button is blue"\ntask add "second job"\ndone "ok"\n'])
    asyncio.run(brain.run("first job"))
    titles = [t.title for t in brain.tasks.list()]
    assert titles == ["first job", "second job"]
    assert brain.tasks.notes() == ["the button is blue"]


def test_done_with_low_step_done_is_unverified_in_dry_run():
    brain, provider, backend, _ = make(['done "searched"\n'], decider=FakeDecider({"risk": 0, "step_done": 0.0}))
    result = asyncio.run(brain.run("t"))
    assert result.status == "unverified" and result.verified_p == 0.0
    assert "step_done p=0.00" in result.error and "dry-run" in result.error
    assert len(provider.calls) == 1


def clicks(backend):
    return [e for e in backend.posted if e.kind == "mouse_down"]


def test_early_step_done_ends_task_before_the_next_turn_acts():
    # The model would click again; step_done already sees the task complete.
    scripts = ["click 10 10\n", 'click 20 20\ndone "x"\n']
    decider = FakeDecider({"risk": 0, "step_done": 0.9}, delay_s=0.05)
    brain, provider, backend, _ = make(scripts, decider=decider, app_response_timeout_s=0.05)
    brain.cfg.dry_run = False
    result = asyncio.run(brain.run("t"))
    assert result.status == "done" and result.verified_p == 0.9 and result.turns == 1
    assert result.summary == "Done"  # what the user sees: no internal scores
    # The second turn streamed (overlapped) but its click was held, then dropped.
    assert len(provider.calls) == 2
    assert len(clicks(backend)) == 1
    assert [t.command for t in result.timings] == ["click 10 10"]


def test_early_step_done_below_threshold_lets_the_turn_act():
    scripts = ["click 10 10\n", 'click 20 20\ndone "x"\n']
    decider = FakeDecider({"risk": 0, "step_done": 0.6}, delay_s=0.05)
    brain, provider, backend, _ = make(scripts, decider=decider, app_response_timeout_s=0.05)
    brain.cfg.dry_run = False
    result = asyncio.run(brain.run("t"))
    assert result.status == "done" and result.turns == 2 and result.summary == "x"
    assert len(clicks(backend)) == 2


def test_early_step_done_is_off_in_dry_run_and_when_disabled():
    scripts = ["click 10 10\n", 'done "x"\n']
    for dry, thr in ((True, 0.8), (False, None)):
        brain, provider, backend, decider = make(scripts, app_response_timeout_s=0.05, early_done_threshold=thr)
        brain.cfg.dry_run = dry
        result = asyncio.run(brain.run("t"))
        assert result.turns == 2 and result.summary == "x"


def test_small_changes_never_trigger_needs_replan():
    brain, *_ = make(["done \"x\"\n"])
    f = Frame(b"", 1000, 500, 0.0)
    f.meta["changed_rect"] = []
    assert brain._small_change(f)
    f.meta["changed_rect"] = [0, 0, 50, 50]
    assert brain._small_change(f)
    f.meta["changed_rect"] = [0, 0, 400, 300]
    assert not brain._small_change(f)
    del f.meta["changed_rect"]
    assert not brain._small_change(f)


def test_needs_replan_never_cuts_two_turns_in_a_row_and_stops_after_two():
    brain, *_ = make(["done \"x\"\n"])
    brain.cfg.dry_run = False
    assert brain._should_watch_replan()
    brain._replans, brain._replanned_last = 1, True  # this turn was cut short
    assert not brain._should_watch_replan()  # so the next one always finishes
    assert brain._should_watch_replan()
    brain._replans = 2  # a screen that keeps changing: no more cuts this task
    assert not brain._should_watch_replan()


def test_a_new_window_is_never_a_small_change():
    brain, *_ = make(["done \"x\"\n"])
    base = Frame(b"", 1000, 500, 0.0)
    base.meta["windows"] = 1
    f = Frame(b"", 1000, 500, 1.0)
    f.meta.update(changed_rect=[10, 10, 40, 20], windows=1)
    assert brain._small_change(f, base)
    f.meta["windows"] = 2  # a small dialog opened
    assert not brain._small_change(f, base)
    g = Frame(b"", 1000, 560, 1.0)  # the captured area grew
    g.meta.update(changed_rect=[10, 10, 40, 20], windows=1)
    assert not brain._small_change(g, base)


def test_done_with_low_step_done_keeps_going_in_live_mode():
    scripts = ['done "too early"\n', 'done "really done"\n']
    brain, provider, backend, _ = make(scripts, decider=FakeDecider({"risk": 0, "step_done": 0.1}), max_turns=2)
    brain.cfg.dry_run = False
    result = asyncio.run(brain.run("t"))
    assert len(provider.calls) == 2
    assert "not done yet" in provider.calls[1]["messages"][1].content
    assert result.status == "unverified" and "no turns left" in result.error


def test_step_done_timeout_does_not_report_success_or_repeat_an_action():
    class TimeoutDecider(FakeDecider):
        async def decide(self, questions, **kwargs):
            if questions[0].name == "step_done":
                raise TimeoutError("offline test")
            return await super().decide(questions, **kwargs)

    brain, provider, backend, _ = make(
        'click 10 10\ndone "selected"\n', decider=TimeoutDecider({"risk": 0}),
        dry_run=False, app_response_timeout_s=0.01,
    )
    result = asyncio.run(brain.run("select the row"))
    assert result.status == "unverified" and result.verified_p is None
    assert result.summary == "selected" and "step_done" in result.error
    assert len(provider.calls) == 1 and len(clicks(backend)) == 1


def test_missing_step_done_probability_is_unverified():
    from skyhand.decide.base import Answer

    class NoProbability(FakeDecider):
        async def decide(self, questions, **kwargs):
            return [Answer("step_done", "predicate")]

    brain, *_ = make('done "ready"\n', decider=NoProbability(), dry_run=False)
    result = asyncio.run(brain.run("check the label"))
    assert result.status == "unverified" and result.verified_p is None


def test_missing_verifier_preserves_dry_run_and_explicit_opt_out():
    for options in ({"dry_run": True}, {"dry_run": False, "verify_done": False}):
        brain, *_ = make('done "ready"\n', **options)
        brain.decider = None
        result = asyncio.run(brain.run("check the label"))
        assert result.status == "done" and result.verified_p is None


def test_voice_started_task_waits_for_the_rest_of_the_sentence():
    # Started on "open notepad" while the user kept talking: the model's first
    # "done" must not end the task; the full request gets another turn.
    scripts = ['press cmd+space\ndone "opened"\n', 'type "Dear Ada"\ndone "wrote the note"\n']
    brain, provider, backend, _ = make(scripts, max_turns=4)
    brain.expect_more_speech()

    async def go():
        async def later():
            await asyncio.sleep(0.3)
            brain.task_from_partial = True
            brain.add_utterance("open notepad and write a note to Ada", final=True)

        asyncio.ensure_future(later())
        return await brain.run("open notepad")

    result = asyncio.run(go())
    assert result.status == "done" and result.summary == "wrote the note"
    assert len(provider.calls) == 2
    assert "open notepad and write a note to Ada" in provider.calls[1]["messages"][1].content


def test_voice_started_task_finishes_when_nothing_more_was_said():
    brain, provider, _, _ = make(['press cmd+space\ndone "opened"\n'])
    brain.expect_more_speech()

    async def go():
        async def later():
            await asyncio.sleep(0.2)
            brain.task_from_partial = True
            brain.add_utterance("open notepad", final=True)  # same words: nothing new

        asyncio.ensure_future(later())
        return await brain.run("open notepad")

    result = asyncio.run(go())
    assert result.status == "done" and len(provider.calls) == 1


def test_a_task_left_active_by_an_earlier_run_never_replaces_the_request():
    brain, provider, *_ = make('done "x"\n')
    brain.tasks.add("open spotify and play morning music", activate=True)  # stuck from before
    asyncio.run(brain.run("play this game"))
    assert brain.tasks.active().title == "play this game"
    context = provider.calls[0]["messages"][1].content
    assert "[active] play this game" in context and "[queued] open spotify" in context


def test_a_follow_up_joins_the_running_task_and_replans_at_once():
    brain, *_ = make('done "x"\n')
    brain.task = "open youtube"
    brain._done_summary = "opened"
    brain.follow_up("  and play some   music ")
    assert brain.task == "open youtube\nThen (added while you worked): and play some music"
    assert brain._done_summary is None and brain.interrupted.is_set()
    assert "and play some music" in brain.feedback[-1] and brain.transcript[-1] == "and play some music"


def test_done_after_a_look_is_still_checked_independently():
    """Turn 1 acts, turn 2 only looks and says done: the check still runs (a look-only done was
    how "added to cart; checkout not completed" ended tasks unchecked)."""
    asked = []

    class Counting(FakeDecider):
        async def decide(self, questions, **kwargs):
            asked.extend(q.name for q in questions)
            return await super().decide(questions, **kwargs)

    brain, provider, backend, _ = make(['click 10 10\n', 'done "opened"\n'], decider=Counting({"risk": 0, "step_done": 0.9}),
                                       dry_run=False, app_response_timeout_s=0.01, early_done_threshold=None)
    result = asyncio.run(brain.run("open it"))
    assert result.status == "done" and "step_done" in asked


def test_an_answer_with_a_value_never_on_screen_is_not_done():
    brain, *_ = make('done "the price is $15"\n', dry_run=False)
    brain.task = "tell me the price of the blue widget"
    brain._seen_text = "Blue Widget $42.50"
    brain._done_summary = "the price is $15"
    assert brain._unseen_values() == ["15"]
    brain._done_summary = "the price is $42.50"
    assert brain._unseen_values() == []


def test_after_an_action_it_looks_once_the_screen_is_still():
    """A page that keeps drawing for a moment after a click: the next look waits until it
    stops changing (not the first changed frame), and the elements are read meanwhile."""
    brain, *_ = make('done "x"\n', dry_run=False)
    reads = []

    class Elements:
        def prefetch(self):
            reads.append(brain.clock.now())

    brain.elements = Elements()
    boosts = []
    brain.ring.boost = lambda: boosts.append(1)

    async def go():
        brain._last_dispatch_t = brain.clock.now()

        async def page_draws():
            for _ in range(4):  # changes every 0.1 s for 0.4 s
                await asyncio.sleep(0.1)
                brain.ring.push(Frame(b"\xff\xd8jpeg", 1280, 831, brain.clock.now(), display=DISPLAY, changed=True))

        drawing = asyncio.create_task(page_draws())
        t0 = brain.clock.now()
        await brain._settle()
        waited = brain.clock.now() - t0
        await drawing
        return waited, brain.ring.last_changed_t - t0

    waited, last_change = asyncio.run(go())
    assert waited >= last_change + 0.15  # looked after it went still
    assert waited < 1.2
    assert reads and boosts


def test_a_check_that_keeps_disagreeing_stops_instead_of_redoing_the_task():
    """The model keeps saying done and the check keeps saying no: after a few rounds it stops
    (honestly unverified) rather than spending every turn left redoing the task."""
    from skyhand.brain.loop import MAX_DONE_REJECTIONS

    scripts = ['click 10 10\ndone "x"\n'] * 10
    brain, provider, backend, decider = make(scripts, decider=FakeDecider({"risk": 0, "step_done": 0.1}),
                                             max_turns=10, dry_run=False, app_response_timeout_s=0.01)
    result = asyncio.run(brain.run("t"))
    assert result.status == "unverified" and "disagreed" in result.error
    assert len(provider.calls) == MAX_DONE_REJECTIONS
    # One look per done: the next turn does not judge the same screen again.
    assert sum(c["questions"] == ["step_done"] for c in decider.calls) == MAX_DONE_REJECTIONS


def test_the_done_check_knows_what_was_done_along_the_way():
    brain, provider, backend, decider = make('type "site/index.html\\n"\nclick 10 10\ndone "on pricing"\n',
                                             decider=FakeDecider({"risk": 0, "step_done": 0.9}),
                                             dry_run=False, app_response_timeout_s=0.01)
    result = asyncio.run(brain.run("open index.html and go to pricing"))
    assert result.status == "done"
    text = [c["text"] for c in decider.calls if c["questions"] == ["step_done"]][-1]
    assert 'type "site/index.html\\n"' in text and "click 10 10" in text


def test_a_wait_is_over_at_once_when_the_page_already_loaded():
    """type an address + Enter, then wait 1500: the page loaded while the reply was still
    being written, so the wait ends at once instead of sleeping 1.5 s."""
    brain, *_ = make('done "x"\n', dry_run=False)

    async def go():
        brain._last_dispatch_t = brain.clock.now()
        await asyncio.sleep(0.05)
        brain.ring.push(Frame(b"\xff\xd8jpeg", 1280, 831, brain.clock.now(), display=DISPLAY, changed=True))
        await asyncio.sleep(0.4)  # the page has been still since
        return await brain._smart_wait(1.5)

    assert asyncio.run(go()) < 0.1


def test_a_wait_with_no_reaction_yet_still_waits():
    brain, *_ = make('done "x"\n', dry_run=False)

    async def go():
        brain._last_dispatch_t = brain.clock.now()
        return await brain._smart_wait(0.4)

    assert asyncio.run(go()) >= 0.39


def test_the_early_check_knows_an_answer_was_not_said_yet():
    """The early check is told what was said (a task that asks to be told something needs it said)."""
    brain, provider, backend, decider = make(['click 10 10\n', 'say "8123"\ndone "8123"\n'],
                                             decider=FakeDecider({"risk": 0, "step_done": 0.1}),
                                             dry_run=False, app_response_timeout_s=0.01)
    asyncio.run(brain.run("open the settings page"))
    early = [c["text"] for c in decider.calls if c["questions"] == ["step_done"] and "said so far" in c["text"]]
    assert early and "said so far: nothing yet" in early[0]


def test_a_done_that_says_work_is_left_is_not_done():
    scripts = ['click 10 10\ndone "Opened Configuration; still need to read the port"\n', 'say "8123"\ndone "The port is 8123"\n']
    brain, provider, backend, decider = make(scripts, decider=FakeDecider({"risk": 0, "step_done": 0.9}),
                                             max_turns=3, dry_run=False, app_response_timeout_s=0.01)
    result = asyncio.run(brain.run("open the docs and tell me the default port"))
    assert len(provider.calls) == 2
    assert "summary says part of the task is left" in provider.calls[1]["messages"][1].content
    assert result.status == "done" and result.summary == "The port is 8123"


def test_a_question_is_not_ended_early_by_the_screen():
    """'Tell me the price': the early check would end it with a bare Done, so it doesn't run."""
    brain, provider, backend, decider = make(['click 10 10\n', 'say "$42.50"\ndone "$42.50"\n'],
                                             decider=FakeDecider({"risk": 0, "step_done": 0.95}),
                                             max_turns=3, dry_run=False, app_response_timeout_s=0.01)
    result = asyncio.run(brain.run("search for blue widget and tell me its price"))
    assert result.summary == "$42.50" and len(provider.calls) == 2


def test_changes_are_reported_only_from_an_element_list_read_after_the_action():
    from types import SimpleNamespace as NS

    brain, *_ = make('done "x"\n')
    t0 = NS(frame_seq=1, elements={1: {"role": "AXButton", "title": "Cart (0)"}})
    brain._report_changes(t0, NS(seq=1))
    brain._acted_since_look = True
    stale = NS(frame_seq=1, elements={1: {"role": "AXButton", "title": "Cart (0)"}})
    brain._report_changes(stale, NS(seq=2))  # read before the click's effect: says nothing
    assert not brain.feedback
    fresh = NS(frame_seq=2, elements={1: {"role": "AXButton", "title": "Cart (1)"}})
    brain._report_changes(fresh, NS(seq=2))
    assert "Cart (1)" in brain.feedback[-1] and "Don't repeat" in brain.feedback[-1]
