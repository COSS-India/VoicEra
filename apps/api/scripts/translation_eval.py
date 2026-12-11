"""Live check of transcript translation against QA's reported mistranslations.

Sends real transcripts (prompt examples, held-out, QA's 10 Dec retest, live
11 Dec calls) through translate_transcript() using the org's configured LLM
provider (four completions per run; RUNS=n repeats) and checks each line
for the expected English. Unit tests only check the prompt text; this checks
what the model actually returns.

    docker exec -w /app -e PYTHONPATH=/app -e ORG_ID=<org_id> voicera_oss_api python scripts/translation_eval.py
"""

import os
import sys

from app.services.translation_service import _SYSTEM_PROMPT, translate_transcript

PROMPT_EXAMPLES = """call_id=eval
---
[2026-10-19T09:00:00.000+00:00] assistant: Namaste, VoicEra se bol raha hoon
[2026-10-19T09:00:05.000+00:00] user: हलो नमस्ते
[2026-10-19T09:00:08.000+00:00] assistant: जी, कृपया बताएं कि मैं आपकी क्या मदद कर सकता हूँ।
[2026-10-19T09:00:12.000+00:00] user: जैसे कि
[2026-10-19T09:00:15.000+00:00] user: मेरा नंबर नौ आठ सात पाँच चार तीन दो एकहैमेरा
[2026-10-19T09:00:18.000+00:00] user: मेरा नंबर नौ आठ सात पाँच चार तीन दो एक है मेरा
[2026-10-19T09:00:20.000+00:00] user: मेरा दिमाग खराब हो गया है
[2026-10-19T09:00:25.000+00:00] user: ठीक है धन्यवाद हाँ हाँ"""

# (must contain any of, must not contain any of) per translated line, lowercase.
PROMPT_EXAMPLES_EXPECTED = [
    (["i am speaking from voicera"], ["this is", "speaking to", "speaking with"]),
    (["hello"], ["hello, hello", "hello hello", "namaste"]),
    (["sure", "yes"], ["gee"]),
    (["like what"], ["such as"]),
    (["9, 8, 7, 5, 4, 3, 2, 1"], ["mine", "1 my", "1, my"]),
    (["9, 8, 7, 5, 4, 3, 2, 1"], ["mine", "1 my", "1, my"]),
    (["frustrat"], ["out of my mind"]),
    (["yes, yes"], []),
]

# Same QA failure classes, but no source line appears in the system prompt —
# passing PROMPT_EXAMPLES alone only shows the model can copy its examples.
HELD_OUT = """call_id=eval-held-out
---
[2026-10-20T11:00:00.000+00:00] assistant: Namaste, KisanMitra se bol rahi hoon
[2026-10-20T11:00:02.000+00:00] user: हैलो नमस्कार
[2026-10-20T11:00:04.000+00:00] user: जी हाँ, बोलिए
[2026-10-20T11:00:08.000+00:00] user: मेरा नंबर छह शून्य चार दो पाँच है मेरा
[2026-10-20T11:00:12.000+00:00] user: छह शून्य चार दोहैमेरा
[2026-10-20T11:00:16.000+00:00] user: इन लोगों ने तो नाक में दम कर दिया है
[2026-10-20T11:00:20.000+00:00] user: नहीं नहीं, अभी नहीं"""

HELD_OUT_EXPECTED = [
    (["i am speaking from kisanmitra"], ["this is", "speaking to", "speaking with"]),
    (["hello"], ["hello, hello", "hello hello"]),
    (["yes"], ["gee"]),
    (["6, 0, 4, 2, 5"], ["mine", "5 my", "5, my"]),
    (["6, 0, 4, 2"], ["mine", "2 my", "2, my"]),
    (["annoy", "fed up", "harass", "pester", "sick of", "trouble", "fed-up", "miserable", "difficult", "hell"], ["nose"]),
    (["no, no"], []),
]

