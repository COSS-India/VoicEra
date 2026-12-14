"""Gnani models, wire language codes and model-specific voice settings."""

from ...capabilities import expand_settings

LLM_BASE_URL = "https://api.vachana.ai/v1"
LLM_MODEL = "evon-v3.5"
# Free and pay-as-you-go plans accept up to 16K output tokens per request.
LLM_MAX_OUTPUT_TOKENS = 16_384

_LANGUAGES = {
    f"{code}-IN": code for code in ("bn", "en", "gu", "hi", "kn", "ml", "mr", "pa", "ta", "te")
}

STT_CAPABILITIES = {
    model: {"languages": languages, "settings": expand_settings(languages, {})}
    for model, languages in (
        ("prisma-v3.0", {**_LANGUAGES, "indic-auto": "multi"}),
        ("prisma-v2.5", _LANGUAGES),
    )
}

# The first voice in each list is the default for that model.
VOICES = {
    "timbre-v3.0": [
        "Shivani",
        "Anitasingh",
        "Arko",
        "Avinash",
        "Chetana",
        "Devansh",
        "Harshad",
        "Kalpana",
        "Lakshmi",
        "Lakshmidevi",
        "Mahendra",
        "Manjunath",
        "Neelam",
        "Nitin",
        "Prakash",
        "Priyasharm",
        "Rahulmehta",
        "Rajeev",
        "Rajni",
        "Rakesh",
        "Rekha",
        "Riyaa",
        "Santosh",
        "Shruthi",
        "Shubham",
        "Sneha",
        "Sohini",
        "Sunaina",
        "Swathi",
        "Tarika",
        "Vasudha",
        "Vikramdasu",
        "Vinod",
        "Yashraj",
    ],
    "timbre-v2.5": [
        "Pranav",
        "Ambuja",
        "Asmita",
        "Bhavna",
        "Brinda",
        "Chitra",
        "Deepak",
        "Devika",
        "Dhruva",
        "Falak",
        "Girish",
        "Hemraj",
        "Ishaan",
        "Jalaj",
        "Jwala",
        "Kaveri",
        "Kavin",
        "Kirra",
        "Lavanya",
        "Lehara",
        "Mehuli",
        "Nalini",
        "Noopur",
        "Omkar",
        "Poorvi",
        "Reshma",
        "Riyaan",
        "Roopesh",
        "Saanvi",
        "Shlok",
        "Suhana",
        "Trisha",
        "Trupti",
        "Urmila",
        "Varuni",
        "Vedika",
        "Veera",
        "Vikrant",
        "Yashvi",
        "Yukti",
        "Zahira",
        "Zayan",
    ],
}
SPEED_V3 = (0.8, 1.0, 1.2)
SPEED_V25_MIN = 0.85
SPEED_V25_MAX = 1.15
_TTS_LANGUAGES = {**_LANGUAGES, "auto": "multi"}
_SPEED_SETTINGS = {
    "timbre-v3.0": {"default": 1.0, "options": SPEED_V3, "input_type": "dropdown"},
    "timbre-v2.5": {
        "default": 1.0,
        "minimum": SPEED_V25_MIN,
        "maximum": SPEED_V25_MAX,
        "input_type": "slider",
    },
}
TTS_CAPABILITIES = {
    model: {
        "languages": _TTS_LANGUAGES,
        "settings": expand_settings(
            _TTS_LANGUAGES,
            {
                "voice": {"default": voices[0], "options": voices, "input_type": "dropdown"},
                "speed": _SPEED_SETTINGS[model],
            },
        ),
    }
    for model, voices in VOICES.items()
}
