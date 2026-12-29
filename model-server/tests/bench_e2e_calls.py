#!/usr/bin/env python3
"""End-to-end load test for browser (websocket) calls, run on the server itself.

Each simulated caller does what the browser test-call client does
(frontend/src/lib/pipecat/createBrowserClient.ts): it opens
/agent/{org}/{agent} on the runtime, speaks Pipecat protobuf frames
(apps/runtime runners.py: ProtobufFrameSerializer) and streams 16 kHz mono
16-bit audio in 20 ms frames, in real time, all the time -- silence when it is
not talking, like an open microphone.

Per call it waits for the greeting, then plays recorded caller utterances,
each after the bot has finished speaking, and measures what a caller hears:

  greeting wait   connect -> first bot audio
  reply wait      end of the caller's utterance -> first bot audio
                  (includes end-of-speech detection, STT, LLM and TTS)
  stutter         bot audio is replayed through a model of the browser player
                  with a 60 ms jitter buffer; every moment the player would run
                  dry before the next chunk arrives is a stall. A stall over
                  200 ms is what a caller hears as stuttering.
  barge-in        with --barge-in F, on a share F of bot replies the caller
                  starts its next line 0.6-1.2 s into the reply. "stop" is the
                  time from the caller starting to talk to the last bot audio
                  (the runtime sends audio at playback speed, so that is when a
                  caller hears the bot stop); "kept talking" counts replies
                  still playing 3 s later.
  transcripts     with --wer, the final user transcripts the runtime sends to
                  the browser (RTVI user-transcription) are scored against each
                  clip's known text: word error rate over all lines spoken.
                  Only meaningful against a real STT.

Levels run one after another. At each level N callers start, spread over the
settle period, then every call that starts in the measured window counts.
A caller that finishes its turns hangs up and dials again.

The client runs in several processes (--per-proc callers each), and checks its
own event-loop lag: if the client itself was late, its numbers say so.

Two subcommands:

  make-clips   synthesise caller utterances once with the TTS server
  run          the load test

    python bench_e2e_calls.py make-clips --tts-url http://<tts host:port> --out /b/clips
    python bench_e2e_calls.py run --url ws://localhost:7860 --org <org> --agent <agent> \\
        --clips /b/clips --levels 1,10,20,40,60,80,100 --out /b/e2e.json
"""

import argparse
import asyncio
import contextlib
import json
import multiprocessing as mp
import os
import random
import re
import time
import urllib.request

RATE = 16000
FRAME_MS = 20
FRAME_BYTES = RATE * FRAME_MS // 1000 * 2
SILENCE = b"\0" * FRAME_BYTES
JITTER_BUFFER_S = 0.06  # browser player head start
NEW_SEGMENT_GAP_S = 1.5  # a gap longer than this after playback ends = new bot utterance
BOT_DONE_GAP_S = 0.7  # bot counts as finished this long after its audio has played out
BARGE_STOP_GAP_S = 0.3  # no bot audio for this long after a barge-in = the bot stopped
BARGE_GIVE_UP_S = 3.0  # still talking this long after a barge-in = it did not stop
REPLY_TIMEOUT_S = 15.0
GREETING_TIMEOUT_S = 20.0
AUDIBLE_STALL_S = 0.2

# --------------------------------------------------------------------------
# Pipecat frames.proto, hand-encoded (field numbers from pipecat frames.proto):
#   Frame{ text=1, audio=2, transcription=3, message=4 }
#   AudioRawFrame{ id=1, name=2, audio=3, sample_rate=4, num_channels=5, pts=6 }
#   MessageFrame{ data=1 }
# --------------------------------------------------------------------------


def _varint(n):
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def _len_field(num, payload):
    return _varint((num << 3) | 2) + _varint(len(payload)) + payload


def _int_field(num, n):
    return _varint(num << 3) + _varint(n)


def enc_audio(pcm):
    return _len_field(2, _len_field(3, pcm) + _int_field(4, RATE) + _int_field(5, 1))


def enc_message(obj):
    return _len_field(4, _len_field(1, json.dumps(obj).encode()))


def _read_varint(b, i):
    shift = n = 0
    while True:
        c = b[i]
        i += 1
        n |= (c & 0x7F) << shift
        if not c & 0x80:
            return n, i
        shift += 7