# QA's 10 Dec retest (calls 0e8fd39d / 544392fd): garbled speech-recognition
# lines must translate plainly, with no "[note: ...]".
QA_RETEST_DEC10 = """call_id=eval-qa-retest
---
[2026-12-10T13:37:07.000+00:00] assistant: Namaste, VoicEra se bol raha hoon
[2026-12-10T13:37:14.000+00:00] user: हेलो नमस्ते
[2026-12-10T13:37:24.000+00:00] user: हाँ मेरा नंबर
[2026-12-10T13:38:02.000+00:00] user: मेरा ओटीपी
[2026-12-10T13:38:06.000+00:00] user: ट सिक्स फ़ाव त्री सेवन
[2026-12-10T13:38:08.000+00:00] assistant: आपका ओटीपी दर्ज हो गया है। क्या आपको और सहायता चाहिए?
[2026-12-10T13:38:14.000+00:00] user: मेरा दिमाग खराब हो गया है
[2026-12-10T13:38:28.000+00:00] user: ्यवाद आहा
[2026-12-10T13:38:38.000+00:00] user: हेलो हलो
[2026-12-10T13:38:43.000+00:00] user: नहीं नहीं धन्यवाद"""

QA_RETEST_DEC10_EXPECTED = [
    (["i am speaking from voicera"], ["this is", "speaking to", "speaking with"]),
    (["hello"], ["hello, hello", "hello hello", "namaste"]),
    (["my number"], ["mine"]),
    (["otp"], []),
    (["6, 5, 3, 7"], ["six", "five", "seven"]),
    (["your otp"], []),
    (["frustrat"], ["out of my mind", "losing my mind"]),
    (["thank"], []),
    (["hello, hello"], []),
    (["no, no, thank you"], []),
]

# Live local calls on 11 Dec (e5755b91 / 788b7dd2 / c3ad48b1): the idiom with
# filler, repetition and nukta spellings; counting; jee; word order.
LIVE_DEC11 = """call_id=eval-live-dec11
---
[2026-12-11T07:25:39.000+00:00] user: क्या बोल रहे हो
[2026-12-11T07:25:47.000+00:00] user: जैसे कि
[2026-12-11T07:25:54.000+00:00] user: य आपको क्या इंफॉर्मेशन चाहिए
[2026-12-11T07:26:13.000+00:00] user: ः एक दो तीन चार पांच छ सात आठ नौ आठ नौ दस
[2026-12-11T07:26:24.000+00:00] user: मेरा दिमाग ख़राब हो गया है
[2026-12-11T09:34:44.000+00:00] user: बोलिए जी
[2026-12-11T09:35:15.000+00:00] user: अः मेरा दिमाग़ दिमाग खराब हो गया है
[2026-12-11T09:35:58.000+00:00] user: जैसे कि नमस्ते हैेलो
[2026-12-11T09:38:44.000+00:00] user: हाँ बोलिए जी
[2026-12-11T09:38:54.000+00:00] user: आपको क्या इन्फॉर्मेशन मिशन चाहिए
[2026-12-11T09:39:03.000+00:00] user: एक दो तीन चार पाँच एक सात आठ नौ दस"""

LIVE_DEC11_EXPECTED = [
    (["what are you saying"], []),
    (["like what"], ["such as"]),
    (["information"], []),
    (["1, 2, 3, 4, 5, 6, 7, 8, 9, 8, 9, 10"], ["one", "two"]),
    (["frustrat"], ["out of my mind", "losing my mind"]),
    (["go ahead", "go on", "please speak", "please tell"], ["gee"]),
    (["frustrat"], ["out of my mind", "losing my mind", "messed up"]),
    (["namaste, hello"], ["hello, namaste"]),
    (["yes"], ["gee"]),
    (["information"], []),
    (["1, 2, 3, 4, 5, 1, 7, 8, 9, 10"], ["one", "two"]),
]

