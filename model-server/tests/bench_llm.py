#!/usr/bin/env python3
"""Latency and throughput bench for the LLM slot (any OpenAI-compatible
/v1/chat/completions endpoint, e.g. vLLM serving Gemma).

Standard library only, so it runs in a bare python image beside the model.

What it measures, per concurrency level N (N requests started together):
  ttft    time to the first token of any kind (incl. reasoning)
  ttfc    time to the first *spoken* token (delta.content) -- what TTS waits on
  tps     decode speed of one stream, tokens/s after the first token
  total   whole request
  agg     all output tokens of the round / wall time of the round

Requests are shaped like voice-agent turns: short system prompt, one caller
turn, a short reply (max_tokens 120 by default).

    python bench_llm.py                        # probes localhost:8003/8000/8080
    python bench_llm.py --url http://llm:8003 --levels 1,2,4,8,16
"""

import argparse
import json
import statistics
import sys
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

SYSTEM = (
    "You are a friendly phone assistant for a bank's customer support line. "
    "Answer in one or two short spoken sentences, in the caller's language. "
    "No lists, no markdown, no emojis."
)

PROMPTS = [
    "Hi, I want to check why my debit card was declined at a shop today.",
    "मेरा अकाउंट बैलेंस कितना है, और पिछले हफ्ते कितने पैसे कटे?",
    "Can you tell me how to change the phone number linked to my account?",
    "मुझे नया चेकबुक चाहिए, कितने दिन में आएगा?",
    "I was charged twice for the same UPI payment, what should I do?",
    "Loan ka EMI date change ho sakta hai kya? Mujhe 5 tareekh se 10 karni hai.",
    "என் கார்டு தொலைந்துவிட்டது, அதை எப்படி பிளாக் செய்வது?",
    "What documents do I need to open a savings account for my daughter?",
]


def get_json(url, timeout=5):
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return json.loads(r.read())


def find_base(candidates):
    for base in candidates:
        try:
            get_json(base.rstrip("/") + "/v1/models", timeout=3)
            return base.rstrip("/")
        except Exception:
            continue
    return None


def one_request(base, model, prompt, max_tokens, timeout, start_evt=None):
    body = {
        "model": model,
        "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": prompt}],
        "max_tokens": max_tokens,
        "temperature": 0.7,
        "stream": True,
        "stream_options": {"include_usage": True},
    }
    req = urllib.request.Request(
        base + "/v1/chat/completions",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
    )
    if start_evt is not None:
        start_evt.wait()
    t0 = time.perf_counter()
    first = first_content = last = None
    chunks, usage, text = 0, None, []
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            for raw in r:
                line = raw.decode("utf-8", "replace").strip()
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                ev = json.loads(data)
                if ev.get("usage"):
                    usage = ev["usage"]
                for ch in ev.get("choices") or []:
                    d = ch.get("delta") or {}
                    c = d.get("content")
                    rc = d.get("reasoning_content") or d.get("reasoning")
                    if c or rc:
                        now = time.perf_counter()
                        if first is None:
                            first = now
                        if c and first_content is None:
                            first_content = now
                        last = now
                        chunks += 1
                        if c:
                            text.append(c)
    except urllib.error.HTTPError as e:
        return {"ok": False, "error": f"HTTP {e.code}: {e.read()[:200]!r}"}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"[:200]}
    end = time.perf_counter()
    if first is None:
        return {"ok": False, "error": "stream ended with no tokens"}
    out_tokens = (usage or {}).get("completion_tokens") or chunks
    decode = last - first
    return {
        "ok": True,
        "ttft": first - t0,
        "ttfc": (first_content - t0) if first_content else None,
        "total": end - t0,
        "out_tokens": out_tokens,
        "in_tokens": (usage or {}).get("prompt_tokens"),
        "tps": (out_tokens - 1) / decode if decode > 0 and out_tokens > 1 else None,
        "text": "".join(text),
    }


def pct(xs, p):
    xs = sorted(x for x in xs if x is not None)
    if not xs:
        return None
    k = (len(xs) - 1) * p / 100
    lo, hi = int(k), min(int(k) + 1, len(xs) - 1)
    return xs[lo] + (xs[hi] - xs[lo]) * (k - lo)


