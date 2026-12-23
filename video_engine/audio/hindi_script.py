"""Urdu-script -> Devanagari normalization for Hindi Whisper output.

Live evidence (2026-12-23): faster-whisper ``base`` on Hindi audio returns
the right words in Urdu script (e.g. "پیڑوں پر برف چماک رہی تھی"), while
``tiny`` returns garbled romanized Hindi.  Urdu and Hindi are the same
spoken language in two scripts, so a script conversion recovers readable
Devanagari without re-transcribing.

This is a *feasible-where-possible* conversion, not a perfect
transliterator: Urdu omits short vowels, so unknown words go through a
character map (Devanagari's implicit schwa makes consonant sequences
readable) and a dictionary of common Hindi words covers the frequent
cases exactly.  Ambiguous letters (و = व/ो/ू, ی = य/ी/े) are resolved by
position heuristics + the dictionary.  Romanized garble is NOT converted
(it cannot be recovered reliably) and genuine Urdu can opt out via
``TRANSCRIPTION_NORMALIZE_HINDI_SCRIPT=false``.
"""

from __future__ import annotations

import re

_ARABIC_RE = re.compile(r"[؀-ۿ]")

# Common Hindi words in Urdu script -> Devanagari (exact, frequent first).
_WORDS = {
    "ہے": "है", "ہیں": "हैं", "تھا": "था", "تھی": "थी", "تھے": "थे",
    "اور": "और", "میں": "में", "کا": "का", "کی": "की", "کے": "के",
    "کو": "को", "نے": "ने", "بھی": "भी", "نہیں": "नहीं", "یہ": "यह",
    "وہ": "वह", "اس": "इस", "ان": "इन", "ایک": "एक", "دو": "दो",
    "تین": "तीन", "چار": "चार", "پانچ": "पांच", "چھ": "छह",
    "سات": "सात", "آٹھ": "आठ", "نو": "नौ", "دس": "दस",
    "بچے": "बच्चे", "بچوں": "बच्चों", "بچہ": "बच्चा",
    "کہانی": "कहानी", "جنگل": "जंगल", "ہرن": "हिरन", "دوست": "दोस्त",
    "دوستی": "दोस्ती", "گھر": "घर", "اسکول": "स्कूल", "کھانا": "खाना",
    "پانی": "पानी", "برف": "बर्फ़", "چمک": "चमक", "چماک": "चमक",
    "رہی": "रही", "رہا": "रहा", "رہے": "रहे", "پیڑوں": "पेड़ों",
    "پیڑ": "पेड़", "تبھی": "तभी", "دور": "दूर", "سے": "से",
    "گھنٹیوں": "घंटियों", "گھنٹی": "घंटी", "آواز": "आवाज़",
    "آئی": "आई", "آیا": "आया", "آئے": "आए", "تن": "टन",
    "صبح": "सुबह", "شام": "शाम", "رات": "रात", "دن": "दिन",
    "سفید": "सफ़ेद", "چادر": "चादर", "بچھ": "बिछ", "گئی": "गई",
    "گیا": "गया", "ہوا": "हवा", "ٹھنڈی": "ठंडी", "میٹھی": "मीठी",
    "خوشبو": "खुशबू", "ننھا": "नन्हा", "تحفوں": "तोहफ़ों",
    "چھوٹی": "छोटी", "گاڑی": "गाड़ी", "کھینچتا": "खींचता",
    "سامنے": "सामने", "بولا": "बोला", "بولی": "बोली",
    "دیکھو": "देखो", "دستوں": "दोस्तों", "ناک": "नाक", "لال": "लाल",
    "خوش": "खुश", "خوشی": "खुशी", "مزہ": "मज़ा", "کھیل": "खेल",
    "گاؤں": "गांव", "شہر": "शहर", "بازار": "बाज़ार", "دکان": "दुकान",
    "ماں": "मां", "باپ": "बाप", "بھائی": "भाई", "بہن": "बहन",
    "لڑکا": "लड़का", "لڑکی": "लड़की", "آدمی": "आदमी", "عورت": "औरत",
    "کیا": "क्या", "کیوں": "क्यों", "کب": "कब", "کہاں": "कहां",
    "کیسے": "कैसे", "کتنا": "कितना", "سب": "सब", "کچھ": "कुछ",
    "بہت": "बहुत", "تھوڑا": "थोड़ा", "بڑا": "बड़ा", "اچھا": "अच्छा",
    "برا": "बुरा", "نیا": "नया", "پرانا": "पुराना", "گرم": "गरम",
    "سرد": "सर्द", "تیز": "तेज़", "دھیرے": "धीरे", "جلدی": "जल्दी",
    "اب": "अब", "پھر": "फिर", "جب": "जब", "تب": "तब", "اگر": "अगर",
    "لیکن": "लेकिन", "کیونکہ": "क्योंकि", "تو": "तो", "ہی": "ही",
    "کر": "कर", "کرتا": "करता", "کرتی": "करती", "کیا؟": "क्या?",
    "ہو": "हो", "ہوں": "हूं", "ہوگا": "होगा", "ہوگی": "होगी",
    "چاہیے": "चाहिए", "سکتا": "सकता", "سکتی": "सकती",
    "جانا": "जाना", "آنا": "आना", "دینا": "देना", "لینا": "लेना",
    "کھانا؟": "खाना?", "پینا": "पीना", "سونا": "सोना", "جاگنا": "जागना",
    "ہنسنا": "हंसना", "رونا": "रोना", "گانا": "गाना", "ناچنا": "नाचना",
    "سورج": "सूरज", "چاند": "चांद", "تارے": "तारे", "آسمان": "आसमान",
    "زمین": "ज़मीन", "ندی": "नदी", "تالاب": "तालाब", "پہاڑ": "पहाड़",
    "بارش": "बारिश", "بادل": "बादल", "ہوا؟": "हवा?", "آگ": "आग",
    "پھول": "फूल", "پھل": "फल", "سیب": "सेब", "آم": "आम",
    "کیلا": "केला", "انگور": "अंगूर", "کتا": "कुत्ता", "بلی": "बिल्ली",
    "گھوڑا": "घोड़ा", "ہاتھی": "हाथी", "بندر": "बंदर", "شیر": "शेर",
    "چڑیا": "चिड़िया", "طوطا": "तोता", "مچھلی": "मछली",
    "کتاب": "किताब", "قلم": "क़लम", "کاغذ": "कागज़", "خط": "ख़त",
    "بات": "बात", "نام": "नाम", "کام": "काम", "وقت": "वक़्त",
    "سال": "साल", "مہینہ": "महीना", "ہفتہ": "हफ़्ता", "آج": "आज",
    "کل": "कल", "پرسوں": "परसों", "ابھی": "अभी", "کبھی": "कभी",
    "ہمیشہ": "हमेशा", "شاید": "शायद", "ضرور": "ज़रूर",
    "شکریہ": "शुक्रिया", "السلام": "अस्सलाम", "علیکم": "अलैकुम",
    "محبت": "मोहब्बत", "پیار": "प्यार", "دل": "दिल", "جان": "जान",
    "زندگی": "ज़िंदगी", "موت": "मौत", "دنیا": "दुनिया",
    "لوگ": "लोग", "آدمیوں": "आदमियों", "عورتوں": "औरतों",
}

