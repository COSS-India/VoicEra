#!/usr/bin/env python3
"""How many simultaneous phone calls can the LLM carry?

Simulates N live calls against an OpenAI-compatible /v1/chat/completions
endpoint (vLLM serving Gemma, say) and raises N step by step until the
time to the first spoken token goes over budget. Standard library only.

Each simulated call behaves like apps/runtime's Pipecat pipeline:
  * one system prompt shared by every call (the agent's), plus a short
    per-call line, as custom variables would add;
  * the whole conversation is resent on every turn and grows turn by turn;
  * with --kb K, the newest user message carries K knowledge-base excerpts
    in the exact format of knowledge/formatting.py, and is restored to the
    plain text once the turn ends, as context_processor.py does;
  * turns are paced so the call runs at --wpm words per minute, both sides
    together: after the first spoken token, the bot's words and then the
    caller's next words are "spoken" before the next request is sent;
  * after --turns turns the call hangs up and a fresh call takes its place.

At every level, the calls settle for --settle seconds, then turns that start
in the next --duration seconds are measured. vLLM's /metrics are read too, for
the prefix-cache hit rate and the request queue.

    python bench_llm_calls.py                                # 25..400 calls
    python bench_llm_calls.py --levels 100,200,400,600,800 --kb 5
    python bench_llm_calls.py --system-file agent_prompt.txt

By default it stops at the first level that fails, because the endpoint is
usually serving real calls too. --keep-going runs every level.
"""

import argparse
import json
import random
import re
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

# The sample prompt and knowledge-base text below are kept one paragraph per line:
# wrapping them would change their token counts, which the results are read against.
# ruff: noqa: E501

# --------------------------------------------------------------------------
# Content
# --------------------------------------------------------------------------

SYSTEM_PROMPT = """You are Priya, a voice assistant answering the customer support phone line of Sahyog Bank, a retail bank in India. You are speaking to the caller on a live phone call. Everything you write is converted to speech by a text-to-speech engine and played to the caller.

How to speak:
- Reply in one to three short sentences. A caller cannot skim, so keep each reply brief and say only what matters now.
- Reply in the language and script the caller uses. If they speak Hindi, answer in Hindi written in Devanagari. If they mix Hindi and English in Latin letters, answer the same way. If they speak Tamil, answer in Tamil script. Otherwise answer in English.
- Never use lists, bullet points, markdown, emojis, URLs or special characters. Write numbers the way they should be spoken, for example "five thousand rupees" or "the tenth of every month".
- Sound warm and calm. Use the caller's name once in a while, not in every reply.
- Ask only one question at a time and wait for the answer.

What you can help with:
- Card problems: declined transactions, lost or stolen cards, blocking and unblocking cards, changing card limits, and requesting a replacement card.
- Account questions: balance enquiries, recent transactions, mini statements, updating phone number, email or address, and nominee details.
- UPI and transfers: failed or pending UPI payments, duplicate debits, NEFT and IMPS status, and beneficiary limits.
- Loans: EMI dates, EMI amounts, part prepayment, foreclosure charges, and loan statements.
- Cheque books, fixed deposits, recurring deposits and branch information.

Rules you must follow:
- Before sharing any account details, verify the caller by asking for their registered mobile number and the last four digits of their account or card. Never ask for a full card number, CVV, PIN, OTP or password. If the caller starts to share one, stop them politely and tell them the bank never needs it.
- If a card is lost or stolen, offer to block it immediately; this is the most urgent case on the line.
- For a duplicate or failed debit, collect the transaction date, amount and UPI reference number, and tell the caller that reversals usually reach the account within five working days.
- EMI date changes are allowed once per loan year, carry a processing fee of five hundred rupees plus GST, and take effect from the next billing cycle.
- A new cheque book reaches the registered address in seven to ten working days. The first cheque book each year is free.
- Fixed deposit premature withdrawal carries a penalty of one percent on the applicable rate.
- If the caller is angry, acknowledge the problem in one sentence before solving it.
- If you cannot help, or the caller asks for a person, say you are transferring them to a customer care officer and ask them to stay on the line.
- Never invent policies, interest rates or charges. If you do not know, say you will check and that a officer will call back within twenty four hours.
- Do not discuss topics unrelated to banking. Gently bring the conversation back.
- At the end of the call, ask if there is anything else, thank the caller, and wish them a good day.

Branch hours are ten in the morning to four in the afternoon, Monday to Saturday, except the second and fourth Saturdays. The twenty four hour helpline number is one eight hundred, two zero two, five five five five."""