def run_level(base, model, n, rounds, max_tokens, timeout):
    results, aggs = [], []
    for r in range(rounds):
        start = threading.Event()
        with ThreadPoolExecutor(max_workers=n) as pool:
            futs = [
                pool.submit(
                    one_request,
                    base,
                    model,
                    PROMPTS[(r * n + i) % len(PROMPTS)],
                    max_tokens,
                    timeout,
                    start,
                )
                for i in range(n)
            ]
            time.sleep(0.05)  # let every thread reach the barrier
            t0 = time.perf_counter()
            start.set()
            batch = [f.result() for f in futs]
            wall = time.perf_counter() - t0
        results += batch
        toks = sum(b["out_tokens"] for b in batch if b["ok"])
        aggs.append(toks / wall if wall > 0 else 0)
        time.sleep(1)
    return results, statistics.mean(aggs)


def fmt_ms(x):
    return "   -  " if x is None else f"{x * 1000:6.0f}"


def main():
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--url", help="base URL; default probes localhost:8003, :8000, :8080")
    ap.add_argument("--model", help="model name; default is the first at /v1/models")
    ap.add_argument("--levels", default="1,2,4,8", help="concurrency levels (default 1,2,4,8)")
    ap.add_argument("--rounds", type=int, default=3)
    ap.add_argument("--max-tokens", type=int, default=120)
    ap.add_argument("--timeout", type=float, default=60)
    ap.add_argument(
        "--ttfc-budget",
        type=float,
        default=0.5,
        help="p95 seconds to first spoken token that still counts as a pass",
    )
    ap.add_argument("--out", help="write raw results as JSON to this file")
    a = ap.parse_args()

    base = (
        a.url.rstrip("/")
        if a.url
        else find_base(["http://localhost:8003", "http://localhost:8000", "http://localhost:8080"])
    )
    if not base:
        sys.exit("No /v1/models answered on localhost:8003/8000/8080; pass --url.")
    model = a.model or get_json(base + "/v1/models")["data"][0]["id"]
    levels = [int(x) for x in a.levels.split(",")]
    print(f"endpoint {base}   model {model}   max_tokens {a.max_tokens}   rounds {a.rounds}\n")

    print("warm-up ...", end=" ", flush=True)
    for p in PROMPTS[:3]:
        w = one_request(base, model, p, a.max_tokens, a.timeout)
        if not w["ok"]:
            sys.exit(f"\nwarm-up request failed: {w['error']}")
    print("done")
    print(f"sample reply: {w['text'].strip()[:200]!r}\n")

    hdr = (
        f"{'N':>4} {'ok':>7} {'ttft p50':>9} {'ttfc p50':>9} {'ttfc p95':>9} "
        f"{'total p50':>10} {'total p95':>10} {'tok/s/str':>10} {'agg tok/s':>10}  verdict"
    )
    print(hdr)
    print("-" * len(hdr))
    report = {"endpoint": base, "model": model, "max_tokens": a.max_tokens, "levels": []}
    for n in levels:
        res, agg = run_level(base, model, n, a.rounds, a.max_tokens, a.timeout)
        ok = [r for r in res if r["ok"]]
        errs = [r["error"] for r in res if not r["ok"]]
        ttfc = [r["ttfc"] if r["ttfc"] is not None else r["ttft"] for r in ok]
        p95c = pct(ttfc, 95)
        verdict = "PASS" if not errs and p95c is not None and p95c <= a.ttfc_budget else "FAIL"
        print(
            f"{n:>4} {len(ok):>3}/{len(res):<3} {fmt_ms(pct([r['ttft'] for r in ok], 50)):>9} "
            f"{fmt_ms(pct(ttfc, 50)):>9} {fmt_ms(p95c):>9} "
            f"{fmt_ms(pct([r['total'] for r in ok], 50)):>10} "
            f"{fmt_ms(pct([r['total'] for r in ok], 95)):>10} "
            f"{(pct([r['tps'] for r in ok], 50) or 0):>10.1f} {agg:>10.1f}  {verdict}",
            flush=True,
        )
        for e in sorted(set(errs))[:3]:
            print(f"       error: {e}")
        report["levels"].append({"n": n, "agg_tps": agg, "results": res})

    print(
        "\ntimes in ms. verdict = no errors and p95 time-to-first-spoken-token "
        f"<= {a.ttfc_budget * 1000:.0f} ms"
    )
    if a.out:
        with open(a.out, "w") as f:
            json.dump(report, f, ensure_ascii=False, indent=1)
        print(f"raw results: {a.out}")


if __name__ == "__main__":
    main()
