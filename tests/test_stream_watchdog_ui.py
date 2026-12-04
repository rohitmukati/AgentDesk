"""The "no progress" timer of the chat stream.

It used to be a fixed 90 seconds from the start of the answer until the first text token. An agent that works with tools
(creates files, runs a sandbox command, waits for the user's Allow on a GitHub card) says nothing for longer than that, so
the page aborted the run: "The chat model did not return its first response token within 90 seconds", and the approval card
that appeared afterwards did nothing. The timer now pauses while a tool runs or a card waits, restarts on every event and
only then counts silence (150 s).

The real functions are cut out of app.js and run in Node with fake timers.
"""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
APP_JS = (ROOT / "app" / "static" / "js" / "app.js").read_text(encoding="utf-8")
NODE = shutil.which("node")


def _block() -> str:
    match = re.search(r"// ---- chat watchdog \(begin\)\n(.*?)// ---- chat watchdog \(end\)", APP_JS, re.S)
    assert match, "chat watchdog block not found"
    return match.group(1)


def run_node(scenario: str) -> dict:
    script = """
const block = %s;
const timers = new Map(); let nextId = 1; const armed = [];
const windowStub = { clearTimeout: (id) => { timers.delete(id); } };
function armRequestWatchdog(view, key, ms, flag) {
  if (view[key]) windowStub.clearTimeout(view[key]);
  const id = nextId++; timers.set(id, ms); view[key] = id; armed.push({ ms, flag });
}
const api = new Function("armRequestWatchdog", "window", block + "; return { syncChatWatchdog, chatWatchdogPaused, CHAT_SILENCE_MS };")(armRequestWatchdog, windowStub);
const card = (phase) => ({ phase });
const item = (state) => ({ element: { dataset: { state } } });
const newView = (extra = {}) => ({ currentRoute: "chat", firstTokenSeen: false, toolCards: new Map(), activityItems: new Map(), chatOutputTimeoutId: null, ...extra });
const out = {};
%s
console.log(JSON.stringify(out));
""" % (json.dumps(_block()), scenario)
    result = subprocess.run([NODE, "-e", script], capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


# ── the page ──────────────────────────────────────────────────────────────────────────────────────────────────
def test_the_old_fixed_90_second_timer_is_gone_and_the_message_is_honest():
    assert "armRequestWatchdog(view, \"chatOutputTimeoutId\", 90_000" not in APP_JS
    assert "first response token within 90 seconds" not in APP_JS
    assert "no progress for 150 seconds" in APP_JS


def test_every_kind_of_progress_restarts_the_timer_and_the_first_token_ends_it():
    handlers = APP_JS.split("const handlers = {", 1)[1].split("armRequestWatchdog(view, \"streamStartupTimeoutId\"", 1)[0]
    for name in ("status", "activity", "route"):
        part = re.search(r"\n      %s: \(data\) => \{(.*?)\n      \w+: " % name, handlers, re.S).group(1)
        assert "syncChatWatchdog(view)" in part, name
    token = re.search(r"\n      token: \(data\) => \{(.*?)\n      \w+: ", handlers, re.S).group(1)
    assert "view.firstTokenSeen = true" in token and "clearTimeout(view.chatOutputTimeoutId)" in token


# ── behaviour (Node) ─────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_silence_is_counted_when_nothing_is_going_on():
    out = run_node("""
const v = newView(); api.syncChatWatchdog(v);
out.armed = armed.map(a => a.ms); out.hasTimer = v.chatOutputTimeoutId !== null; out.limit = api.CHAT_SILENCE_MS;""")
    assert out["armed"] == [150000] and out["hasTimer"] and out["limit"] == 150000


@pytest.mark.skipif(NODE is None, reason="node is not installed")
@pytest.mark.parametrize("phase", ["running", "waiting"])
def test_a_running_tool_or_a_card_waiting_for_the_user_pauses_the_timer(phase):
    out = run_node(f"""
const v = newView(); api.syncChatWatchdog(v);           // armed
v.toolCards.set("1", card("{phase}")); api.syncChatWatchdog(v);
out.paused = api.chatWatchdogPaused(v); out.timer = v.chatOutputTimeoutId; out.armedCount = armed.length;""")
    assert out["paused"] and out["timer"] is None and out["armedCount"] == 1


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_a_running_activity_step_pauses_the_timer_too():
    out = run_node("""
const v = newView(); v.activityItems.set("rate-limit-wait", item("started")); api.syncChatWatchdog(v);
out.paused = api.chatWatchdogPaused(v); out.timer = v.chatOutputTimeoutId;""")
    assert out["paused"] and out["timer"] is None


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_when_the_tool_finishes_the_clock_starts_again_from_zero():
    out = run_node("""
const v = newView(); v.toolCards.set("1", card("waiting")); api.syncChatWatchdog(v);
const pausedTimer = v.chatOutputTimeoutId;
v.toolCards.get("1").phase = "running"; api.syncChatWatchdog(v);      // approved, now running: still paused
const stillPaused = v.chatOutputTimeoutId;
v.toolCards.get("1").phase = "done"; api.syncChatWatchdog(v);          // finished: counting again
out.pausedTimer = pausedTimer; out.stillPaused = stillPaused; out.after = v.chatOutputTimeoutId !== null; out.armed = armed.map(a => a.ms);
v.activityItems.set("x", item("completed")); api.syncChatWatchdog(v); out.armedAgain = armed.length;""")
    assert out["pausedTimer"] is None and out["stillPaused"] is None and out["after"] and out["armed"] == [150000]
    assert out["armedAgain"] == 2                     # each event restarts the clock


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_a_denied_or_failed_tool_does_not_keep_the_timer_paused():
    out = run_node("""
const v = newView(); v.toolCards.set("1", card("denied")); v.toolCards.set("2", card("failed")); api.syncChatWatchdog(v);
out.paused = api.chatWatchdogPaused(v); out.timer = v.chatOutputTimeoutId !== null;""")
    assert out["paused"] is False and out["timer"] is True


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_nothing_is_armed_after_the_first_token_or_for_deep_research():
    out = run_node("""
const a = newView({ firstTokenSeen: true }); api.syncChatWatchdog(a);
const b = newView({ currentRoute: "research" }); api.syncChatWatchdog(b);
const c = newView({ currentRoute: "" }); api.syncChatWatchdog(c);
out.armed = armed.length; api.syncChatWatchdog(null); out.nullOk = true;""")
    assert out["armed"] == 0 and out["nullOk"]