def _fields(b):
    out, i = {}, 0
    while i < len(b):
        key, i = _read_varint(b, i)
        num, wt = key >> 3, key & 7
        if wt == 0:
            v, i = _read_varint(b, i)
        elif wt == 2:
            ln, i = _read_varint(b, i)
            v, i = b[i : i + ln], i + ln
        elif wt == 1:
            v, i = b[i : i + 8], i + 8
        elif wt == 5:
            v, i = b[i : i + 4], i + 4
        else:
            raise ValueError("bad wire type")
        out[num] = v
    return out


def dec_frame(b):
    top = _fields(b)
    if 2 in top:
        a = _fields(top[2])
        return "audio", a.get(3, b""), a.get(4, RATE), a.get(5, 1)
    if 4 in top:
        try:
            return "message", json.loads(_fields(top[4]).get(1, b"{}")), None, None
        except Exception:
            return "message", {}, None, None
    return "other", None, None, None


# --------------------------------------------------------------------------
# make-clips
# --------------------------------------------------------------------------

CLIP_TEXTS = {
    "en": [
        "Hi, I wanted to know the status of my application.",
        "Can you tell me which documents I need to submit?",
        "Okay. And how long does the whole process usually take?",
        "Is there any fee I have to pay for this?",
        "What happens if I miss the deadline?",
        "Can I do this online, or do I have to visit the office?",
        "Alright, thank you, that is very helpful.",
    ],
    "hi": [
        "नमस्ते, मुझे अपने आवेदन की स्थिति जाननी है।",
        "इसके लिए मुझे कौन से दस्तावेज़ जमा करने होंगे?",
        "ठीक है, और इसमें कितना समय लगता है?",
        "क्या इसके लिए कोई फीस देनी होगी?",
        "क्या मैं यह ऑनलाइन कर सकता हूँ?",
        "ठीक है, बहुत धन्यवाद।",
    ],
}


def resample(pcm, src, dst):
    import numpy as np

    x = np.frombuffer(pcm, dtype="<i2").astype(np.float32)
    if src == dst or len(x) == 0:
        return x.astype("<i2").tobytes()
    n = int(len(x) * dst / src)
    y = np.interp(np.linspace(0, len(x) - 1, n), np.arange(len(x)), x)
    return np.clip(y, -32768, 32767).astype("<i2").tobytes()


def make_clips(a):
    os.makedirs(a.out, exist_ok=True)
    index = []
    for lang in a.langs.split(","):
        for k, text in enumerate(CLIP_TEXTS[lang]):
            body = {
                "model": a.model,
                "input": text,
                "voice": a.voice,
                "response_format": "pcm",
                "language": lang,
            }
            req = urllib.request.Request(
                a.tts_url.rstrip("/") + "/v1/audio/speech",
                data=json.dumps(body).encode(),
                headers={"Content-Type": "application/json"},
            )
            with urllib.request.urlopen(req, timeout=60) as r:
                src = int(
                    r.headers.get("X-Sample-Rate") or r.headers.get("x-sample-rate") or a.tts_rate
                )
                pcm = r.read()
            pcm = resample(pcm, src, RATE)
            name = f"{lang}_{k:02d}.pcm"
            with open(os.path.join(a.out, name), "wb") as f:
                f.write(pcm)
            secs = len(pcm) / 2 / RATE
            index.append({"file": name, "lang": lang, "text": text, "secs": round(secs, 2)})
            print(f"{name}  {secs:4.1f}s  {text}")
    with open(os.path.join(a.out, "clips.json"), "w") as f:
        json.dump(index, f, ensure_ascii=False, indent=1)
    print(f"{len(index)} clips in {a.out}")


def load_clips(d):
    with open(os.path.join(d, "clips.json")) as fh:
        index = json.load(fh)
    out = []
    for c in index:
        with open(os.path.join(d, c["file"]), "rb") as fh:
            pcm = fh.read()
        pcm += b"\0" * (-len(pcm) % FRAME_BYTES)
        out.append((c, pcm))
    return out


# --------------------------------------------------------------------------
# One simulated call
# --------------------------------------------------------------------------


