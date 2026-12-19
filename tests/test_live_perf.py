"""Live latency profile reads config and env."""
from skyhand.config import Config
from skyhand.live.perf import HYPER_PERF, live_perf


def test_hyper_is_default():
    p = live_perf(Config())
    assert p.quiet_done_s == HYPER_PERF.quiet_done_s
    assert p.quiet_done_s < 1.0
    assert p.live_capture_fps >= 9.0
    assert p.verify_ax_click_s == 0.0


def test_balanced_when_turbo_off():
    p = live_perf(Config(live_turbo=False))
    assert p.quiet_done_s > HYPER_PERF.quiet_done_s
    assert p.drive_quiet_s > HYPER_PERF.drive_quiet_s


def test_perf_env_override(monkeypatch):
    monkeypatch.setenv("SKYHAND_LIVE_QUIET_S", "1.1")
    p = live_perf(Config())
    assert p.quiet_done_s == 1.1