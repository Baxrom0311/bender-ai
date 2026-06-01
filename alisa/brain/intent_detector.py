"""Intent detection — tez buyruqlarni LLM siz bajarish.

Amazon Alexa NLU yondashuvi:
- Oddiy buyruqlar (vaqt, timer, ob-havo) → darhol javob (0ms LLM kutish)
- Murakkab savollar → LLM ga yuboriladi

Bu 2-3 soniya tejaydi oddiy buyruqlar uchun!
"""

import re
import subprocess
from datetime import datetime
from typing import Optional, Tuple
try:
    from zoneinfo import ZoneInfo
    _TZ = ZoneInfo("Asia/Tashkent")
except Exception:
    _TZ = None

import structlog

logger = structlog.get_logger()


def _change_volume(delta: int) -> int:
    """amixer orqali ovoz balandligini o'zgartirish. Yangi darajani qaytaradi."""
    try:
        result = subprocess.run(
            ["amixer", "-c", "0", "sget", "Headphone"],
            capture_output=True, text=True, timeout=2
        )
        import re as _re
        m = _re.search(r"\[(\d+)%\]", result.stdout)
        current = int(m.group(1)) if m else 70
        new_vol = max(0, min(100, current + delta))
        subprocess.run(
            ["amixer", "-c", "0", "sset", "Headphone", f"{new_vol}%"],
            capture_output=True, timeout=2
        )
        return new_vol
    except Exception:
        return -1


# Intent patterns — regex bilan aniqlash (uz + ru + en)
INTENT_PATTERNS = {
    "time": [
        r"soat\s*nech(a|i)", r"hozir\s*soat", r"vaqt",
        # Whisper mangled variants
        r"saat\s*nech", r"soat\s*nech", r"sot\s*nech",
        r"necha\s*soat", r"nechida\b", r"nech[ia]\s*bol",
        r"который\s*час", r"сколько\s*времени", r"время",
        r"what\s*time", r"current\s*time",
    ],
    "date": [
        r"bugun\s*qaysi\s*kun", r"bugun\s*nech(a|i)", r"sana",
        r"какой\s*сегодня\s*день", r"какое\s*число", r"сегодня",
        r"what\s*day", r"today'?s?\s*date",
    ],
    "greeting": [
        r"^salom", r"^assalom", r"^hey\s*bender", r"^yaxshimisiz",
        r"^привет", r"^здравствуй", r"^добр",
        r"^hello", r"^hi\s", r"^hey\s", r"^good\s*(morning|evening|afternoon)",
    ],
    "thanks": [
        r"rahmat", r"raxmat", r"tashakkur",
        r"спасибо", r"благодар",
        r"thank", r"thanks",
    ],
    "stop": [
        r"^to'xta", r"^bas", r"^yetadi",
        r"^стоп", r"^хватит", r"^замолчи",
        r"^stop", r"^enough", r"^shut\s*up",
    ],
    "volume_up": [
        r"ovoz(ni)?\s*(ko'tar|baland|oshir)",
        r"громче", r"погромче",
        r"louder", r"volume\s*up",
    ],
    "volume_down": [
        r"ovoz(ni)?\s*(pasayt|past|kamayt)",
        r"тише", r"потише",
        r"quieter", r"volume\s*down",
    ],
    "repeat": [
        r"qaytala", r"yana\s*ayt",
        r"повтори", r"ещё\s*раз",
        r"repeat", r"say\s*(it\s*)?again",
    ],
}

# O'zbek kun nomlari
WEEKDAYS_UZ = ["Dushanba", "Seshanba", "Chorshanba", "Payshanba", "Juma", "Shanba", "Yakshanba"]
MONTHS_UZ = ["yanvar", "fevral", "mart", "aprel", "may", "iyun",
             "iyul", "avgust", "sentabr", "oktabr", "noyabr", "dekabr"]


def detect_intent(text: str, lang: str = None) -> Optional[Tuple[str, str]]:
    """Detect intent from text. Returns (intent, response) or None."""
    if not text:
        return None

    if lang is None:
        from alisa.core.language import detect_language
        lang = detect_language(text)

    text_lower = text.lower().strip()

    for intent, patterns in INTENT_PATTERNS.items():
        for pattern in patterns:
            if re.search(pattern, text_lower):
                response = _handle_intent(intent, lang)
                if response:
                    logger.info("intent_detected", intent=intent, lang=lang, text=text_lower[:50])
                    return (intent, response)

    return None


def _handle_intent(intent: str, lang: str = "uz") -> Optional[str]:
    """Generate response for detected intent in the correct language."""
    now = datetime.now()

    if intent == "time":
        _now = datetime.now(_TZ) if _TZ else datetime.now()
        hour, minute = _now.hour, _now.minute
        if lang == "ru":
            return f"Сейчас {hour}:{minute:02d}"
        if lang == "en":
            period = "AM" if hour < 12 else "PM"
            return f"It's {hour % 12 or 12}:{minute:02d} {period}"
        return f"Hozir soat {hour}:{minute:02d}"

    elif intent == "date":
        day, month_idx, weekday_idx = now.day, now.month - 1, now.weekday()
        if lang == "ru":
            months_ru = ["января","февраля","марта","апреля","мая","июня",
                         "июля","августа","сентября","октября","ноября","декабря"]
            days_ru = ["Понедельник","Вторник","Среда","Четверг","Пятница","Суббота","Воскресенье"]
            return f"Сегодня {days_ru[weekday_idx]}, {day} {months_ru[month_idx]}"
        if lang == "en":
            months_en = ["January","February","March","April","May","June",
                         "July","August","September","October","November","December"]
            days_en = ["Monday","Tuesday","Wednesday","Thursday","Friday","Saturday","Sunday"]
            return f"Today is {days_en[weekday_idx]}, {months_en[month_idx]} {day}"
        return f"Bugun {WEEKDAYS_UZ[weekday_idx]}, {day}-{MONTHS_UZ[month_idx]}"

    elif intent == "greeting":
        hour = now.hour
        if lang == "ru":
            greet = "Доброе утро" if hour < 12 else ("Добрый день" if hour < 18 else "Добрый вечер")
            return f"{greet}! Чем могу помочь?"
        if lang == "en":
            greet = "Good morning" if hour < 12 else ("Good afternoon" if hour < 18 else "Good evening")
            return f"{greet}! How can I help you?"
        greet = "Xayrli tong" if hour < 12 else ("Xayrli kun" if hour < 18 else "Xayrli kech")
        return f"{greet}! Sizga qanday yordam bera olaman?"

    elif intent == "thanks":
        if lang == "ru":
            return "Пожалуйста! Если нужна помощь, обращайтесь."
        if lang == "en":
            return "You're welcome! Let me know if you need anything."
        return "Arzimaydi! Yana yordam kerak bo'lsa, ayting."

    elif intent == "stop":
        return None

    elif intent == "repeat":
        return None

    elif intent == "volume_up":
        new_vol = _change_volume(+15)
        if new_vol >= 0:
            return f"Ovoz {new_vol}% ga oshirildi."
        return "Ovoz balandligi oshirildi."

    elif intent == "volume_down":
        new_vol = _change_volume(-15)
        if new_vol >= 0:
            return f"Ovoz {new_vol}% ga pasaytirildi."
        return "Ovoz balandligi pasaytirildi."

    return None