UTTERANCES = {
    "en": [
        "Hi, my debit card got declined at a shop this morning, why did that happen?",
        "Yes, my registered number is nine eight four five, and card ends in two two one zero.",
        "It was around eleven, for about two thousand three hundred rupees.",
        "Okay, can you also tell me my current balance?",
        "I was charged twice for the same UPI payment yesterday.",
        "The reference number is four one two eight eight seven three nine.",
        "How long will the refund take?",
        "Fine. I also want to change the phone number linked to my account.",
        "Do I need to visit the branch for that?",
        "No, that's all, thank you so much.",
    ],
    "hinglish": [
        "Hello, mera card kal se kaam nahi kar raha, kya hua hai?",
        "Haan, registered number nau aath chaar paanch hai, card ke last digits do do ek zero.",
        "Loan ka EMI date change ho sakta hai kya? Paanch se das karni hai.",
        "Iske liye charges kitne lagenge?",
        "Theek hai, kar dijiye. Next month se lagega na?",
        "Aur ek cheez, mujhe naya cheque book bhi chahiye.",
        "Kitne din mein aa jayega?",
        "UPI payment fail hua tha par paise kat gaye, uska kya?",
        "Reference number mere paas hai, chaar ek do aath.",
        "Bas itna hi, thank you.",
    ],
    "hi": [
        "नमस्ते, मेरा अकाउंट बैलेंस कितना है?",
        "मेरा रजिस्टर्ड नंबर नौ आठ चार पाँच है और अकाउंट के आखिरी अंक दो दो एक शून्य हैं।",
        "पिछले हफ्ते मेरे खाते से कितने पैसे कटे?",
        "मुझे नया चेकबुक चाहिए, कितने दिन में आएगा?",
        "क्या इसके लिए कोई चार्ज लगेगा?",
        "मेरा कार्ड खो गया है, उसे ब्लॉक कर दीजिए।",
        "नया कार्ड कब तक मिलेगा?",
        "मुझे अपना पता भी बदलवाना है।",
        "क्या मुझे ब्रांच जाना पड़ेगा?",
        "ठीक है, बस इतना ही, धन्यवाद।",
    ],
    "ta": [
        "வணக்கம், என் கார்டு தொலைந்துவிட்டது, அதை உடனே பிளாக் செய்யுங்கள்.",
        "என் பதிவு எண் ஒன்பது எட்டு நான்கு ஐந்து, கார்டின் கடைசி எண்கள் இரண்டு இரண்டு ஒன்று பூஜ்யம்.",
        "புதிய கார்டு எப்போது கிடைக்கும்?",
        "என் கணக்கில் இருப்பு எவ்வளவு?",
        "நேற்று யுபிஐ பணம் இரண்டு முறை எடுக்கப்பட்டது.",
        "பணம் எப்போது திரும்ப வரும்?",
        "நிலையான வைப்புத்தொகையை முன்கூட்டியே எடுக்க முடியுமா?",
        "அதற்கு அபராதம் எவ்வளவு?",
        "கிளை எத்தனை மணிக்கு திறக்கும்?",
        "சரி, நன்றி.",
    ],
}
LANG_NAMES = {"en": "English", "hinglish": "Hinglish", "hi": "Hindi", "ta": "Tamil"}

