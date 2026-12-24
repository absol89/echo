"""Planner lookahead: overlap capture, AX read, and grounder prewarm with
speech and action execution so the next look is ready as soon as a step ends.

Adapted from:
- Steelman-Labs/open-skydive (`agent/task.py`, `LOOKAHEAD_STEPS=1`): prepare
  the next look while the current step finishes executing.
- saadkamal/opensky (`app/realtime.js`): keep a fresh preview frame and warm
  state ready while the user speaks so the first action has zero cold capture.
"""

from __future__ import annotations

import asyncio
import os
import re
import time
from dataclasses import dataclass, field
from contextlib import suppress

from ..types import Frame
from . import marks, owl_plan, rows, shapes
from .pending import foreground, same_patch
from .resolve import Found
from .screen_stream import ClickPrewarm

LOOKAHEAD_STEPS = 1
LOOKAHEAD_TTL_S = 3.0
_AT_DESC = re.compile(r'@(?:"([^"]+)"|\'([^\']+)\')')
_DISRUPTIVE_VERBS = frozenset({"open", "scroll", "drag"})


@dataclass
class PreparedLook:
    """A captured frame + AX table + element names prepared ahead of the next look."""

    frame: Frame
    changes: int
    cands: list[dict] | None
    names: list[str]
    prepared_t: float = field(default_factory=time.monotonic)
    ax_ms: int = 0
    wait_ms: int = 0