# Aspiration digraphs: consonant + ھ (do-chashmi he) -> aspirated letter.
_ASPIRATED = {
    "ب": "भ", "پ": "फ", "ت": "थ", "ٹ": "ठ", "ج": "झ", "چ": "छ",
    "د": "ध", "ڈ": "ढ", "ر": "ढ़", "ک": "ख", "گ": "घ",
}
_CONSONANTS = {
    "ب": "ब", "پ": "प", "ت": "त", "ٹ": "ट", "ث": "स", "ج": "ज",
    "چ": "च", "ح": "ह", "خ": "ख़", "د": "द", "ڈ": "ड", "ذ": "ज़",
    "ر": "र", "ڑ": "ड़", "ز": "ज़", "ژ": "झ़", "س": "स", "ش": "श",
    "ص": "स", "ض": "ज़", "ط": "त", "ظ": "ज़", "غ": "ग़", "ف": "फ़",
    "ق": "क़", "ک": "क", "گ": "ग", "ل": "ल", "م": "म", "ن": "न",
    "ہ": "ह", "ھ": "ह",
}
# Diacritics (usually absent in Whisper output, handled when present).
_DIACRITICS = {
    "َ": "",       # zabar = inherent a (already implicit)
    "ِ": "ि", "ُ": "ु", "ٰ": "ा", "ْ": "्",
    "ً": "ं", "ٍ": "िं", "ٌ": "ुं",
}
_PUNCT = {"۔": "।", "،": ",", "؟": "?", "؛": ";", "«": '"', "»": '"'}
_VOWEL_LETTERS = set("اآویےئؤع")


