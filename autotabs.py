#!/usr/bin/env python3
"""
autotabs — Smart tab management for AI-heavy terminal workflows.

Monitors all iTerm2 tabs, detects which ones have AI agents waiting for
human input, and surfaces them via color-coded badges + optional auto-reorder.

Priority tiers (highest → lowest):
  INPUT   — Agent is blocked waiting for your response (red)
  ACTIVE  — Agent is working, output streaming (blue)
  READY   — Claude prompt open, waiting for next command (green)
  IDLE    — Plain shell prompt, nothing running (gray)

Install:  ./install.sh
Requires: iTerm2 > Settings > General > Magic > Enable Python API
"""

import iterm2
import asyncio
import re
import time

# ━━ Config ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

POLL_INTERVAL = 1.5        # seconds between scans
ACTIVITY_TIMEOUT = 3.0     # seconds of no screen change → not "active"
AUTO_REORDER = False        # set True after you trust the UX
REORDER_COOLDOWN = 3.0     # min seconds between tab reorders
PROTECT_FOCUSED = True     # never reposition the tab you're looking at
NOTIFY_ON_INPUT = True     # macOS notification when a tab flips to INPUT

# ━━ Priority tiers ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

class P:
    INPUT  = 0   # agent blocked on human
    ACTIVE = 1   # output streaming
    READY  = 2   # claude prompt, awaiting command
    IDLE   = 3   # shell prompt
    UNK    = 4

BADGES = {
    P.INPUT:  "\u26a0 INPUT",     # ⚠ INPUT
    P.ACTIVE: "\u26a1 ACTIVE",    # ⚡ ACTIVE
    P.READY:  "\u25cf READY",     # ● READY
    P.IDLE:   "\u25cb IDLE",      # ○ IDLE
    P.UNK:    "",
}

COLORS = {
    P.INPUT:  (255, 59, 48),      # red
    P.ACTIVE: (10, 132, 255),     # blue
    P.READY:  (48, 209, 88),      # green
    P.IDLE:   (142, 142, 147),    # gray
    P.UNK:    (142, 142, 147),
}

# ━━ Detection patterns ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

# Highest priority — agent is blocked and needs you NOW
INPUT_PATTERNS = [
    # Claude Code permission prompts
    r"Allow\s+Deny",
    r"Allow once",
    r"Allow always",
    # Generic confirmation prompts
    r"\(Y/n\)",
    r"\(y/N\)",
    r"Press Enter to continue",
    r"Do you want to proceed",
    r"Continue\?",
    # Claude Code question / AskUserQuestion
    r"^[\s]*\? ",
    # Bash interactive prompts
    r"password[:\s]*$",
    r"passphrase[:\s]*$",
]

# Claude Code prompt — waiting for your next command (not blocked, just ready)
CLAUDE_PROMPT_PATTERNS = [
    r"^[\s]*[❯>][\s]*$",          # bare prompt line
    r"╭─",                         # prompt box top border
]

# Plain shell — nothing interesting happening
SHELL_PATTERNS = [
    r"[$%#]\s*$",                  # bash/zsh prompt
]

# ━━ Per-session state ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

class SState:
    __slots__ = ("priority", "prev_hash", "last_change", "last_badge",
                 "was_input")

    def __init__(self):
        self.priority = P.UNK
        self.prev_hash = None
        self.last_change = time.time()
        self.last_badge = None
        self.was_input = False   # for notification edge-detection


# ━━ Helpers ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

async def screen_tail(session, n=8):
    """Read the last n lines of visible terminal content."""
    try:
        buf = await session.async_get_screen_contents()
        total = buf.number_of_lines
        lines = []
        for i in range(max(0, total - n), total):
            lines.append(buf.line(i).string)
        cursor_y = buf.cursor_coord.y
        cursor_at_bottom = cursor_y >= total - 2
        return "\n".join(lines), hash(tuple(lines)), cursor_at_bottom
    except Exception:
        return "", 0, False


def _match_any(text, patterns):
    return any(re.search(p, text, re.MULTILINE | re.IGNORECASE)
               for p in patterns)


def classify(text, h, cursor_at_bottom, st):
    """Return a priority tier for this session."""
    now = time.time()

    changed = h != st.prev_hash
    if changed:
        st.last_change = now
    st.prev_hash = h

    # 1. Needs human input?
    if _match_any(text, INPUT_PATTERNS):
        return P.INPUT

    # 2. Screen actively changing → agent is working
    if changed or (now - st.last_change) < ACTIVITY_TIMEOUT:
        return P.ACTIVE

    # 3. Claude prompt (cursor at bottom + prompt pattern)
    if cursor_at_bottom and _match_any(text, CLAUDE_PROMPT_PATTERNS):
        return P.READY

    # 4. Shell prompt
    if cursor_at_bottom and _match_any(text, SHELL_PATTERNS):
        return P.IDLE

    return P.UNK