class PlannerLookahead:
    """Overlaps next-look preparation (frame capture + AX query + ClickPrewarm)
    with speech and step execution.

    Every background task is bounded, generation-checked, and cancelled cleanly
    on stop/barge-in or when a newer frame supersedes it.
    """

    def __init__(self, ring, resolver, *, enabled: bool = True):
        self.ring = ring
        self.resolver = resolver
        self.enabled = enabled and os.environ.get("ECHO_LOOKAHEAD", "1") != "0"
        self._task: asyncio.Task[PreparedLook | None] | None = None
        self._warm_timeout: asyncio.TimerHandle | None = None
        self._prewarm_active = False
        self._preground_task: asyncio.Task[tuple[str, Found | None]] | None = None
        self._preground_target: str | None = None
        self._pregrounded: dict[str, tuple[Found, tuple, Frame | None]] = {}
        self.timed_out_changes: int | None = None
        self.stats: dict[str, int] = {
            "started": 0,
            "hits": 0,
            "stale": 0,
            "speech_prewarms": 0,
            "preground_hits": 0,
        }

    def _warmer(self) -> ClickPrewarm | None:
        grounder = getattr(self.resolver, "grounder", None)
        warmer = getattr(grounder, "warmer", None)
        if isinstance(warmer, ClickPrewarm) and os.environ.get("ECHO_GROUND_STREAM", "1") != "0":
            return warmer
        return None

    def _start_click_prewarm(self) -> None:
        warmer = self._warmer()
        if warmer is not None and self.ring is not None:
            warmer.start(self.ring, {})
            self._prewarm_active = True
            if self._warm_timeout:
                self._warm_timeout.cancel()
            self._warm_timeout = asyncio.get_running_loop().call_later(LOOKAHEAD_TTL_S, self._stop_click_prewarm)

    def _stop_click_prewarm(self) -> None:
        if self._warm_timeout:
            self._warm_timeout.cancel()
            self._warm_timeout = None
        if self._prewarm_active:
            warmer = self._warmer()
            if warmer is not None:
                warmer.release()
            self._prewarm_active = False

    def cancel(self) -> None:
        """Cancel any in-flight lookahead or pre-grounding work immediately."""
        for task in (self._task, self._preground_task):
            if task is not None and not task.done():
                task.cancel()
        self._task = None
        self._preground_task = None
        self._preground_target = None
        self._pregrounded.clear()
        self._stop_click_prewarm()

    def warm_for_speech(self) -> None:
        """Called as soon as user speech starts: prefetch the current screen's
        AX table and warm the local click grounder's image prefix while the
        user is still talking."""
        if not self.enabled or self.ring is None or self.resolver is None:
            return
        frame = self.ring.newest()
        if frame is None:
            return
        self.cancel()
        self.stats["speech_prewarms"] += 1
        self._start_click_prewarm()
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        self._task = loop.create_task(self._prepare_current(frame, self.ring.changes))

    async def _prepare_current(self, frame: Frame, changes_before: int) -> PreparedLook | None:
        t_ax = time.monotonic()
        cands = await self._fetch_ax()
        ax_ms = round((time.monotonic() - t_ax) * 1000)
        if self.ring.changes != changes_before:
            self.stats["stale"] += 1
            return None
        names = owl_plan.names_from(cands)
        ready = PreparedLook(
            frame=frame,
            changes=self.ring.changes,
            cands=cands,
            names=names,
            ax_ms=ax_ms,
        )
        return ready

    def prepare_next(self, after_seq: int, *, wait_s: float = 0.6, settled: bool = False) -> None:
        """Start preparing the next planner look in the background while the
        current step finishes its post-action checks (LOOKAHEAD_STEPS=1)."""
        if not self.enabled or self.ring is None or self.resolver is None:
            return
        if self._task is not None and not self._task.done():
            self._task.cancel()
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        self.stats["started"] += 1
        self._task = loop.create_task(self._prepare_after(after_seq, wait_s, settled=settled))

    async def _prepare_after(self, after_seq: int, wait_s: float, *, settled: bool = False) -> PreparedLook | None:
        try:
            t0 = time.monotonic()
            if settled:
                # Wait for the client's settled frame so AX is queried once on the
                # resting UI instead of mid-animation (which went stale and forced
                # a second serial ax_query on the next turn).
                got = await self.ring.wait_for(
                    lambda f: f.seq > after_seq and f.meta.get("settled") is True,
                    timeout=wait_s,
                )
                if got is None and self.ring.seq <= after_seq:
                    return None
            else:
                if not await self.ring.wait_for(lambda f: f.seq > after_seq, timeout=wait_s):
                    return None
            wait_ms = round((time.monotonic() - t0) * 1000)
            frame = self.ring.newest()
            if frame is None:
                return None
            self._start_click_prewarm()
            ready = await self._prepare_current(frame, self.ring.changes)
            if ready:
                ready.wait_ms = wait_ms
            return ready
        except asyncio.CancelledError:
            raise
        except Exception:
            return None

    async def _fetch_ax(self) -> list[dict] | None:
        ax_query = getattr(self.resolver, "ax_query", None)
        if ax_query is None:
            return None
        changes = self.ring.changes if self.ring is not None else None
        try:
            async with asyncio.timeout(1.0):
                res = await ax_query()
            self.timed_out_changes = None
            return res
        except asyncio.CancelledError:
            raise
        except TimeoutError:
            self.timed_out_changes = changes
            return None
        except Exception:
            return None

    async def take(self, *, min_seq: int = 0, wait_s: float = 1.0) -> PreparedLook | None:
        """Consume a prepared look if it is fresh for the current screen state.

        Returns None (and counts a stale miss) if the screen changed since the
        lookahead captured, or if no lookahead was prepared.
        """
        task, self._task = self._task, None
        ready = None
        if task is not None:
            changes = self.ring.changes if self.ring is not None else None
            try:
                async with asyncio.timeout(wait_s):
                    ready = await task
            except asyncio.CancelledError:
                raise
            except TimeoutError:
                task.cancel()
                self.timed_out_changes = changes
                ready = None
            except Exception:
                ready = None
        if ready is None or self.ring is None:
            return None
        newest = self.ring.newest()
        if (
            newest is None
            or ready.frame.seq < min_seq
            or ready.changes != self.ring.changes
            or time.monotonic() - ready.prepared_t > LOOKAHEAD_TTL_S
        ):
            self.stats["stale"] += 1
            return None
        if hasattr(self.resolver, "prefetch"):
            self.resolver.prefetch(ready.cands, source=ready.frame)
        self.stats["hits"] += 1
        return ready

    # ---------------------------------------------- intra-batch target preground

    def preground_upcoming(
        self,
        remaining_lines: list[str],
        session,
        *,
        job_id: int,
    ) -> None:
        """While the current line executes on the client, pre-resolve the next
        @"target" in the same non-navigating chunk so it is ready immediately."""
        if not self.enabled or self.resolver is None or not remaining_lines:
            return
        next_desc = None
        for line in remaining_lines:
            low = line.strip().lower()
            verb = low.split(None, 1)[0] if low else ""
            if verb in _DISRUPTIVE_VERBS:
                break  # window/scroll change invalidates coordinates after it
            if verb not in {"click", "double", "move", "rightclick"}:
                continue
            m = _AT_DESC.search(line)
            if m:
                next_desc = m.group(1) or m.group(2)
                break
        if not next_desc or next_desc in self._pregrounded or shapes.exact(next_desc) or rows.in_a_row(next_desc):
            return
        if marks.said(next_desc):
            # "#7 (highlighter)" is found by its number (marks.find). The click model looked for it on the whole screen all the same:
            # a second of its time for an answer nobody took, while the look at the icon itself waited behind it (2026-12-23).
            return
        if self._preground_task is not None and not self._preground_task.done():
            return
        front = foreground(session)
        frame = self.ring.newest() if self.ring is not None else None
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        self._preground_target = next_desc
        self._preground_task = loop.create_task(self._run_preground(next_desc, front, frame, job_id))

    async def _run_preground(self, desc: str, front: tuple, frame: Frame | None, job_id: int) -> tuple[str, Found | None]:
        try:
            hit = await self.resolver.find(desc, wait_s=0.4)
            if hit is not None:
                hit.source = hit.source or frame
                hit.job_id = job_id
                hit.foreground = front
                self._pregrounded[desc] = (hit, front, hit.source)
            return desc, hit
        except asyncio.CancelledError:
            raise
        except Exception:
            return desc, None

    async def take_pregrounded(self, desc: str, session, *, job_id: int) -> Found | None:
        """Return a pre-grounded hit for `desc` if foreground and local pixels
        around the target still match the current frame; else None."""
        task = self._preground_task
        if task is not None and desc not in self._pregrounded:
            if self._preground_target == desc:
                self._preground_task = None
                self._preground_target = None
                try:
                    await task
                except asyncio.CancelledError:
                    raise
                except Exception:
                    pass
            elif task.done():
                self._preground_task = None
                self._preground_target = None
                with suppress(Exception, asyncio.CancelledError):
                    task.result()
        entry = self._pregrounded.pop(desc, None)
        if entry is None:
            return None
        hit, front, src = entry
        if hit.job_id != job_id or front != foreground(session):
            return None
        latest = self.ring.newest() if self.ring is not None else None
        if not same_patch(src, latest, hit.x, hit.y):
            return None
        self.stats["preground_hits"] += 1
        return hit
