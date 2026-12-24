#!/usr/bin/env python3
"""Indic Nemotron STT under call-shaped load, straight to the STT server.

Each stream does what the runtime's IndicNemotronSTTService does inside a call
(apps/providers/local/indic_nemotron/stt.py): one websocket per call, audio sent
continuously in real time for the whole call -- speech, then silence while the
"bot" talks -- and after each utterance {"action":"flush_eos"}, then a wait of
up to 5 s for the final transcript. Like the runtime, it sends no audio while it
waits for that final (--no-pause to keep streaming instead).

The point is to compare frame sizes: the runtime sends 20 ms frames, the
concurrency bench (tests/concurrency-bench/stt_load.py) 160 ms frames.

Per level and frame size it reports:
  final p50/p95/p99   flush_eos -> final transcript, wall clock at the client
  server p50/p95      the server's own latency_ms for that flush
  timeouts            finals later than 5 s: in a call, the turn is lost
  rate warn           streams the server warned were arriving off real time
  empty               finals with no text for an utterance that had speech

    python bench_stt_frames.py --url ws://voicera-prod-v2-maya-stt:8000/v1/asr/ws \\
        --clips /b/clips --frames 20,160 --levels 20,40,60
"""

import argparse
import asyncio
import contextlib
import json
import multiprocessing as mp
import random
import time
from pathlib import Path

RATE = 16000
FLUSH_TIMEOUT_S = 5.0
VAD_STOP_S = 0.4  # runtime VAD stop_secs: silence before the flush


def load_clips(d):
    index = json.loads(Path(d, "clips.json").read_text())
    return [Path(d, c["file"]).read_bytes() for c in index]


def pct(xs, p):
    xs = sorted(x for x in xs if x is not None)
    if not xs:
        return None
    k = (len(xs) - 1) * p / 100
    lo, hi = int(k), min(int(k) + 1, len(xs) - 1)
    return xs[lo] + (xs[hi] - xs[lo]) * (k - lo)


async def stream(sid, cfg, clips, start_at, stop_at, out):
    try:
        from websockets.asyncio.client import connect
    except ImportError:
        from websockets import connect
    rng = random.Random(sid * 31 + 7)
    await asyncio.sleep(max(0.0, start_at + rng.uniform(0, cfg["stagger"]) - time.time()))
    rec = {"flushes": [], "rate_warn": 0, "error": None, "late": 0}
    out.append(rec)
    frame_bytes = RATE * cfg["frame_ms"] // 1000 * 2
    silence = b"\0" * frame_bytes
    sep = "&" if "?" in cfg["url"] else "?"
    try:
        ws = await connect(
            f"{cfg['url']}{sep}language={cfg['language']}",
            max_size=None,
            open_timeout=10,
            ping_interval=20,
            ping_timeout=20,
        )
    except Exception as e:
        rec["error"] = f"connect: {type(e).__name__}"
        return
    ready = asyncio.Event()
    final_evt = asyncio.Event()
    final = {}

    async def receiver():
        try:
            async for m in ws:
                if not isinstance(m, str):
                    continue
                try:
                    d = json.loads(m)
                except Exception:
                    continue
                st = d.get("status")
                if st == "ready":
                    ready.set()
                elif st == "audio_rate_warning":
                    rec["rate_warn"] += 1
                elif d.get("is_final"):
                    final.update(
                        t=time.time(),
                        text=(d.get("text") or "").strip(),
                        server_ms=d.get("latency_ms"),
                    )
                    final_evt.set()
                elif "error" in d and "text" not in d:
                    rec["error"] = f"server: {str(d['error'])[:60]}"
        except Exception:
            pass

    rtask = asyncio.create_task(receiver())
    try:
        await asyncio.wait_for(ready.wait(), 10)
    except TimeoutError:
        rec["error"] = "not ready"
        rtask.cancel()
        await ws.close()
        return

    step = cfg["frame_ms"] / 1000
    next_t = time.perf_counter()

    async def send_frames(pcm):
        nonlocal next_t
        for i in range(0, len(pcm), frame_bytes):
            chunk = pcm[i : i + frame_bytes]
            if len(chunk) < frame_bytes:
                chunk += b"\0" * (frame_bytes - len(chunk))
            await ws.send(chunk)
            next_t += step
            d = next_t - time.perf_counter()
            if d > 0:
                await asyncio.sleep(d)
            elif d < -0.1:
                rec["late"] += 1
                next_t = time.perf_counter()

    def secs(s):
        return silence * max(1, int(round(s / step)))

    try:
        k = rng.randrange(len(clips))
        while time.time() < stop_at:
            await send_frames(clips[k % len(clips)])
            k += 1
            await send_frames(secs(VAD_STOP_S))
            final.clear()
            final_evt.clear()
            t_flush = time.time()
            await ws.send(json.dumps({"action": "flush_eos"}))
            if cfg["pause"]:
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(final_evt.wait(), FLUSH_TIMEOUT_S)
                next_t = time.perf_counter()  # the runtime resumes from now
            else:
                t_end = time.time() + FLUSH_TIMEOUT_S
                while not final_evt.is_set() and time.time() < t_end:
                    await send_frames(silence)
            got = final_evt.is_set()
            rec["flushes"].append(
                {
                    "t": t_flush,
                    "wall": (final["t"] - t_flush) if got else None,
                    "server_ms": final.get("server_ms") if got else None,
                    "empty": got and not final.get("text"),
                }
            )
            # the bot answers: the caller's line stays open, sending silence
            await send_frames(secs(cfg["bot_s"] * rng.uniform(0.7, 1.3)))
    except Exception as e:
        rec["error"] = rec["error"] or type(e).__name__
    finally:
        rtask.cancel()
        with contextlib.suppress(Exception):
            await ws.close()