async def _connect(url):
    try:
        from websockets.asyncio.client import connect
    except ImportError:
        from websockets import connect
    return await connect(url, max_size=None, open_timeout=15, ping_interval=None, close_timeout=2)


class BotAudio:
    """Replays received bot audio through a browser-like player and finds stalls."""

    def __init__(self):
        self.playhead = None
        self.segments = []  # dicts: start, audio, stall, stalls, audible
        self.cur = None
        self.last_rx = 0.0  # arrival time of the latest bot audio

    def chunk(self, now, secs):
        self.last_rx = now
        if self.playhead is None or now > self.playhead + NEW_SEGMENT_GAP_S:
            self.cur = {"start": now, "audio": 0.0, "stall": 0.0, "stalls": 0, "audible": 0}
            self.segments.append(self.cur)
            self.playhead = now + JITTER_BUFFER_S
        elif now > self.playhead:
            gap = now - self.playhead
            self.cur["stall"] += gap
            self.cur["stalls"] += 1
            if gap >= AUDIBLE_STALL_S:
                self.cur["audible"] += 1
            self.playhead = now
        self.playhead += secs
        self.cur["audio"] += secs

    def first_start_after(self, t):
        for s in self.segments:
            if s["start"] >= t:
                return s["start"]
        return None

    def done_after(self, t, now):
        return self.first_start_after(t) is not None and now > self.playhead + BOT_DONE_GAP_S


async def one_call(cfg, clips, rng, stop_at):
    rec = {
        "t": time.time(),
        "ok": False,
        "error": None,
        "greeting": None,
        "replies": [],
        "no_reply": [],
        "barge": [],  # (time, seconds until the bot went quiet, or None)
        "heard": [],  # per spoken line: time, expected text, final transcripts
        "segments": [],
        "client_late": 0,
    }
    url = f"{cfg['url']}/agent/{cfg['org']}/{cfg['agent']}"
    t0 = time.time()
    try:
        ws = await _connect(url)
    except Exception as e:
        rec["error"] = f"connect: {type(e).__name__}"
        return rec
    rec["connect"] = time.time() - t0
    bot = BotAudio()
    closed = asyncio.Event()

    async def receiver():
        try:
            async for msg in ws:
                if isinstance(msg, (bytes, bytearray)):
                    kind, audio, rate, ch = dec_frame(bytes(msg))
                    if kind == "audio" and audio:
                        bot.chunk(time.time(), len(audio) / 2 / (rate or RATE) / (ch or 1))
                    elif (
                        kind == "message"
                        and isinstance(audio, dict)
                        and audio.get("type") == "user-transcription"
                        and rec["heard"]
                    ):
                        data = audio.get("data") or {}
                        if data.get("final") and data.get("text"):
                            rec["heard"][-1]["got"].append(str(data["text"]))
        except Exception:
            pass
        finally:
            closed.set()

    rtask = asyncio.create_task(receiver())
    try:
        await ws.send(
            enc_message(
                {
                    "label": "rtvi-ai",
                    "type": "client-ready",
                    "id": os.urandom(4).hex(),
                    "data": {"version": "1.0.0", "about": {"library": "bench_e2e_calls"}},
                }
            )
        )
        turns = cfg["turns"]
        phase, mark, deadline = "wait_bot", t0, t0 + GREETING_TIMEOUT_S
        turn, utt, pos, utt_end, pause_until = 0, None, 0, None, 0.0
        barge_after, barge_t = None, None  # planned offset into a reply; open barge-in
        next_t = time.perf_counter()
        while not closed.is_set():
            wall = time.time()
            if phase == "speak":
                frame = utt[pos : pos + FRAME_BYTES]
                pos += FRAME_BYTES
                if pos >= len(utt):
                    phase, utt_end = "wait_bot", wall + FRAME_MS / 1000
                    mark, deadline = utt_end, utt_end + REPLY_TIMEOUT_S
                    if rng.random() < cfg["barge_in"]:
                        barge_after = rng.uniform(0.6, 1.2)
            else:
                frame = SILENCE
            await ws.send(enc_audio(frame))

            if barge_t is not None:
                if wall - bot.last_rx > BARGE_STOP_GAP_S:
                    rec["barge"].append((barge_t, max(0.0, bot.last_rx - barge_t)))
                    barge_t = None
                elif wall - barge_t > BARGE_GIVE_UP_S:
                    rec["barge"].append((barge_t, None))
                    barge_t = None

            if phase == "wait_bot":
                first = bot.first_start_after(mark)
                if (
                    barge_after is not None
                    and first is not None
                    and wall >= first + barge_after
                    and turn < turns
                ):
                    # Talk over the bot's reply with the next line.
                    rec["replies"].append((first, first - utt_end))
                    meta, utt = clips[turn % len(clips)]
                    rec["heard"].append({"t": wall, "expected": meta.get("text", ""), "got": []})
                    pos, turn, phase = 0, turn + 1, "speak"
                    barge_after, barge_t = None, wall
                elif first is not None and bot.done_after(mark, wall):
                    if utt_end is None:
                        rec["greeting"] = (first, first - t0)
                    else:
                        rec["replies"].append((first, first - utt_end))
                    phase = "pause"
                elif wall > deadline:
                    if utt_end is None:
                        rec["error"] = "no greeting"
                        break
                    rec["no_reply"].append(wall)
                    phase = "pause"
                if phase == "pause":
                    if turn >= turns or wall > stop_at:
                        rec["ok"] = True
                        break
                    pause_until = wall + rng.uniform(0.3, 0.8)
            elif phase == "pause" and wall >= pause_until:
                meta, utt = clips[turn % len(clips)]
                rec["heard"].append({"t": wall, "expected": meta.get("text", ""), "got": []})
                pos, turn, phase = 0, turn + 1, "speak"

            next_t += FRAME_MS / 1000
            delay = next_t - time.perf_counter()
            if delay > 0:
                await asyncio.sleep(delay)
            elif delay < -0.1:
                rec["client_late"] += 1  # this client fell behind real time
                next_t = time.perf_counter()
        if closed.is_set() and not rec["ok"] and not rec["error"]:
            rec["error"] = "server closed"
    except Exception as e:
        rec["error"] = rec["error"] or f"{type(e).__name__}"
    finally:
        with contextlib.suppress(Exception):
            await ws.close()
        rtask.cancel()
    rec["segments"] = bot.segments
    rec["dur"] = time.time() - t0
    return rec


