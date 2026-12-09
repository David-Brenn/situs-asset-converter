"""Run a conversion in a separate process, so a crash inside the CAD kernel on a
damaged file shows up as an error instead of taking the GUI / watcher down."""
from __future__ import annotations

import multiprocessing as mp
import queue
import time

from .report import FAIL, Report


def _child(inp, out, settings_dict, q):
    try:
        from .pipeline import convert_file
        from .settings import Settings
        settings = Settings.from_dict(settings_dict)
        rep = convert_file(inp, out, settings, log=lambda m: q.put(("log", m)))
        q.put(("result", rep.to_dict()))
    except BaseException as e:  # pragma: no cover
        q.put(("result", Report(inp, out, FAIL, f"{e.__class__.__name__}: {e}").to_dict()))


def run_isolated(inp: str, out: str, settings, log=print, cancel_event=None,
                 timeout_s: float | None = None) -> Report:
    ctx = mp.get_context("spawn")
    q = ctx.Queue()
    p = ctx.Process(target=_child, args=(inp, out, settings.to_dict(), q), daemon=True)
    t0 = time.time()
    p.start()
    result = None
    while True:
        try:
            kind, payload = q.get(timeout=0.2)
            if kind == "log":
                log(payload)
            else:
                result = payload
                break
        except queue.Empty:
            if cancel_event is not None and cancel_event.is_set():
                p.terminate(); p.join(2)
                return Report(inp, out, FAIL, "Cancelled")
            if timeout_s and time.time() - t0 > timeout_s:
                p.terminate(); p.join(2)
                return Report(inp, out, FAIL, f"Timed out after {timeout_s:.0f} s")
            if not p.is_alive():
                # drain anything left
                try:
                    while True:
                        kind, payload = q.get_nowait()
                        if kind == "result":
                            result = payload
                        else:
                            log(payload)
                except queue.Empty:
                    pass
                break
    p.join(5)
    if result is None:
        return Report(inp, out, FAIL,
                      f"The converter crashed (exit code {p.exitcode}). The file may be damaged, "
                      "or too large for this machine – try a coarser CAD quality.")
    return Report.from_dict(result)
