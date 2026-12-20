"""Live-mode latency profile. Default is Hyper (maximum speed, live_turbo=true).

Set `live_turbo = false` in config for Balanced (slower, more margin on quiet timing and clicks).
Env overrides: SKYHAND_LIVE_* (see live_perf).
"""
from __future__ import annotations

import os
from dataclasses import dataclass, replace
from typing import Any


@dataclass(frozen=True)
class LivePerf:
    elements_cache_s: float = 0.95
    ax_strict_wait_s: float = 0.16
    click_wait_strict_s: float = 0.20
    click_wait_loose_s: float = 0.34
    tool_find_wait_s: float = 0.24
    grounder_crop_timeout_s: float = 0.95
    busy_hold_s: float = 1.05
    idle_gap_s: float = 0.62
    frame_busy_s: float = 0.065
    live_capture_fps: float = 10.0
    screen_cache_s: float = 9.0
    quiet_done_s: float = 0.68
    continuous_quiet_min_s: float = 0.95
    driving_quiet_extra_s: float = 1.35
    drive_poll_s: float = 0.04
    drive_quiet_s: float = 0.34
    drive_after_instruction_s: float = 0.78
    stable_words_s: float = 0.14
    reflex_slot_s: float = 0.07
    change_wait_s: float = 0.08
    click_change_wait_s: float = 0.9  # ends at the first change; "nothing happened", said too early, costs a whole turn
    change_poll_s: float = 0.012
    verify_click_sleep_s: float = 0.0  # legacy; use ax/grounder split below
    verify_ax_click_s: float = 0.0
    verify_grounder_click_s: float = 0.018
    dismiss_settle_s: float = 0.035
    scroll_settle_s: float = 0.07
    pointer_settle_s: float = 0.0
    still_give_up_s: float = 0.20
    ax_find_poll_s: float = 0.025


# Default for everyone: Hyper (live_turbo=true).
HYPER_PERF = LivePerf()

# Older name used in tests and docs.
TURBO_PERF = HYPER_PERF

# `live_turbo = false` in ~/.skyhand config or Settings.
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
    change_wait_s=0.16,
    click_change_wait_s=1.2,
    change_poll_s=0.03,
    verify_click_sleep_s=0.03,
    verify_ax_click_s=0.022,
    verify_grounder_click_s=0.03,
    dismiss_settle_s=0.10,
    scroll_settle_s=0.16,
    pointer_settle_s=0.05,
    still_give_up_s=0.32,
    ax_find_poll_s=0.05,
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
        click_change_wait_s=_f("SKYHAND_LIVE_CLICK_CHANGE_WAIT_S", p.click_change_wait_s),
        change_poll_s=_f("SKYHAND_LIVE_CHANGE_POLL_S", p.change_poll_s),
        verify_click_sleep_s=_f("SKYHAND_LIVE_VERIFY_CLICK_S", p.verify_click_sleep_s),
        verify_ax_click_s=_f("SKYHAND_LIVE_VERIFY_AX_CLICK_S", p.verify_ax_click_s),
        verify_grounder_click_s=_f("SKYHAND_LIVE_VERIFY_GROUNDER_CLICK_S", p.verify_grounder_click_s),
        dismiss_settle_s=_f("SKYHAND_LIVE_DISMISS_SETTLE_S", p.dismiss_settle_s),
        scroll_settle_s=_f("SKYHAND_LIVE_SCROLL_SETTLE_S", p.scroll_settle_s),
        pointer_settle_s=_f("SKYHAND_LIVE_POINTER_SETTLE_S", p.pointer_settle_s),
        still_give_up_s=_f("SKYHAND_LIVE_STILL_GIVE_UP_S", p.still_give_up_s),
        ax_find_poll_s=_f("SKYHAND_LIVE_AX_FIND_POLL_S", p.ax_find_poll_s),
    )


def _as_float(value: Any, default: float) -> float:
    if isinstance(value, bool):
        return float(value)
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return float(str(value))
    except (TypeError, ValueError):
        return float(default)


def live_perf(cfg: Any | None = None) -> LivePerf:
    turbo = getattr(cfg, "live_turbo", True) if cfg is not None else True
    base = HYPER_PERF if turbo else BALANCED_PERF
    if cfg is not None:
        base = replace(
            base,
            live_capture_fps=_as_float(getattr(cfg, "live_fps", base.live_capture_fps), base.live_capture_fps),
        )
    return _env_overlay(base)