async def caller(cid, cfg, clips, start_at, stop_at, out):
    rng = random.Random(cid * 7919 + int(start_at))
    lang_clips = [c for c in clips if c[0]["lang"] in cfg["langs"]] or clips
    await asyncio.sleep(max(0.0, start_at + rng.uniform(0, cfg["stagger"]) - time.time()))
    failures = 0
    while time.time() < stop_at:
        shift = rng.randrange(len(lang_clips))
        order = lang_clips[shift:] + lang_clips[:shift]
        rec = await one_call(cfg, order, rng, stop_at)
        out.append(rec)
        # A refused or failed call is retried after a pause that grows with each
        # failure in a row (2 s, 4 s, ... up to 30 s). Redialling at once turns a
        # refusal into thousands of connection attempts a second.
        if rec["error"] or rec.get("dur", 99) < 5:
            failures += 1
            backoff = min(30.0, 2.0 * 2 ** (failures - 1)) * rng.uniform(0.8, 1.2)
            await asyncio.sleep(max(0.0, min(backoff, stop_at - time.time())))
        else:
            failures = 0


async def _lag_probe(samples, stop_at):
    while time.time() < stop_at:
        t = time.perf_counter()
        await asyncio.sleep(0.05)
        samples.append(time.perf_counter() - t - 0.05)


def worker(args):
    ids, cfg, clip_dir, start_at, stop_at = args
    clips = load_clips(clip_dir)
    out, lag = [], []

    async def main():
        probe = asyncio.create_task(_lag_probe(lag, stop_at))
        await asyncio.gather(*(caller(i, cfg, clips, start_at, stop_at, out) for i in ids))
        probe.cancel()

    asyncio.run(main())
    return out, lag


# --------------------------------------------------------------------------
# run
# --------------------------------------------------------------------------


_PUNCT = re.compile(r"[\"'.,!?;:()\[\]{}\-\u0964\u0965\u2018\u2019\u201c\u201d]")


def _words(text):
    return _PUNCT.sub(" ", text.lower()).split()


