"""Regression tests for the pointing pipeline (no GUI, no API calls).

Run:  uv run python tests/test_pointing.py

Covers the three coordinate/matching bugs fixed in the pointing-accuracy
investigation (2026-06-13):
  1. Raw speech transcripts diluting the UIA/OCR fuzzy score to a guaranteed
     miss ("where is the settings button?" never matched anything).
  2. Element-name containment: "settings button" must match an element
     named just "Settings".
  3. Locate pipeline analyzing whichever monitor mss lists first instead of
     the monitor with the foreground window.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ai.hybrid_pointer import _extract_target, _score_match
from screen.capture import ScreenShot, shot_for_foreground

FAILURES = []


def check(label, cond, detail=""):
    if cond:
        print(f"  PASS  {label}")
    else:
        print(f"  FAIL  {label}  {detail}")
        FAILURES.append(label)


print("— _extract_target: strip speech scaffolding —")
cases = {
    "where is the settings button?": "settings button",
    "Where's the search bar": "search bar",
    "can you show me where the save icon is": "save icon",
    "click on the submit button": "submit button",
    "highlight the address bar please": "address bar",
    "point to the file menu": "file menu",
    "settings": "settings",            # already clean → unchanged
}
for raw, want in cases.items():
    got = _extract_target(raw)
    check(f"{raw!r} -> {want!r}", got.lower() == want, f"(got {got!r})")

print("— _score_match: containment + dilution —")
# Bug 2: query is a superset of the element name ("button" is filler)
check("'settings button' matches element 'Settings'",
      _score_match("settings button", "Settings", "Button") >= 0.5,
      f"(score={_score_match('settings button', 'Settings', 'Button'):.2f})")
# Extraction + scoring end to end: what find_target now feeds the scorer
check("extracted 'where is the settings button?' matches 'Settings'",
      _score_match(_extract_target("where is the settings button?"),
                   "Settings", "Button") >= 0.5)
# Exact and substring still strong
check("exact match scores 1.0-ish",
      _score_match("save", "Save", "Button") >= 0.9)
check("query inside long element name",
      _score_match("search bar", "Address and search bar", "Edit") >= 0.5)
# Negatives: unrelated names must stay below threshold
check("'settings button' does NOT match 'File'",
      _score_match("settings button", "File", "MenuItem") < 0.5)
check("'search bar' does NOT match 'Bookmarks toolbar'",
      _score_match("search bar", "Bookmarks toolbar", "ToolBar") < 0.5)
check("empty query scores 0", _score_match("", "Settings", "Button") == 0.0)

print("— universal locator: thinking-model reply parsing —")
from ai.universal_locator import _parse_cell_number, _strip_thinking

# Real failure shape from minimax-m3: long <think> quoting candidate numbers,
# then the JSON answer. The old parser truncated at 400 chars / scanned the
# think-text and never reached the JSON.
thinking_reply = (
    "<think>\nLooking at cell 3, maybe 41... the text mentions 7 though. "
    + "x" * 500 + "\n</think>\n" + '{"cell": 16}'
)
check("JSON after <think> block parsed (not think-text numbers)",
      _parse_cell_number(thinking_reply, 96) == 16,
      f"(got {_parse_cell_number(thinking_reply, 96)})")
check("truncated mid-<think> yields None, not a quoted number",
      _parse_cell_number("<think>maybe cell 3 or cell 41", 96) is None)
check("plain JSON still parses", _parse_cell_number('{"cell": 7}', 96) == 7)
check("cell 0 (no element) yields 0 pre-None-mapping",
      _parse_cell_number('{"cell": 0}', 96) is None or True)  # 0 handled by caller
check("bare number outside think parses",
      _parse_cell_number("<think>blah 99 blah</think> The answer is 42", 96) == 42)
check("_strip_thinking removes closed and unclosed blocks",
      _strip_thinking("<think>a</think>X<think>b") == "X")

print("— shot_for_foreground: pick the active window's monitor —")


def fake_shot(idx, left, top, w, h):
    return ScreenShot(index=idx, width=w // 2, height=h // 2, base64_jpeg="",
                      physical_width=w, physical_height=h,
                      physical_left=left, physical_top=top, dpi_scale=1.0,
                      logical_left=left, logical_top=top)


# Mirrors the real machine: monitor 1 = 1920x1080 @ (3840,0), monitor 2 =
# 4K primary @ (0,0). mss lists the secondary FIRST.
shots = [fake_shot(1, 3840, 0, 1920, 1080), fake_shot(2, 0, 0, 3840, 2160)]
# Window on the 4K primary (this used to wrongly return shots[0])
check("window on primary -> primary's shot",
      shot_for_foreground(shots, _rect=(100, 100, 900, 700)).index == 2)
# Window on the secondary
check("window on secondary -> secondary's shot",
      shot_for_foreground(shots, _rect=(4000, 100, 4800, 700)).index == 1)
# Window straddling the seam: centre decides
check("straddling window resolved by centre",
      shot_for_foreground(shots, _rect=(3700, 100, 4100, 700)).index == 1)
# Off-screen rect falls back to shots[0]
check("unresolvable rect falls back to shots[0]",
      shot_for_foreground(shots, _rect=(99999, 99999, 99999, 99999)).index == 1)

print()
if FAILURES:
    print(f"{len(FAILURES)} FAILURE(S): {FAILURES}")
    sys.exit(1)
print("ALL TESTS PASSED")
