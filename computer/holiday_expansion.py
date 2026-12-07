"""Candidate holiday scenario/game/QA flow for the expansion pack.

This module is deliberately separate from HolidayDialogue: the existing
four-turn group format stays untouched until the new flow has passed review.
It can be loaded by a card-level integration test and, later, by the runtime.
"""
from __future__ import annotations

import difflib
import json
import re
from pathlib import Path

from router import normalize


REPEAT_RE = re.compile(
    r"^(?:say that again|say it again|what did you say|sorry what did you say|"
    r"can you say (?:that|it|the last part) again|repeat(?: that| it)?|what)$"
)
SKIP_RE = re.compile(r"^(?:skip|skip (?:this|that|the riddle)|stop (?:this|that) (?:riddle|game)|pass)$")
SCENARIO_EXIT_RE = re.compile(r"^(?:now i want to stop|now stop|no|nope|not now|stop|stop it|stop please|goodbye|bye|i want to stop)(?:\b|$)")
SCENARIO_CLOSE = "Okay. We can stop here. Your grown-up is nearby if you want to talk more."
GAME_TRIGGER_RE = re.compile(r"\b(?:riddle|game)\b")


def _clean(text):
    return re.sub(r"[^a-z0-9 ]+", " ", normalize(text or "")).strip()


def _sentences(text):
    return [x.strip() for x in re.split(r"(?<=[.!?])\s+", text or "") if x.strip()]