def _edits(ref, hyp):
    """Word-level Levenshtein distance."""
    prev = list(range(len(hyp) + 1))
    for i, r in enumerate(ref, 1):
        cur = [i] + [0] * len(hyp)
        for j, h in enumerate(hyp, 1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (r != h))
        prev = cur
    return prev[-1]


def wer(heard):
    """(word error rate, lines scored, lines with no transcript) over ``heard``."""
    edits = ref_words = empty = 0
    for h in heard:
        ref = _words(h["expected"])
        if not ref:
            continue
        hyp = _words(" ".join(h["got"]))
        empty += not hyp
        edits += _edits(ref, hyp)
        ref_words += len(ref)
    return (edits / ref_words if ref_words else None), len(heard), empty


def pct(xs, p):
    xs = sorted(x for x in xs if x is not None)
    if not xs:
        return None
    k = (len(xs) - 1) * p / 100
    lo, hi = int(k), min(int(k) + 1, len(xs) - 1)
    return xs[lo] + (xs[hi] - xs[lo]) * (k - lo)


def s(x, unit=""):
    return "-" if x is None else f"{x:.2f}{unit}"


def run(a):
    global FRAME_MS, FRAME_BYTES, SILENCE
    FRAME_MS = a.frame_ms
    FRAME_BYTES = RATE * FRAME_MS // 1000 * 2
    SILENCE = b"\0" * FRAME_BYTES
    clips = load_clips(a.clips)
    print(
        f"target {a.url}/agent/{a.org}/{a.agent}   clips {len(clips)}   "
        f"turns/call {a.turns}   caller frames {FRAME_MS} ms"
    )
    print(
        f"settle {a.settle:.0f}s + measure {a.duration:.0f}s per level, "
        f"{a.per_proc} callers per client process\n"
    )
    cols = (
        "calls",
        "started",
        "err",
        "greet p50",
        "p95",
        "replies",
        "reply p50",
        "p95",
        "no-reply",
        "stall ms p50",
        "p95",
        "stutter",
        "barge",
        "stop p50",
        "p95",
        "kept talking",
        "client",
    )
    widths = (6, 8, 6, 10, 6, 8, 10, 6, 9, 13, 6, 8, 6, 9, 6, 13, 7)
    print(" ".join(c.rjust(w) for c, w in zip(cols, widths, strict=True)))
    print("-" * (sum(widths) + len(widths)))
    report = {"url": a.url, "org": a.org, "agent": a.agent, "turns": a.turns, "levels": []}
    cfg = {
        "url": a.url.rstrip("/"),
        "org": a.org,
        "agent": a.agent,
        "turns": a.turns,
        "stagger": a.settle * 0.8,
        "langs": set(a.langs.split(",")),
        "barge_in": a.barge_in,
    }
    for n in [int(x) for x in a.levels.split(",")]:
        start_at = time.time() + 2
        t_meas0, t_meas1 = start_at + a.settle, start_at + a.settle + a.duration
        procs = max(1, -(-n // a.per_proc))
        chunks = [list(range(i, n, procs)) for i in range(procs)]
        with mp.get_context("fork").Pool(procs) as pool:
            res = pool.map(worker, [(c, cfg, a.clips, start_at, t_meas1) for c in chunks])
        allrec = [r for out, _ in res for r in out]

        def inwin(t, lo=t_meas0, hi=t_meas1):
            return lo <= t < hi

        calls = [r for r in allrec if inwin(r["t"])]  # calls dialled in the window
        lag = [x for _, lags in res for x in lags]
        errs = [r for r in calls if r["error"]]
        # every event counts by when it happened, whenever its call started
        greet = [
            g
            for r in allrec
            if r["greeting"] and inwin(r["greeting"][0])
            for g in [r["greeting"][1]]
        ]
        replies = [v for r in allrec for t, v in r["replies"] if inwin(t)]
        no_reply = sum(1 for r in allrec for t in r["no_reply"] if inwin(t))
        segs = [
            sg for r in allrec for sg in r["segments"] if sg["audio"] > 0.3 and inwin(sg["start"])
        ]
        stall_ms = [sg["stall"] * 1000 for sg in segs]
        audible = sum(1 for sg in segs if sg["audible"])
        barges = [v for r in allrec for t, v in r["barge"] if inwin(t)]
        stops = [v for v in barges if v is not None]
        kept = len(barges) - len(stops)
        late = sum(r["client_late"] for r in allrec)
        lag99 = pct(lag, 99)
        client = "OK" if (lag99 or 0) < 0.02 and late == 0 else "LATE"
        row = (
            n,
            len(calls),
            len(errs),
            s(pct(greet, 50)),
            s(pct(greet, 95)),
            len(replies),
            s(pct(replies, 50)),
            s(pct(replies, 95)),
            f"{no_reply / max(1, len(replies) + no_reply) * 100:.0f}%",
            "-" if not stall_ms else f"{pct(stall_ms, 50):.0f}",
            "-" if not stall_ms else f"{pct(stall_ms, 95):.0f}",
            f"{audible / max(1, len(segs)) * 100:.0f}%",
            len(barges),
            "-" if not stops else f"{pct(stops, 50):.2f}",
            "-" if not stops else f"{pct(stops, 95):.2f}",
            "-" if not barges else f"{kept / len(barges) * 100:.0f}%",
            client,
        )
        print(" ".join(str(c).rjust(w) for c, w in zip(row, widths, strict=True)), flush=True)
        if a.wer:
            rate, lines, empty = wer([h for r in allrec for h in r["heard"] if inwin(h["t"])])
            shown = "-" if rate is None else f"{rate * 100:.1f}%"
            print(f"       transcripts: WER {shown} over {lines} lines, {empty} with no transcript")
        if errs:
            from collections import Counter

            print("       errors:", dict(Counter(r["error"] for r in errs)))
        report["levels"].append(
            {
                "calls": n,
                "window": [t_meas0, t_meas1],
                "records": allrec,
                "client_lag_p99": lag99,
                "client_late": late,
            }
        )
        time.sleep(a.rest)
    print(
        f"\ngreet/reply in seconds. stall ms = player gaps per bot utterance. "
        f"stutter = share of bot utterances with a gap >= {AUDIBLE_STALL_S * 1000:.0f} ms. "
        f"client LATE = this load generator itself fell behind, "
        f"so that row is not trustworthy. stop = seconds from talking over the bot "
        f"to the bot going quiet; kept talking = still playing {BARGE_GIVE_UP_S:.0f} s later."
    )
    if a.out:
        with open(a.out, "w") as f:
            json.dump(report, f)
        print(f"raw: {a.out}")


def main():
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = ap.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("make-clips", help="synthesise caller utterances with the TTS server")
    m.add_argument("--tts-url", required=True, help="base URL serving POST /v1/audio/speech")
    m.add_argument("--model", default="maya2-native")
    m.add_argument("--voice", default="Ahana")
    m.add_argument("--langs", default="en")
    m.add_argument("--tts-rate", type=int, default=24000, help="TTS output rate if no header says")
    m.add_argument("--out", required=True)
    r = sub.add_parser("run", help="the load test")
    r.add_argument("--url", default="ws://localhost:7860", help="runtime websocket base")
    r.add_argument("--org", required=True)
    r.add_argument("--agent", required=True)
    r.add_argument("--clips", required=True)
    r.add_argument("--langs", default="en")
    r.add_argument("--levels", default="1,10,20,40,60,80,100")
    r.add_argument("--turns", type=int, default=4, help="caller utterances per call")
    r.add_argument("--settle", type=float, default=30)
    r.add_argument("--duration", type=float, default=90)
    r.add_argument("--rest", type=float, default=15, help="idle seconds between levels")
    r.add_argument("--per-proc", type=int, default=10, help="callers per client process")
    r.add_argument(
        "--frame-ms", type=int, default=20, help="caller audio frame size; browsers send 20 ms"
    )
    r.add_argument(
        "--barge-in",
        type=float,
        default=0.0,
        help="share of bot replies the caller talks over (0-1)",
    )
    r.add_argument(
        "--wer",
        action="store_true",
        help="score final user transcripts against the clips' text (real STT only)",
    )
    r.add_argument("--out")
    a = ap.parse_args()
    make_clips(a) if a.cmd == "make-clips" else run(a)


if __name__ == "__main__":
    main()