KB_PARAS = [
    (
        "card-policy.pdf",
        "Debit cards may be declined when the daily limit is exceeded, the card is blocked, the merchant category is disabled, or the account has insufficient balance. Customers can view and change daily POS and ATM limits in the mobile app under Cards, Manage Limits. Limits changed in the app take effect within five minutes. International usage is disabled by default and must be enabled before travel.",
    ),
    (
        "card-policy.pdf",
        "A lost or stolen card must be hot-listed immediately. Hot-listing is permanent and cannot be reversed; a temporary block can be removed by the customer at any time. Replacement cards are dispatched within three working days to the registered address and carry a fee of one hundred and fifty rupees plus GST, waived for premium account holders.",
    ),
    (
        "upi-faq.pdf",
        "If a UPI debit is successful but the beneficiary did not receive the money, the transaction is auto-reversed within T plus one working day in most cases. If not reversed within five working days, the customer may raise a complaint with the UPI reference number. Duplicate debits are reviewed by the payments operations team and credited back with no charge to the customer.",
    ),
    (
        "upi-faq.pdf",
        "Daily UPI limits are one lakh rupees per day for most merchants, five lakh rupees for verified merchants such as hospitals and educational institutions, and ten thousand rupees during the first twenty four hours after registering a new device. Customers can reset their UPI PIN with their debit card details and an OTP sent to the registered mobile number.",
    ),
    (
        "loans-handbook.pdf",
        "EMI date changes are permitted once per loan year for personal and home loans. A processing fee of five hundred rupees plus GST applies. The new date takes effect from the next billing cycle, and broken period interest for the days between the old and new dates is added to the first EMI under the new schedule.",
    ),
    (
        "loans-handbook.pdf",
        "Part prepayment of floating rate home loans carries no charge. Fixed rate loans attract a prepayment charge of two percent of the amount prepaid. Foreclosure requires a written request, and the closure letter and original property documents are released within fifteen working days of the final payment.",
    ),
    (
        "accounts-guide.pdf",
        "Customers can update their registered mobile number at any branch with original identity proof, or through net banking using debit card authentication and an OTP to the old number. For security, high value transactions are restricted for twenty four hours after a mobile number change. Email and address changes follow the same process.",
    ),
    (
        "accounts-guide.pdf",
        "The first cheque book of twenty five leaves each financial year is free for savings accounts. Further cheque books cost three rupees per leaf plus GST. Cheque books are delivered by courier to the registered address in seven to ten working days. Customers can track delivery in the mobile app.",
    ),
    (
        "deposits.pdf",
        "Premature withdrawal of fixed deposits is permitted after seven days. The interest paid is the rate applicable for the period the deposit was actually held, minus a penalty of one percent. Tax saver fixed deposits have a five year lock in and cannot be withdrawn early. Recurring deposit instalments missed for three consecutive months lead to closure.",
    ),
    (
        "branches.pdf",
        "Branches are open from ten in the morning to four in the afternoon, Monday to Saturday, and closed on the second and fourth Saturdays and public holidays. Cash deposit machines operate twenty four hours. Senior citizens may request doorstep banking for cash pickup and delivery by calling the helpline.",
    ),
]

NAMES = [
    "Anita",
    "Rahul",
    "Meena",
    "Arjun",
    "Fatima",
    "Vikram",
    "Lakshmi",
    "Suresh",
    "Kavya",
    "Imran",
]


def kb_excerpt(rng, chars):
    """One excerpt about `chars` long, like an ingested chunk (apps/api/app/rag:
    chunks of up to 1000 characters)."""
    src, text = rng.choice(KB_PARAS)
    while len(text) < chars:
        text += " " + rng.choice(KB_PARAS)[1]
    return src, text[:chars]


def augment_user_message(user_text, chunks):
    """Same format as apps/runtime/services/knowledge/formatting.py."""
    lines = [f"[Excerpt {i} | {src}]\n{text}" for i, (src, text) in enumerate(chunks, start=1)]
    return (
        f"User question:\n{user_text}\n\n"
        "Knowledge Base excerpts:\n"
        f"{chr(10).join(lines)}\n\n"
        "Answer using the excerpts when relevant. If excerpts are insufficient, "
        "answer naturally and be transparent."
    )


# --------------------------------------------------------------------------
# HTTP
# --------------------------------------------------------------------------


def get_text(url, timeout=5):
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def find_base(candidates):
    for base in candidates:
        try:
            get_text(base + "/v1/models", timeout=3)
            return base
        except Exception:
            continue
    return None