async def set_visuals(session, priority, st):
    """Update badge and tab color if state changed."""
    badge = BADGES[priority]
    if badge == st.last_badge:
        return

    try:
        await session.async_set_badge_format(badge)
    except Exception:
        pass

    try:
        r, g, b = COLORS[priority]
        prof = iterm2.LocalWriteOnlyProfile()
        prof.set_tab_color(iterm2.Color(r, g, b))
        prof.set_use_tab_color(True)
        await session.async_set_profile_properties(prof)
    except Exception:
        pass

    st.last_badge = badge


async def maybe_notify(connection, session, priority, st):
    """Fire a macOS notification on INPUT edge (not→INPUT)."""
    if not NOTIFY_ON_INPUT:
        return
    entering_input = priority == P.INPUT and not st.was_input
    st.was_input = (priority == P.INPUT)
    if not entering_input:
        return
    try:
        title = await session.async_get_variable("terminalIconName") or "Tab"
        # iTerm2 Python API doesn't have a direct notify, but we can use
        # the built-in alert or fall back to osascript via a variable.
        # Simplest cross-version approach: post via session name.
        await session.async_set_variable(
            "user.autotabs_alert",
            f"Agent needs input: {title}"
        )
    except Exception:
        pass


# ━━ RPC: toggle auto-reorder from keyboard shortcut ━━━━━━━━━━━━━━━━━

_auto_reorder_state = {"enabled": AUTO_REORDER}


# ━━ Main loop ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

async def main(connection):
    app = await iterm2.async_get_app(connection)
    states = {}            # session_id → SState
    last_reorder = 0.0

    # Register an RPC so you can bind a key to toggle auto-reorder.
    @iterm2.RPC
    async def autotabs_toggle_reorder():
        _auto_reorder_state["enabled"] = not _auto_reorder_state["enabled"]
        label = "ON" if _auto_reorder_state["enabled"] else "OFF"
        # Flash the current session badge briefly
        try:
            s = app.current_terminal_window.current_tab.current_session
            await s.async_set_badge_format(f"Auto-sort: {label}")
            await asyncio.sleep(1.5)
            sid = s.session_id
            if sid in states:
                await s.async_set_badge_format(BADGES[states[sid].priority])
        except Exception:
            pass

    await autotabs_toggle_reorder.async_register(connection)

    while True:
        try:
            # Scan ALL windows, not just the focused one
            all_tabs_by_window = {}

            for window in app.windows:
                tab_scores = []

                for tab in window.tabs:
                    session = tab.current_session
                    if not session:
                        continue

                    sid = session.session_id
                    if sid not in states:
                        states[sid] = SState()
                    st = states[sid]

                    text, h, cursor_bottom = await screen_tail(session)
                    priority = classify(text, h, cursor_bottom, st)
                    st.priority = priority

                    await set_visuals(session, priority, st)
                    await maybe_notify(connection, session, priority, st)

                    tab_scores.append((priority, -st.last_change, tab))

                all_tabs_by_window[window.window_id] = (window, tab_scores)

            # Auto-reorder within each window
            if _auto_reorder_state["enabled"]:
                now = time.time()
                if now - last_reorder >= REORDER_COOLDOWN:
                    for wid, (window, tab_scores) in all_tabs_by_window.items():
                        if not tab_scores:
                            continue

                        focused_tab = window.current_tab
                        sorted_tabs = sorted(tab_scores, key=lambda x: (x[0], x[1]))
                        new_order = [t[2] for t in sorted_tabs]

                        if PROTECT_FOCUSED and focused_tab in new_order:
                            old_order = list(window.tabs)
                            if focused_tab in old_order:
                                idx = old_order.index(focused_tab)
                                new_order.remove(focused_tab)
                                new_order.insert(
                                    min(idx, len(new_order)), focused_tab
                                )

                        if new_order != list(window.tabs):
                            try:
                                await window.async_set_tabs(new_order)
                            except Exception:
                                pass

                    last_reorder = now

            # Prune dead sessions
            live = set()
            for w in app.windows:
                for t in w.tabs:
                    for s in t.sessions:
                        live.add(s.session_id)
            states = {k: v for k, v in states.items() if k in live}

        except Exception:
            pass

        await asyncio.sleep(POLL_INTERVAL)


iterm2.run_forever(main)
