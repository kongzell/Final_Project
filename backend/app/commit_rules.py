"""จับคู่ commit กับการ์ดด้วยกฎ — ใช้แทน AI ตอนที่เรียก Gemini ไม่ได้

เทียบข้อความ commit กับชื่อการ์ดตรง ๆ ไม่ต้องพึ่งบริการภายนอก จึงทำงานได้เสมอ
แลกกับการที่ไม่เข้าใจความหมาย ("fix auth" กับ "ระบบยืนยันตัวตน" จับไม่ได้)
และจับข้ามภาษาไม่ได้ ผลจึงเป็นแค่ข้อเสนอให้คนกดยืนยันเหมือนของ AI

ภาษาอังกฤษเทียบเป็นคำ ภาษาไทยไม่เว้นวรรคระหว่างคำ ตัดคำตรง ๆ ไม่ได้
จึงเทียบเป็นกลุ่มตัวอักษรละ 3 ตัว (trigram) แทน แล้วรวมคะแนนสองแบบเป็น Dice เดียว
"""

import re
from difflib import SequenceMatcher

#: ส่วนหัวแบบ conventional commit เช่น "feat:", "fix(api):", "refactor!:"
CONVENTIONAL = re.compile(r"^\s*[a-z]+(?:\([^)]*\))?!?:\s*", re.IGNORECASE)

#: commit ที่ระบบหรือ git สร้างเอง ไม่ได้บอกว่าทำงานอะไร
AUTO_MESSAGE = re.compile(r"^\s*(merge|revert)\b", re.IGNORECASE)

WORD = re.compile(r"[a-z0-9]+")
THAI = re.compile(r"[฀-๿]+")

#: คำที่เจอได้ใน commit ทุกอันและในชื่องานทุกใบ — นับด้วยจะทำให้ทุกการ์ดดูเหมือนกันหมด
STOP_WORDS = {
    "a", "an", "and", "the", "or", "of", "to", "for", "in", "on", "at", "by", "with",
    "from", "into", "is", "it", "this", "that", "be", "as", "some", "more", "all",
    "add", "added", "adding", "fix", "fixed", "fixes", "fixing", "update", "updated",
    "updates", "change", "changed", "changes", "remove", "removed", "create", "created",
    "make", "made", "implement", "implemented", "refactor", "refactored", "improve",
    "improved", "clean", "cleanup", "minor", "small", "wip", "bug", "bugs", "issue",
    "code", "file", "files", "new", "use", "used", "stuff", "misc", "temp", "test",
    "tests", "feat", "feature", "chore", "docs", "style", "build", "ci", "perf",
}

#: คำกริยานำหน้าที่ใช้บ่อยในภาษาไทย ตัดออกก่อนทำ trigram เหตุผลเดียวกับ STOP_WORDS
THAI_VERBS = ("ปรับปรุง", "แก้ไข", "เพิ่ม", "ปรับ", "แก้", "สร้าง", "ลบ", "ทำ")

#: คะแนนต่ำสุดที่ยังเสนอ — ต่ำกว่านี้ถือว่าไม่เกี่ยวกัน
MIN_SCORE = 0.3
#: การ์ดอันดับหนึ่งต้องนำอันดับสองอย่างน้อยเท่านี้ ไม่งั้นถือว่ากำกวม ไม่เดา
MIN_LEAD = 0.1


def _stem(word: str) -> str:
    """ตัดท้ายคำแบบหยาบ ๆ ให้ validate / validation / validating เป็นคำเดียวกัน"""
    if len(word) > 3 and word.endswith("s"):
        word = word[:-1]
    return word[:6]


def _words(text: str) -> set[str]:
    return {_stem(w) for w in WORD.findall(text.lower()) if w not in STOP_WORDS and len(w) > 1}


def _thai_runs(text: str) -> list[str]:
    runs = []
    for run in THAI.findall(text):
        for verb in THAI_VERBS:
            if run.startswith(verb) and len(run) > len(verb):
                run = run[len(verb):]
                break
        if len(run) >= 3:
            runs.append(run)
    return runs


def _trigrams(runs: list[str]) -> set[str]:
    return {run[i : i + 3] for run in runs for i in range(len(run) - 2)}


def _clean(message: str) -> str:
    # ใช้แค่บรรทัดแรก บรรทัดถัดไปมักเป็นรายละเอียดหรือ Co-authored-by ที่ไม่เกี่ยวกับชื่องาน
    first = (message or "").strip().split("\n")[0]
    return CONVENTIONAL.sub("", first)


def _shared_thai(a: list[str], b: list[str]) -> list[str]:
    """ช่วงตัวอักษรไทยที่ตรงกันจริง ๆ เอาไว้โชว์เป็นเหตุผล (trigram อ่านไม่รู้เรื่อง)"""
    pieces: list[str] = []
    for x in a:
        for y in b:
            for block in SequenceMatcher(None, x, y, autojunk=False).get_matching_blocks():
                piece = x[block.a : block.a + block.size]
                if block.size >= 3 and piece not in pieces:
                    pieces.append(piece)
    return pieces


def match(message: str, tasks: list[dict]) -> dict | None:
    """เดาว่า commit ตรงกับงานใบไหนด้วยการเทียบคำ — คืนรูปเดียวกับ ai.match_commit

    tasks: [{"number": 3, "title": "...", ...}, ...]
    คืน None เมื่อข้อความกว้างเกินไป ไม่มีการ์ดที่ใกล้พอ หรือมีสองใบที่ใกล้พอ ๆ กัน
    """
    if not tasks or AUTO_MESSAGE.match(message or ""):
        return None

    text = _clean(message)
    msg_words = _words(text)
    msg_runs = _thai_runs(text)
    msg_grams = _trigrams(msg_runs)
    # "fix bug", "update", "wip" — ตัดคำทั่วไปออกแล้วไม่เหลืออะไรให้เทียบ
    if not msg_words and not msg_grams:
        return None

    scored = []
    for task in tasks:
        title = task.get("title") or ""
        words = _words(title)
        runs = _thai_runs(title)
        grams = _trigrams(runs)
        shared_words = msg_words & words
        shared_grams = msg_grams & grams
        total = len(msg_words) + len(words) + len(msg_grams) + len(grams)
        if not total:
            continue
        score = 2 * (len(shared_words) + len(shared_grams)) / total
        scored.append((score, task, shared_words, runs))

    if not scored:
        return None
    scored.sort(key=lambda item: item[0], reverse=True)
    best_score, best, shared_words, best_runs = scored[0]
    runner_up = scored[1][0] if len(scored) > 1 else 0.0
    if best_score < MIN_SCORE or best_score - runner_up < MIN_LEAD:
        return None

    confidence = "high" if best_score >= 0.6 else "medium" if best_score >= 0.45 else "low"

    # โชว์คำจากชื่อการ์ดจริง ไม่ใช่รูปที่ตัดท้ายแล้ว ("valida" อ่านแล้วงง)
    title_words = [
        w for w in WORD.findall((best.get("title") or "").lower()) if _stem(w) in shared_words
    ]
    shown = list(dict.fromkeys(title_words)) + _shared_thai(msg_runs, best_runs)
    reason = (
        "Keyword match (AI unavailable): shares "
        + (", ".join(f'"{w}"' for w in shown[:5]) or "similar wording")
        + " with the task title"
    )

    return {"number": best["number"], "confidence": confidence, "reason": reason[:300]}