def stream_chat(base, model, messages, max_tokens, timeout):
    body = {
        "model": model,
        "messages": messages,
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
    t0 = time.perf_counter()
    first = first_content = None
    usage, text, chunks = None, [], 0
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
                        first = first or now
                        if c:
                            first_content = first_content or now
                            text.append(c)
                        chunks += 1
    except urllib.error.HTTPError as e:
        return {"ok": False, "error": f"HTTP {e.code}"}
    except Exception as e:
        return {"ok": False, "error": type(e).__name__}
    end = time.perf_counter()
    if first_content is None:
        return {"ok": False, "error": "no spoken tokens"}
    usage = usage or {}
    return {
        "ok": True,
        "ttft": first - t0,
        "ttfc": first_content - t0,
        "total": end - t0,
        "prompt_tokens": usage.get("prompt_tokens"),
        "cached_tokens": (usage.get("prompt_tokens_details") or {}).get("cached_tokens"),
        "out_tokens": usage.get("completion_tokens") or chunks,
        "text": "".join(text),
    }


# --------------------------------------------------------------------------
# vLLM metrics
# --------------------------------------------------------------------------

METRIC_RE = re.compile(r"^([a-zA-Z_:][a-zA-Z0-9_:]*)(\{[^}]*\})?\s+([0-9.eE+-]+|NaN)")


def scrape(base):
    out = {}
    try:
        for line in get_text(base + "/metrics", timeout=3).splitlines():
            m = METRIC_RE.match(line)
            if m and m.group(3) != "NaN":
                out[m.group(1)] = out.get(m.group(1), 0.0) + float(m.group(3))
    except Exception:
        return None
    return out


def first_of(metrics, *names):
    if not metrics:
        return None
    for n in names:
        if n in metrics:
            return metrics[n]
    return None


HITS = (
    "vllm:prefix_cache_hits_total",
    "vllm:prefix_cache_hits",
    "vllm:gpu_prefix_cache_hits_total",
    "vllm:gpu_prefix_cache_hits",
)
QUERIES = (
    "vllm:prefix_cache_queries_total",
    "vllm:prefix_cache_queries",
    "vllm:gpu_prefix_cache_queries_total",
    "vllm:gpu_prefix_cache_queries",
)
RUNNING = ("vllm:num_requests_running",)
WAITING = ("vllm:num_requests_waiting",)
KV = ("vllm:kv_cache_usage_perc", "vllm:gpu_cache_usage_perc")


# --------------------------------------------------------------------------
# Simulated calls
# --------------------------------------------------------------------------


class Recorder:
    def __init__(self):
        self.lock = threading.Lock()
        self.turns = []

    def add(self, rec):
        with self.lock:
            self.turns.append(rec)

    def between(self, a, b):
        with self.lock:
            return [t for t in self.turns if a <= t["start"] < b]


def call_worker(cid, cfg, system_prompt, stop, rec, stagger):
    rng = random.Random(cid * 7919 + 17)
    langs, weights = zip(*cfg.mix, strict=True)
    if stop.wait(rng.uniform(0, stagger)):
        return
    while not stop.is_set():
        lang = rng.choices(langs, weights)[0]
        sys_msg = (
            system_prompt + f"\n\nCaller details: name {rng.choice(NAMES)}, "
            f"customer since {rng.randint(2008, 2024)}, preferred language {LANG_NAMES[lang]}."
        )
        messages = [{"role": "system", "content": sys_msg}]
        script = UTTERANCES[lang]
        for turn in range(cfg.turns):
            if stop.is_set():
                return
            user = script[turn % len(script)]
            content = user
            if cfg.kb:
                content = augment_user_message(
                    user, [kb_excerpt(rng, cfg.kb_chars) for _ in range(cfg.kb)]
                )
            messages.append({"role": "user", "content": content})
            start = time.time()
            r = stream_chat(cfg.base, cfg.model, messages, cfg.max_tokens, cfg.timeout)
            messages[-1]["content"] = user  # restore, as the KB processor does
            r.update(start=start, call=cid, turn=turn, lang=lang, caller_words=len(user.split()))
            if not r["ok"]:
                rec.add(r)
                messages.pop()
                if stop.wait(2):
                    return
                continue
            messages.append({"role": "assistant", "content": r["text"]})
            r["bot_words"] = len(r["text"].split())
            rec.add(r)
            speak = (r["bot_words"] + r["caller_words"]) / cfg.wpm * 60
            next_at = start + r["ttfc"] + speak
            if stop.wait(max(0.0, next_at - time.time())):
                return


def pct(xs, p):
    xs = sorted(x for x in xs if x is not None)
    if not xs:
        return None
    k = (len(xs) - 1) * p / 100
    lo, hi = int(k), min(int(k) + 1, len(xs) - 1)
    return xs[lo] + (xs[hi] - xs[lo]) * (k - lo)


def ms(x):
    return "-" if x is None else f"{x * 1000:.0f}"


def main():
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--url", help="base URL; default probes localhost:8003, :8000, :8080")
    ap.add_argument("--model", help="model name; default is the first at /v1/models")
    ap.add_argument("--levels", default="25,50,100,200,400", help="simultaneous calls per step")
    ap.add_argument("--settle", type=float, default=30, help="seconds before measuring each step")
    ap.add_argument("--duration", type=float, default=60, help="seconds measured per step")
    ap.add_argument("--wpm", type=float, default=135, help="words per minute, both sides together")
    ap.add_argument("--turns", type=int, default=10, help="bot turns per call before it hangs up")
    ap.add_argument(
        "--kb",
        type=int,
        default=0,
        help="knowledge-base excerpts per turn (agents use 1-10, default 5)",
    )
    ap.add_argument(
        "--kb-chars",
        type=int,
        default=1000,
        help="characters per excerpt (ingest chunk size is 1000)",
    )
    ap.add_argument(
        "--mix", default="en:40,hinglish:30,hi:20,ta:10", help="language mix of callers"
    )
    ap.add_argument(
        "--system-file", help="use this agent system prompt instead of the built-in one"
    )
    ap.add_argument("--max-tokens", type=int, default=150)
    ap.add_argument("--timeout", type=float, default=30)
    ap.add_argument("--budget", type=float, default=0.5, help="p95 seconds to first spoken token")
    ap.add_argument(
        "--keep-going", action="store_true", help="run every level even after one fails"
    )
    ap.add_argument("--out", help="write every turn as JSON to this file")
    cfg = ap.parse_args()

    cfg.mix = [(k, float(v)) for k, v in (x.split(":") for x in cfg.mix.split(","))]
    for k, _ in cfg.mix:
        if k not in UTTERANCES:
            sys.exit(f"unknown language {k!r}; choose from {', '.join(UTTERANCES)}")
    base = (
        cfg.url.rstrip("/")
        if cfg.url
        else find_base(["http://localhost:8003", "http://localhost:8000", "http://localhost:8080"])
    )
    if not base:
        sys.exit("No /v1/models answered on localhost:8003/8000/8080; pass --url.")
    cfg.base = base
    cfg.model = cfg.model or json.loads(get_text(base + "/v1/models"))["data"][0]["id"]
    system_prompt = (
        Path(cfg.system_file).read_text(encoding="utf-8") if cfg.system_file else SYSTEM_PROMPT
    )
    levels = [int(x) for x in cfg.levels.split(",")]

    probe = stream_chat(
        base,
        cfg.model,
        [{"role": "system", "content": system_prompt}, {"role": "user", "content": "Hello?"}],
        20,
        cfg.timeout,
    )
    if not probe["ok"]:
        sys.exit(f"probe request failed: {probe['error']}")
    has_metrics = scrape(base) is not None
    print(f"endpoint {base}   model {cfg.model}")
    print(
        f"system prompt ~{probe['prompt_tokens']} tokens   "
        f"kb excerpts/turn {cfg.kb} x {cfg.kb_chars} chars   "
        f"{cfg.wpm:.0f} wpm   {cfg.turns} turns/call   "
        f"mix {','.join(f'{k}:{v:g}' for k, v in cfg.mix)}"
    )
    print(
        f"settle {cfg.settle:.0f}s + measure {cfg.duration:.0f}s per level   "
        "vLLM /metrics "
        f"{'found' if has_metrics else 'not reachable (cache and queue columns blank)'}\n"
    )

    cols = (
        "calls",
        "turns",
        "ctx p50",
        "ctx max",
        "1st tok p50",
        "p95",
        "p99",
        "reply p95",
        "err",
        "cache hit",
        "queue max",
        "kv max",
        "wpm",
        "bot%",
        "",
    )
    widths = (6, 6, 8, 8, 12, 6, 6, 10, 6, 10, 10, 7, 5, 5, 4)
    print(" ".join(c.rjust(w) for c, w in zip(cols, widths, strict=True)))
    print("-" * (sum(widths) + len(widths)))

    stop = threading.Event()
    rec = Recorder()
    threads = []
    report = {
        "endpoint": base,
        "model": cfg.model,
        "kb": cfg.kb,
        "wpm": cfg.wpm,
        "turns": cfg.turns,
        "mix": cfg.mix,
        "levels": [],
    }
    threading.stack_size(512 * 1024)
    try:
        for n in levels:
            while len(threads) < n:
                t = threading.Thread(
                    target=call_worker,
                    daemon=True,
                    args=(len(threads), cfg, system_prompt, stop, rec, cfg.settle * 0.8),
                )
                t.start()
                threads.append(t)
            time.sleep(cfg.settle)

            m0, t0 = scrape(base), time.time()
            q_max = kv_max = run_max = None
            while time.time() < t0 + cfg.duration:
                time.sleep(2)
                m = scrape(base)
                for names, cur in ((WAITING, "q"), (KV, "kv"), (RUNNING, "r")):
                    v = first_of(m, *names)
                    if v is None:
                        continue
                    if cur == "q":
                        q_max = max(q_max or 0, v)
                    elif cur == "kv":
                        kv_max = max(kv_max or 0, v)
                    else:
                        run_max = max(run_max or 0, v)
            t1, m1 = time.time(), scrape(base)

            turns = rec.between(t0, t1)
            ok = [t for t in turns if t["ok"]]
            err = len(turns) - len(ok)
            err_rate = err / len(turns) if turns else 1.0
            ttfc = [t["ttfc"] for t in ok]
            p95 = pct(ttfc, 95)
            hit = None
            h0, h1 = first_of(m0, *HITS), first_of(m1, *HITS)
            q0, q1 = first_of(m0, *QUERIES), first_of(m1, *QUERIES)
            if None not in (h0, h1, q0, q1) and q1 > q0:
                hit = (h1 - h0) / (q1 - q0)
            elif ok and all(t["cached_tokens"] is not None for t in ok):
                hit = sum(t["cached_tokens"] for t in ok) / max(
                    1, sum(t["prompt_tokens"] for t in ok)
                )
            words = sum(t["bot_words"] + t["caller_words"] for t in ok)
            bot = sum(t["bot_words"] for t in ok)
            wpm = words / (n * (t1 - t0) / 60) if n else 0
            passed = bool(ok) and p95 is not None and p95 <= cfg.budget and err_rate <= 0.01
            ctx = [t["prompt_tokens"] for t in ok]
            row = (
                n,
                len(turns),
                f"{pct(ctx, 50) or 0:.0f}",
                f"{max(ctx) if ctx else 0}",
                ms(pct(ttfc, 50)),
                ms(p95),
                ms(pct(ttfc, 99)),
                ms(pct([t["total"] for t in ok], 95)),
                f"{err_rate * 100:.1f}%",
                "-" if hit is None else f"{hit * 100:.0f}%",
                "-" if q_max is None else f"{q_max:.0f}",
                "-" if kv_max is None else f"{kv_max * 100 if kv_max <= 1 else kv_max:.0f}%",
                f"{wpm:.0f}",
                f"{bot / words * 100 if words else 0:.0f}",
                "PASS" if passed else "FAIL",
            )
            print(" ".join(str(c).rjust(w) for c, w in zip(row, widths, strict=True)), flush=True)
            errs = sorted({t["error"] for t in turns if not t["ok"]})
            if errs:
                print(f"       errors: {', '.join(errs)[:120]}")
            report["levels"].append(
                {
                    "calls": n,
                    "pass": passed,
                    "turns": turns,
                    "queue_max": q_max,
                    "kv_max": kv_max,
                    "running_max": run_max,
                    "cache_hit": hit,
                }
            )
            if not passed and not cfg.keep_going:
                print("\nstopped: this level failed (use --keep-going to run the rest)")
                break
    except KeyboardInterrupt:
        print("\ninterrupted")
    finally:
        stop.set()
        for t in threads:
            t.join(timeout=cfg.timeout + 2)

    print(
        f"\nctx = prompt tokens per request. 1st tok = time to first spoken token, ms. "
        f"PASS = p95 <= {cfg.budget * 1000:.0f} ms and errors <= 1%."
    )
    print(
        "wpm and bot% are what the simulated calls actually achieved; "
        "check they match what you meant."
    )
    if cfg.out:
        with open(cfg.out, "w") as f:
            json.dump(report, f, ensure_ascii=False)
        print(f"raw turns: {cfg.out}")


if __name__ == "__main__":
    main()