def contains_arabic_script(text: str) -> bool:
    return bool(text and _ARABIC_RE.search(text))


def _convert_word(word: str) -> str:
    if word in _WORDS:
        return _WORDS[word]
    out: list[str] = []
    i = 0
    n = len(word)
    while i < n:
        ch = word[i]
        nxt = word[i + 1] if i + 1 < n else ""
        if ch in _ASPIRATED and nxt == "ھ":
            out.append(_ASPIRATED[ch])
            i += 2
            continue
        if ch == "ّ":  # shadda: double previous consonant with virama
            if out:
                out.append("्" + out[-1])
            i += 1
            continue
        if ch in _DIACRITICS:
            out.append(_DIACRITICS[ch])
            i += 1
            continue
        if ch == "ا":  # alif: word-initial अ, else ा matra
            out.append("अ" if i == 0 else "ा")
            i += 1
            continue
        if ch == "آ":
            out.append("आ" if i == 0 else "ा")
            i += 1
            continue
        if ch == "ع":
            out.append("अ" if i == 0 else "")
            i += 1
            continue
        if ch == "و":  # waw: initial व, else ो matra (most common in Hindi)
            out.append("व" if i == 0 else "ो")
            i += 1
            continue
        if ch == "ؤ":
            out.append("ो")
            i += 1
            continue
        if ch == "ی":  # ye: initial य, else ी matra
            out.append("य" if i == 0 else "ी")
            i += 1
            continue
        if ch == "ے":  # bari ye = े matra (word-final usually)
            out.append("े")
            i += 1
            continue
        if ch == "ئ":
            out.append("ी")
            i += 1
            continue
        if ch == "ں":  # noon ghunna = nasalization
            out.append("ँ")
            i += 1
            continue
        if ch in _CONSONANTS:
            out.append(_CONSONANTS[ch])
            i += 1
            continue
        if ch in _PUNCT:
            out.append(_PUNCT[ch])
            i += 1
            continue
        out.append(ch)  # digits / latin / unknown: pass through
        i += 1
    return "".join(out)


def urdu_to_devanagari(text: str) -> str:
    """Convert Urdu-script Hindi text to Devanagari, word by word."""
    if not text or not contains_arabic_script(text):
        return text
    parts = re.split(r"(\s+)", text)
    converted = []
    for part in parts:
        if not part or part.isspace() or not contains_arabic_script(part):
            converted.append(part)
            continue
        # Peel trailing punctuation so dictionary lookup sees the word.
        m = re.match(r"^(.*?)([۔،؟؛.!?]*)$", part)
        core, tail = (m.group(1), m.group(2)) if m else (part, "")
        tail = "".join(_PUNCT.get(c, c) for c in tail)
        converted.append(_convert_word(core) + tail)
    return "".join(converted)


def normalize_hindi_script(
    text: str, language: str | None = None, *, enabled: bool = True
) -> str:
    """Normalize a transcript segment to Devanagari where feasible.

    Applies only when the text actually contains Arabic/Urdu script and
    the language is Hindi/Urdu/unknown (Whisper often labels Hindi audio
    ``hi`` but emits Urdu script, or labels it ``ur``).  Other languages
    and already-Devanagari/Latin text pass through unchanged.
    """
    if not enabled or not text or not contains_arabic_script(text):
        return text
    if language and language.strip().lower() not in {"hi", "ur", "hindi", "urdu"}:
        return text
    return urdu_to_devanagari(text)