def worker(args):
    ids, cfg, clip_dir, start_at, stop_at = args
    clips = load_clips(clip_dir)
    out = []

    async def main():
        await asyncio.gather(*(stream(i, cfg, clips, start_at, stop_at, out) for i in ids))

    asyncio.run(main())
    return out


def main():
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--url", default="ws://voicera-prod-v2-maya-stt:8000/v1/asr/ws")
    ap.add_argument("--language", default="en")
    ap.add_argument("--clips", required=True)
    ap.add_argument("--frames", default="20,160", help="frame sizes in ms to compare")
    ap.add_argument("--levels", default="20,40,60")
    ap.add_argument("--settle", type=float, default=15)
    ap.add_argument("--duration", type=float, default=60)
    ap.add_argument("--rest", type=float, default=10)
    ap.add_argument(
        "--bot-s", type=float, default=4.0, help="seconds of silence while the bot talks"
    )
    ap.add_argument(
        "--no-pause", action="store_true", help="keep streaming while waiting for a final"
    )
    ap.add_argument("--per-proc", type=int, default=20)
    ap.add_argument("--out")
    a = ap.parse_args()
    print(
        f"target {a.url} language={a.language}  "
        f"pause-while-flushing={'no' if a.no_pause else 'yes'}  "
        f"settle {a.settle:.0f}s + measure {a.duration:.0f}s\n"
    )
    cols = (
        "frame",
        "streams",
        "flushes",
        "final p50",
        "p95",
        "p99",
        "server p50",
        "p95",
        "timeouts",
        "empty",
        "rate warn",
        "err",
        "client",
    )
    widths = (6, 8, 8, 10, 6, 6, 11, 6, 9, 6, 10, 4, 7)
    print(" ".join(c.rjust(w) for c, w in zip(cols, widths, strict=True)))
    print("-" * (sum(widths) + len(widths)))
    report = []
    for n in [int(x) for x in a.levels.split(",")]:
        for fm in [int(x) for x in a.frames.split(",")]:
            cfg = {
                "url": a.url,
                "language": a.language,
                "frame_ms": fm,
                "pause": not a.no_pause,
                "bot_s": a.bot_s,
                "stagger": a.settle * 0.8,
            }
            start_at = time.time() + 2
            t0, t1 = start_at + a.settle, start_at + a.settle + a.duration
            procs = max(1, -(-n // a.per_proc))
            chunks = [list(range(i, n, procs)) for i in range(procs)]
            with mp.get_context("fork").Pool(procs) as pool:
                res = pool.map(worker, [(c, cfg, a.clips, start_at, t1) for c in chunks])
            recs = [r for out in res for r in out]
            fl = [f for r in recs for f in r["flushes"] if t0 <= f["t"] < t1]
            wall = [f["wall"] * 1000 for f in fl if f["wall"] is not None]
            srv = [f["server_ms"] for f in fl if f["server_ms"] is not None]
            timeouts = sum(1 for f in fl if f["wall"] is None)
            empty = sum(1 for f in fl if f["empty"])
            warned = sum(1 for r in recs if r["rate_warn"])
            errs = sum(1 for r in recs if r["error"])
            late = sum(r["late"] for r in recs)

            def f(x):
                return "-" if x is None else f"{x:.0f}"

            row = (
                f"{fm}ms",
                n,
                len(fl),
                f(pct(wall, 50)),
                f(pct(wall, 95)),
                f(pct(wall, 99)),
                f(pct(srv, 50)),
                f(pct(srv, 95)),
                f"{timeouts} ({timeouts / max(1, len(fl)) * 100:.0f}%)",
                empty,
                f"{warned}/{len(recs)}",
                errs,
                "OK" if late == 0 else "LATE",
            )
            print(" ".join(str(c).rjust(w) for c, w in zip(row, widths, strict=True)), flush=True)
            report.append({"streams": n, "frame_ms": fm, "records": recs})
            time.sleep(a.rest)
    print(
        "\nfinal = flush_eos -> final transcript at the client (ms). "
        "server = the server's own latency_ms. "
        "timeouts = finals later than 5 s (a lost turn in a real call). "
        "client LATE = this script fell behind."
    )
    if a.out:
        Path(a.out).write_text(json.dumps(report))
        print(f"raw: {a.out}")


if __name__ == "__main__":
    main()