class HolidayExpansion:
    """A bounded scripted flow. It never starts stories or music."""

    def __init__(self, pack_path):
        self.path = Path(pack_path)
        self.pack = json.loads(self.path.read_text(encoding="utf-8"))
        self.holiday = self.pack["holiday"]
        self.scenarios = {s["id"]: s for s in self.pack["scenarios"]}
        self.games = {g["id"]: g for g in self.pack["games"]}
        self.qa = {q["id"]: q for q in self.pack["qa"]}
        self.openings = {_clean(s["child_opening"]): s["id"] for s in self.pack["scenarios"]}
        self.game_ids = [g["id"] for g in self.pack["games"]]
        self.qa_ids = [q["id"] for q in self.pack["qa"]]
        self.game_cursor = 0
        self.active = None
        self.last_toy = None
        self.last_decision = None
        self.closed = False

    def clear(self):
        self.active = None
        self.last_toy = None
        self.last_decision = None
        self.closed = False
        self.game_cursor = 0

    def _toy_after(self, turns, index):
        while index < len(turns):
            row = turns[index]
            index += 1
            if row.get("speaker") == "toy":
                self.last_toy = row["text"]
                return row["text"], index
        return None, index

    def _start(self, kind, ident, index=0):
        if kind == "scenario":
            turns = self.scenarios[ident]["turns"]
            decision = f"expansion.{self.holiday}.scenario.{ident}"
        elif kind == "game":
            turns = self.games[ident]["turns"]
            decision = f"expansion.{self.holiday}.game.{ident}"
        else:
            raise RuntimeError("unknown expansion kind")
        if kind == "game":
            # A game begins with the host intro and the first clue before the
            # child answers. Return both as one bounded utterance so the caller
            # does not need a second "advance" call.
            parts = []
            while index < len(turns) and turns[index].get("speaker") == "toy":
                parts.append(turns[index]["text"])
                index += 1
            text = " ".join(parts) if parts else None
            self.active = {"kind": kind, "id": ident, "index": index}
            self.last_decision = decision
            self.last_toy = text
            if text is None:
                self.clear()
                return None
            return text
        self.active = {"kind": kind, "id": ident, "index": index}
        text, index = self._toy_after(turns, index)
        self.active["index"] = index
        self.last_decision = decision
        if text is None:
            self.clear()
            return None
        return text

    def start_scenario(self, sid):
        return self._start("scenario", sid)

    def start_game(self, gid):
        return self._start("game", gid)

    def next_game(self):
        """Return the next authored game for a request such as 'play a riddle'."""
        if not self.game_ids:
            return None
        gid = self.game_ids[self.game_cursor % len(self.game_ids)]
        self.game_cursor += 1
        return gid

    def start_qa(self, qid):
        self.active = {"kind": "qa", "id": qid, "index": 0}
        self.last_decision = f"expansion.{self.holiday}.qa.{qid}"
        self.last_toy = self.qa[qid]["answer"]
        return self.last_toy

    def _qa_match(self, text):
        n = _clean(text)
        if not n:
            return None
        for qid, row in self.qa.items():
            for question in row["questions"]:
                if _clean(question) == n:
                    return qid
        # ASR often drops one short word.  A high-similarity match is allowed
        # only when it is clearly ahead of every other authored question.
        ranked = []
        for qid, row in self.qa.items():
            score = max(difflib.SequenceMatcher(None, n, _clean(q)).ratio() for q in row["questions"])
            ranked.append((score, qid))
        ranked.sort(reverse=True)
        if ranked and ranked[0][0] >= 0.92 and (len(ranked) == 1 or ranked[0][0] - ranked[1][0] >= 0.03):
            return ranked[0][1]
        return None

    def match_qa(self, text):
        """Return an authored QA id for a clear question, else None.

        Public wrapper used by the dialogue layer so a child can leave a
        scripted game/scenario by asking an actual holiday question.
        """
        return self._qa_match(text)

    def match_scenario(self, text, repaired=None):
        """Match an authored scenario opener, including one damaged ASR phrase.

        The opening is a child's own feeling sentence ("I miss my dad at
        Christmas.").  Exact matches are always safe.  For ASR output, only a
        long, distinctive opener may be matched with one high-similarity score;
        short answers such as yes/no or a riddle guess never enter this path.
        """
        candidates = [text]
        if repaired and repaired != text:
            candidates.append(repaired)
        for candidate in candidates:
            n = _clean(candidate)
            if not n:
                continue
            exact = self.openings.get(n)
            if exact:
                return exact
            words = n.split()
            if len(words) < 5:
                continue
            best = None
            for opening, sid in self.openings.items():
                score = difflib.SequenceMatcher(None, n, opening).ratio()
                # "i mas my dad at christmas" is one phoneme away from the
                # authored opening.  Requiring .78 and a real overlap keeps
                # ordinary follow-up turns out of a new scenario.
                if score < 0.78:
                    continue
                shared = set(words) & set(opening.split())
                if len(shared) < 3:
                    continue
                if best is None or score > best[0]:
                    best = (score, sid)
            if best is not None:
                return best[1]
        return None

    def match_opening(self, text, repaired=None):
        """Return a scenario id for an authored opener, else None."""
        return self.match_scenario(text, repaired)

    @staticmethod
    def _same(value, expected):
        return bool(value) and bool(expected) and _clean(value) == _clean(expected)

    @staticmethod
    def _game_correct(row, normalized):
        answer = _clean(row.get("answer", ""))
        if not answer:
            return False
        parts = [x.strip() for x in re.split(r",|\band\b|\bthen\b", answer) if x.strip()]
        return any(p and p in normalized for p in parts + [answer])

    def _exit_scenario(self):
        """Close a scripted scenario on no/stop without inventing a new branch."""
        row = self.scenarios[self.active["id"]]
        turns = row["turns"]
        index = self.active["index"]
        text = None
        for position in range(index, len(turns)):
            if turns[position].get("speaker") != "child":
                continue
            child = _clean(turns[position].get("text", ""))
            if re.match(r"^(?:no|nope|not now|stop|goodbye|bye)\b", child):
                text, _ = self._toy_after(turns, position + 1)
                if text:
                    break
        self.clear()
        self.last_decision = f"expansion.{self.holiday}.scenario.exit"
        self.last_toy = text or SCENARIO_CLOSE
        return self.last_toy

    def _opening_match(self, text):
        return self.openings.get(_clean(text))

    def route(self, text):
        """Return the next toy utterance for a child turn, or None.

        Repeat is handled without advancing. Stop/no advances the script to
        its next toy line, which is the authored close in these candidates.
        A skip in a game returns the authored skip sentence and ends the game.
        """
        n = _clean(text)
        if not n:
            return None
        if REPEAT_RE.fullmatch(n):
            return self.last_toy

        if self.active is None:
            sid = self.match_scenario(text)
            if sid:
                return self.start_scenario(sid)
            if GAME_TRIGGER_RE.search(n):
                gid = self.next_game()
                return self.start_game(gid) if gid else None
            qid = self._qa_match(text)
            if qid:
                return self.start_qa(qid)
            return None

        if self.active["kind"] == "qa":
            # The answer has been delivered.  A new child turn leaves the QA
            # topic instead of trapping the conversation on the same answer.
            self.clear()
            return None

        if SKIP_RE.fullmatch(n) and self.active["kind"] == "game":
            row = self.games[self.active["id"]]
            skip = row.get("skip_path", "")
            response = re.search(r"say:\s*(.+?)(?:\s*Never|$)", skip, re.I)
            text = response.group(1).strip() if response else "Okay, we can stop this game."
            self.clear()
            self.last_decision = f"expansion.{self.holiday}.game.skip"
            self.last_toy = text
            return text

        if self.active["kind"] == "game":
            row = self.games[self.active["id"]]
            turns = row["turns"]
            index = self.active["index"]
            wrong = self.active.get("wrong", False)
            correct = self._game_correct(row, n)
            text, index = self._toy_after(turns, index)
            if correct and not wrong and text is not None and self._same(text, row.get("hint")) and index < len(turns) and turns[index].get("speaker") == "child":
                # The first authored toy after a first-try correct answer is
                # the hint; skip that hint and the following child turn.
                text, index = self._toy_after(turns, index + 1)
            if correct:
                self.active["wrong"] = False
            else:
                self.active["wrong"] = True
            self.active["index"] = index
            if text is None:
                if re.search(r"\b(?:riddle|game)\b", n) or n in ("yes", "yes please", "okay", "ok", "another", "one more"):
                    gid = self.next_game()
                    if gid:
                        return self.start_game(gid)
                self.clear()
                return None
            if index >= len(turns):
                self.clear()
            self.last_decision = f"expansion.{self.holiday}.game.{row['id']}"
            return text

        if SCENARIO_EXIT_RE.match(n):
            return self._exit_scenario()
        row = self.scenarios[self.active["id"]]
        turns = row["turns"]
        index = self.active["index"]
        text, index = self._toy_after(turns, index)
        self.active["index"] = index
        if text is None:
            self.clear()
            return None
        if index >= len(turns):
            self.clear()
        self.last_decision = f"expansion.{self.holiday}.scenario.{row['id']}"
        return text
