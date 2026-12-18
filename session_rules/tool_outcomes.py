"""Stored tool-result shapes that say a call did not finish: an interrupt marker the executor wrote into
the output, a cancellation the executor synthesized, or an effect the executor recorded as unknown.

Standard library only.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from typing import Any

# Every executor ends the killed run's ``output`` with a bracketed marker line: "[Command
# interrupted]" (terminal_backends/, exit 130), "[Command interrupted - Modal ...]"
# (managed_modal.py, exit 130), "[execution interrupted ...]" (code_execution_tool.py, exit -1).
_INTERRUPT_MARKER_LINE = re.compile(r"^\[(?:command|execution) interrupted\b[^\n]*\]\s*$", re.IGNORECASE)
# agent/tool_executor.py writes a skipped or abandoned call as "[Tool execution cancelled — ...]" and a
# mid-tool KeyboardInterrupt as a JSON envelope carrying ``status``.
_CANCELLED_LINE_PREFIX = "[Tool execution cancelled"
_UNFINISHED_STATUSES = frozenset({"cancelled", "interrupted", "timeout"})


def is_interrupted_tool_result(content: Any) -> bool:
    """True only when the result has the executor's interrupt SHAPE: the marker is the last
    line of the output (JSON envelope with a non-zero exit code, or a bare text result). A
    marker quoted inside successful output — a grep hit, a doc example — is ordinary data;
    this runs on every live request, so a false positive rewrites real tool output."""
    if not isinstance(content, str):
        return False
    output = content
    if content.lstrip().startswith("{"):
        try:
            envelope = json.loads(content)
        except ValueError:
            return False
        if not isinstance(envelope, dict) or envelope.get("exit_code") in (0, None):
            return False
        output = envelope.get("output")
        if not isinstance(output, str):
            return False
    last_line = output.rstrip().rsplit("\n", 1)[-1]
    return _INTERRUPT_MARKER_LINE.match(last_line) is not None


def _is_cancelled_line(line: str) -> bool:
    if line.startswith(_CANCELLED_LINE_PREFIX):
        return True
    if not line.startswith("{"):
        return False
    try:
        envelope = json.loads(line)
    except ValueError:
        return False
    return isinstance(envelope, dict) and envelope.get("status") in _UNFINISHED_STATUSES


def is_unfinished_tool_result(message: Mapping[str, Any]) -> bool:
    """True when a stored ``tool`` row does not prove its call finished.

    Lines are scanned rather than the whole text so a cancellation inside an untrusted-data wrapper
    still counts. A tool output that quotes a cancellation line also counts: callers use this to
    refuse, so a false positive costs a pause, never a repeated action."""
    if message.get("effect_disposition") == "unknown":
        return True
    content = message.get("content")
    if is_interrupted_tool_result(content):
        return True
    if isinstance(content, str):
        texts = [content]
    elif isinstance(content, list):
        texts = [part.get("text") for part in content if isinstance(part, Mapping) and part.get("type") == "text"]
    else:
        texts = []
    return any(
        _is_cancelled_line(line.strip()) for text in texts if isinstance(text, str) for line in text.splitlines()
    )
