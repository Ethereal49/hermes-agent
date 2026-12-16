"""The unknown-outcome record a restart-resume note carries for the interrupted turn's unanswered tool calls.

Before the model sees the history, sequence repair (``session_rules.turns._prune_unanswered_tool_calls``)
drops a tool call with no recorded result, name and id included. The resume note tells the model to
inspect such a call before retrying it, so the note itself names each one; without it the model cannot
tell "never attempted" from "possibly done" (an order submitted, a message sent).

``resume_evidence_history`` supplies the rows that still hold those calls: the stored transcript read
before alternation repair, with the calls whose dispatch the store recorded. ``unanswered_tool_calls_record``
names every call of the interrupted turn in them that the replay history does not show with a result.
"""

from __future__ import annotations

import copy
import json
import logging
from dataclasses import dataclass
from typing import Any, Sequence

from gateway.session_transcript import TranscriptReadError
from session_rules.turns import (
    ABSORBED_MESSAGE_UIDS, TOOL_CALL_UIDS, coalesce_tool_call_id, message_uid_or_none, repair_message_sequence,
    tool_call_id_variants, tool_result_id_variants, uid_list,
)

logger = logging.getLogger(__name__)

# Enough of each call's arguments to identify the action; the note is not a transcript.
_ARGS_CHARS = 300
_MAX_CALLS = 8
_UNREAD_RECORD = ("\n\nThe interrupted turn's tool calls could not be read back; any action requested after the last "
                  "user message may have run. Inspect state before repeating it.")


def _last_user_uid(history: Sequence[dict]) -> str | None:
    for row in reversed(history):
        if row.get('role') == 'user':
            uid = message_uid_or_none(row)
            # A repaired snapshot merges user;user into one row; the raw read's last user is its last absorbed uid.
            absorbed = uid_list(row.get(ABSORBED_MESSAGE_UIDS))
            return absorbed[-1] if uid and absorbed else uid
    return None


def _without_chatter(history):
    return [m for m in history if not (m.get('role') == 'user' and m.get('observed') and m.get('content'))]


class _UnreadTranscript(list):
    """The loaded history standing in for a transcript that could not be read: its repair already dropped
    the unanswered calls, so the note must say it cannot list them instead of reading as every call answered."""


@dataclass(frozen=True)
class ResumeEvidence:
    """The rows the resume note reads, and the call uids the matched store read recorded as dispatched.
    ``dispatched`` comes only from that read, never from replay or cached message fields."""
    history: Sequence[dict]
    dispatched: frozenset[str] = frozenset()


def _dispatched_call_uids(store, session_id: str, rows: Sequence[dict]) -> frozenset[str]:
    uids: set[str] = set()
    for msg in _last_turn(rows):
        message_uid = message_uid_or_none(msg) if msg.get("role") == "assistant" and msg.get("tool_calls") else None
        if not message_uid:
            continue
        try:
            uids.update(uid for uid, count in store.tool_attempt_counts(session_id, message_uid).items() if count)
        except Exception:
            # Safe direction (the call is still named as outcome UNKNOWN), but "unread" must not pass for "none".
            logger.warning("Resume note for session %s cannot read tool dispatch evidence", session_id, exc_info=True)
    return frozenset(uids)


def resume_evidence_history(store, entry, ctx, agent_history, *, separate_observed: bool) -> ResumeEvidence:
    """The interrupted turn's stored rows before alternation repair, for the resume note. Falls back to
    ``agent_history`` when the session or last user message differs from the loaded snapshot (the rows
    would describe another turn), and marks the fallback when the read itself fails."""
    snapshot = ctx.history or ()
    uid = _last_user_uid(snapshot)
    if not uid or not ctx.session_id or getattr(entry, 'session_id', None) != ctx.session_id:
        return ResumeEvidence(agent_history)
    try:
        raw = store.load_transcript(ctx.session_id, repair_alternation=False)
    except TranscriptReadError:
        logger.warning("Resume note for session %s cannot list the interrupted turn's tool calls (transcript read "
                       "failed); the note tells the model to inspect state before repeating any action", ctx.session_id)
        return ResumeEvidence(_UnreadTranscript(agent_history))
    if _last_user_uid(raw) != uid:
        return ResumeEvidence(agent_history)
    if separate_observed:
        addressed = _last_user_uid(_without_chatter(snapshot))
        raw = _without_chatter(raw)
        if not addressed or _last_user_uid(raw) != addressed:
            return ResumeEvidence(agent_history)
    rows = [m for m in raw if m.get('role') not in {'system', 'session_meta'}]
    return ResumeEvidence(rows, _dispatched_call_uids(store, ctx.session_id, rows))


def _call_line(tc: Any) -> str:
    fn = tc.get("function") if isinstance(tc, dict) else None
    fn = fn if isinstance(fn, dict) else {}
    args = fn.get("arguments")
    args = args if isinstance(args, str) else json.dumps(args, ensure_ascii=False, default=str)
    if len(args) > _ARGS_CHARS:
        args = args[:_ARGS_CHARS] + "…"
    return f"- {fn.get('name') or '(unnamed tool)'} {args} (call id {coalesce_tool_call_id(tc) or 'unknown'})"


def _last_turn(history: Sequence[dict]) -> list[dict]:
    start = max((i + 1 for i, m in enumerate(history) if isinstance(m, dict) and m.get("role") == "user"), default=0)
    return [m for m in history[start:] if isinstance(m, dict)]


def _shown_call_ids(history: Sequence[dict]) -> set[str]:
    # The replay's own repair keeps a call only with its result: what survives it, paired, is what the model sees.
    turn = copy.deepcopy(_last_turn(history))
    repair_message_sequence(None, turn)
    calls = {v for m in turn if m.get("role") == "assistant" for tc in m.get("tool_calls") or () for v in tool_call_id_variants(tc)}
    return calls & {v for m in turn if m.get("role") == "tool" for v in tool_result_id_variants(m.get("tool_call_id"))}


def unanswered_tool_calls_record(history: Sequence[dict], shown: Sequence[dict] | None = None,
                                 dispatched: frozenset[str] = frozenset()) -> str:
    """Name each tool call of the interrupted turn (after the last user row of ``history``) that the model
    will not see with a result, as a note suffix; ``""`` when it sees every one. ``shown`` is the replay
    history (default ``history``); a call counts as seen when it survives sequence repair of it. A named
    call whose uid is in ``dispatched`` is marked as possibly run."""
    if isinstance(history, _UnreadTranscript):
        return _UNREAD_RECORD
    seen = _shown_call_ids(history if shown is None else shown)
    lines: list[str] = []
    for msg in _last_turn(history):
        if msg.get("role") != "assistant":
            continue
        call_uids = msg.get(TOOL_CALL_UIDS) or {}
        for tc in msg.get("tool_calls") or ():
            if tool_call_id_variants(tc) & seen:
                continue
            line = _call_line(tc)
            uid = call_uids.get(coalesce_tool_call_id(tc))
            if isinstance(uid, str) and uid in dispatched:
                line += " — dispatch recorded; may have run, completion unconfirmed"
            lines.append(line)
    if not lines:
        return ""
    more = f"\n- … and {len(lines) - _MAX_CALLS} more" if len(lines) > _MAX_CALLS else ""
    return ("\n\nThese tool calls of the interrupted turn have no result in the history (outcome UNKNOWN; they "
            "may have run):\n" + "\n".join(lines[:_MAX_CALLS]) + more)
