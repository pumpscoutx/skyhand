"""Live-mode latency profile. Default is Turbo (maximum local speed).

Set `live_turbo = false` in config for Balanced (slower, slightly safer on tiny text / quiet timing).
Env overrides: SKYHAND_LIVE_* (see live_perf).
"""
from __future__ import annotations

import os
from dataclasses import dataclass, replace
from typing import Any


@dataclass(frozen=True)
class LivePerf:
    elements_cache_s: float = 0.85
    ax_strict_wait_s: float = 0.24
    click_wait_strict_s: float = 0.30
    click_wait_loose_s: float = 0.48
    tool_find_wait_s: float = 0.36
    grounder_crop_timeout_s: float = 1.6
    busy_hold_s: float = 1.6
    idle_gap_s: float = 0.95
    frame_busy_s: float = 0.10
    live_capture_fps: float = 8.0
    screen_cache_s: float = 8.0
    quiet_done_s: float = 1.22
    continuous_quiet_min_s: float = 1.75
    driving_quiet_extra_s: float = 2.4
    drive_poll_s: float = 0.08
    drive_quiet_s: float = 0.65
    drive_after_instruction_s: float = 1.55
    stable_words_s: float = 0.22
    reflex_slot_s: float = 0.12
    change_wait_s: float = 0.045
    verify_click_sleep_s: float = 0.032
    dismiss_settle_s: float = 0.05
    scroll_settle_s: float = 0.12
    pointer_settle_s: float = 0.16


# Default for everyone: Turbo.
TURBO_PERF = LivePerf()

# Optional: `live_turbo = false` in ~/.skyhand config.
BALANCED_PERF = LivePerf(
    elements_cache_s=0.55,
    ax_strict_wait_s=0.38,
    click_wait_strict_s=0.44,
    click_wait_loose_s=0.62,
    tool_find_wait_s=0.52,
    grounder_crop_timeout_s=2.8,
    busy_hold_s=2.8,
    idle_gap_s=1.45,
    frame_busy_s=0.18,
    live_capture_fps=5.0,
    screen_cache_s=5.0,
    quiet_done_s=1.9,
    continuous_quiet_min_s=2.6,
    driving_quiet_extra_s=3.6,
    drive_poll_s=0.18,
    drive_quiet_s=1.05,
    drive_after_instruction_s=2.4,
    stable_words_s=0.34,
    reflex_slot_s=0.22,
    change_wait_s=0.09,
    verify_click_sleep_s=0.03,
    dismiss_settle_s=0.10,
    scroll_settle_s=0.16,
    pointer_settle_s=0.22,
)


def _f(env_key: str, value: float) -> float:
    raw = os.environ.get(env_key)
    if raw is None or raw == "":
        return value
    try:
        return float(raw)
    except ValueError:
        return value


def _env_overlay(p: LivePerf) -> LivePerf:
    return LivePerf(
        elements_cache_s=_f("SKYHAND_LIVE_ELEMENTS_CACHE_S", p.elements_cache_s),
        ax_strict_wait_s=_f("SKYHAND_LIVE_AX_WAIT_S", p.ax_strict_wait_s),
        click_wait_strict_s=_f("SKYHAND_LIVE_CLICK_WAIT_S", p.click_wait_strict_s),
        click_wait_loose_s=_f("SKYHAND_LIVE_CLICK_WAIT_LOOSE_S", p.click_wait_loose_s),
        tool_find_wait_s=_f("SKYHAND_LIVE_FIND_WAIT_S", p.tool_find_wait_s),
        grounder_crop_timeout_s=_f("SKYHAND_LIVE_GROUNDER_CROP_S", p.grounder_crop_timeout_s),
        busy_hold_s=_f("SKYHAND_LIVE_BUSY_HOLD_S", p.busy_hold_s),
        idle_gap_s=_f("SKYHAND_LIVE_IDLE_GAP_S", p.idle_gap_s),
        frame_busy_s=_f("SKYHAND_LIVE_FRAME_BUSY_S", p.frame_busy_s),
        live_capture_fps=_f("SKYHAND_LIVE_FPS", p.live_capture_fps),
        screen_cache_s=_f("SKYHAND_LIVE_SCREEN_CACHE_S", p.screen_cache_s),
        quiet_done_s=_f("SKYHAND_LIVE_QUIET_S", p.quiet_done_s),
        continuous_quiet_min_s=_f("SKYHAND_LIVE_CONTINUOUS_QUIET_S", p.continuous_quiet_min_s),
        driving_quiet_extra_s=_f("SKYHAND_LIVE_DRIVING_QUIET_S", p.driving_quiet_extra_s),
        drive_poll_s=_f("SKYHAND_LIVE_DRIVE_POLL_S", p.drive_poll_s),
        drive_quiet_s=_f("SKYHAND_LIVE_DRIVE_QUIET_S", p.drive_quiet_s),
        drive_after_instruction_s=_f("SKYHAND_LIVE_DRIVE_AFTER_S", p.drive_after_instruction_s),
        stable_words_s=_f("SKYHAND_LIVE_STABLE_S", p.stable_words_s),
        reflex_slot_s=_f("SKYHAND_LIVE_REFLEX_SLOT_S", p.reflex_slot_s),
        change_wait_s=_f("SKYHAND_LIVE_CHANGE_WAIT_S", p.change_wait_s),
        verify_click_sleep_s=_f("SKYHAND_LIVE_VERIFY_CLICK_S", p.verify_click_sleep_s),
        dismiss_settle_s=_f("SKYHAND_LIVE_DISMISS_SETTLE_S", p.dismiss_settle_s),
        scroll_settle_s=_f("SKYHAND_LIVE_SCROLL_SETTLE_S", p.scroll_settle_s),
        pointer_settle_s=_f("SKYHAND_LIVE_POINTER_SETTLE_S", p.pointer_settle_s),
    )


def live_perf(cfg: Any | None = None) -> LivePerf:
    turbo = getattr(cfg, "live_turbo", True) if cfg is not None else True
    if turbo:
        base = TURBO_PERF
        if cfg is not None:
            base = replace(
                base,
                live_capture_fps=float(getattr(cfg, "live_fps", base.live_capture_fps)),
            )
    else:
        base = BALANCED_PERF
        if cfg is not None:
            base = replace(
                base,
                live_capture_fps=float(getattr(cfg, "live_fps", base.live_capture_fps)),
            )
    return _env_overlay(base)