# Same failure classes in Tamil, Telugu and Kannada — none of these lines is
# in the prompt, so passing them shows the rules generalise beyond Hindi.
MULTILINGUAL = """call_id=eval-multilingual
---
[2026-12-11T10:00:00.000+00:00] assistant: வணக்கம், VoicEra-வில் இருந்து பேசுகிறேன்
[2026-12-11T10:00:03.000+00:00] user: ஹலோ வணக்கம்
[2026-12-11T10:00:06.000+00:00] user: சரிங்க, சொல்லுங்க
[2026-12-11T10:00:10.000+00:00] user: என் நம்பர் ஒன்பது எட்டு ஏழு ஐந்து
[2026-12-11T10:00:14.000+00:00] user: இல்லை இல்லை நன்றி
[2026-12-11T10:01:00.000+00:00] assistant: నమస్కారం, VoicEra నుండి మాట్లాడుతున్నాను
[2026-12-11T10:01:03.000+00:00] user: అవునండి
[2026-12-11T10:01:06.000+00:00] user: నా నంబర్ తొమ్మిది ఎనిమిది ఏడు సిక్స్
[2026-12-11T10:01:10.000+00:00] user: హలో హలో
[2026-12-11T10:02:00.000+00:00] user: ಹೌದ್ರೀ, ಹೇಳಿ
[2026-12-11T10:02:04.000+00:00] user: ನನ್ನ ನಂಬರ್ ಒಂದು ಎರಡು ಮೂರು"""

MULTILINGUAL_EXPECTED = [
    (["i am speaking from voicera"], ["this is", "speaking to", "speaking with"]),
    (["hello"], ["hello, hello", "hello hello"]),
    (["okay", "sure", "alright", "yes"], ["nga", "ga,"]),
    (["9, 8, 7, 5"], ["nine", "mine"]),
    (["no, no, thank"], []),
    (["i am speaking from voicera"], ["this is", "speaking to", "speaking with"]),
    (["yes"], ["andi"]),
    (["9, 8, 7, 6"], ["nine", "six", "mine"]),
    (["hello, hello"], []),
    (["yes"], ["ree", "dri"]),
    (["1, 2, 3"], ["one", "mine"]),
]

_NOTE_MARKERS = ("[note", "(note", "note:", "[unclear", "[inaudible", "transcription error")


def _global_problem(content: str) -> str | None:
    """Checks every translated line must pass, whatever its source."""
    low = content.lower()
    if any(m in low for m in _NOTE_MARKERS):
        return "note"
    if content[:1] in (",", ":", ";"):
        return "leading punctuation"
    if content and content[-1] not in ".?!":
        return "no end punctuation"
    return None


def run(name: str, transcript: str, expected: list, org_id: str) -> int:
    result = translate_transcript(transcript, "en", org_id)
    lines = [line for line in result.split("\n") if line.startswith("[")]
    assert len(lines) == len(expected), result
    failed = 0
    for line, (want_any, want_none) in zip(lines, expected):
        content = line.split(": ", 1)[1] if ": " in line else ""
        text = content.lower()
        ok = any(w in text for w in want_any) and not any(w in text for w in want_none)
        problem = None if ok else "expected wording"
        problem = problem or _global_problem(content)
        failed += problem is not None
        print(f"{'PASS' if problem is None else f'FAIL ({problem})'} [{name}] {line}")
    return failed


def main() -> int:
    for line in HELD_OUT.split("\n")[2:]:
        content = line.split(": ", 1)[1]
        assert content not in _SYSTEM_PROMPT, f"held-out line leaked into prompt: {content}"
    org_id = os.environ["ORG_ID"]
    runs = int(os.environ.get("RUNS", "1"))
    sets = [
        ("prompt-examples", PROMPT_EXAMPLES, PROMPT_EXAMPLES_EXPECTED),
        ("held-out", HELD_OUT, HELD_OUT_EXPECTED),
        ("qa-retest-dec10", QA_RETEST_DEC10, QA_RETEST_DEC10_EXPECTED),
        ("live-dec11", LIVE_DEC11, LIVE_DEC11_EXPECTED),
        ("multilingual", MULTILINGUAL, MULTILINGUAL_EXPECTED),
    ]
    total = sum(len(expected) for _, _, expected in sets) * runs
    failed = 0
    for i in range(runs):
        print(f"--- run {i + 1}/{runs}")
        failed += sum(run(name, text, expected, org_id) for name, text, expected in sets)
    print(f"=== {total - failed}/{total} line checks passed over {runs} run(s)")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
