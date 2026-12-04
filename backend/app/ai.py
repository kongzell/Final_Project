"""เรียก Gemini ให้แตกงานใหญ่เป็นงานย่อย พร้อมจัดหมวดหมู่ / tag / ประเมินเวลา

เรียกผ่าน REST ตรง ๆ ไม่ผ่าน SDK เพื่อไม่ต้องตามเวอร์ชัน SDK
และใช้ structured output (responseSchema) เพื่อให้ได้ JSON ที่ parse ได้แน่นอน
ไม่ต้องมานั่งแกะ markdown code fence
"""

import asyncio
import base64
import json
import logging
from datetime import datetime

import httpx
from fastapi import HTTPException

from app.config import LOCAL_TZ, get_settings
from app.schemas import BreakdownResult, SubtaskSuggestion

log = logging.getLogger("ai")

def _endpoint() -> str:
    """URL ของ generateContent — ตรงไป Google หรือผ่าน gateway ตาม GEMINI_BASE_URL"""
    settings = get_settings()
    return f"{settings.gemini_base_url.rstrip('/')}/models/{settings.gemini_model}:generateContent"

CATEGORIES = ["Frontend", "Backend", "Database", "Design", "DevOps", "Testing", "Other"]
COMPLEXITIES = ["low", "medium", "high"]

# บังคับรูปแบบผลลัพธ์ ไม่ให้โมเดลตอบเป็นข้อความอิสระ
RESPONSE_SCHEMA = {
    "type": "object",
    "properties": {
        #: true = คำขอไม่มีความหมาย (พิมพ์มั่ว / ไม่ใช่งานซอฟต์แวร์) ให้ตอบกลับแทนการแต่งงานขึ้นมาเอง
        "unclear": {"type": "boolean"},
        "summary": {"type": "string"},
        "style":{"type": "string", "enum": ["vertical", "layered", "lifecycle"]},
        "styleReason": {"type": "string"},
        "subtasks": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "description": {"type": "string"},
                    "category": {"type": "string", "enum": CATEGORIES},
                    "tags": {"type": "array", "items": {"type": "string"}},
                    "estimateHours": {"type": "number"},
                    "complexity": {"type": "string", "enum": COMPLEXITIES},
                    "reason": {"type": "string"},
                    "dependsOn": {"type": "array", "items": {"type": "integer"}},
                    "dueDate": {"type": "string"},
                },
                "required": [
                    "title", "description", "category", "tags", "estimateHours", "complexity",
                ],
            },
        },
    },
    "required": ["unclear", "summary", "subtasks", "style"],
}

PROMPT = """You are a tech lead breaking work down for a software team.

The request: "{title}"
{attachment_note}{context}
Today is {today}.

0. First decide whether this is something a software team could actually build or do.
   Set unclear to true and return an empty subtasks list when the request is random
   characters or a keyboard mash, a word or phrase with no clear meaning as work, or has
   nothing to do with building or running software — e.g. "asdfgh", "aaaa", "hello",
   "แมวกินข้าว" — or, when a document is attached, the document describes no work to be done.
   Then summary is one sentence, in the same language as the request, saying it is unclear
   and what to write instead, e.g. "Describe the feature or system to build, such as
   'build a shopping cart'". Do not guess a meaning and invent work for it.
   Short but meaningful requests ARE clear — "login page", "ระบบตะกร้าสินค้า", "add dark mode":
   set unclear to false and break them down as below.

Break it into subtasks that can actually be picked up and checked off:

1. {slice_rule}
2. Answer in the SAME LANGUAGE as the request above — Thai request, Thai answer;
   English request, English answer. This applies to summary, title, description and reason.
   Keep technical terms in English either way: library names, endpoints, table and field
   names, HTTP verbs. Write "เขียน endpoint POST /api/carts", never a translated path
2b. description is 2-4 sentences: what has to be built, and what counts as done.
   Be concrete — name the fields, endpoints, states or edge cases involved.
   Do not repeat the title, and do not restate the complexity reason
3. category must be one of: {categories} — these stay in English, they are fixed values
4. tags are the skills/tools/languages the subtask actually needs, e.g. React, TypeScript,
   PostgreSQL, REST API — give 1-4, always in English, never vague words like "coding".
   If the extra context names a language, framework, database or service, use exactly
   those in tags, titles and descriptions — never swap in an alternative you prefer.
   If it says something already exists (auth, a table, an endpoint), do not create it again
5. estimateHours is what a mid-level developer would realistically spend (0.5-16)
6. complexity: low = straightforward, medium = needs some design thinking,
   high = risky, unfamiliar, or touching many parts
7. reason explains in one line why you rated the complexity that way
8. Aim for about {count} subtasks, but adjust to fit the work (at least 3, unless unclear).
   Do not pad a small job; split a large one further. Order them the way they should be done.
9. dependsOn lists the positions (0-based index in this list) of the subtasks that MUST be
   finished before this one can start. Only reference positions BEFORE this one.
   {depends_rule}

9b. dueDate is the delivery date of this subtask as YYYY-MM-DD, taken from the schedule,
    milestones or phases (งวดงาน) that the request or attached document gives — put each
    subtask under the milestone it belongs to. Turn relative durations like "within 30 days"
    into a date counted from today. Leave dueDate as an empty string when nothing in the
    request says when it is due; never invent a date
10. style is the way you actually split the work: {style_options}.
    styleReason is one line, in the same language as the request, on why that way fits
    THIS request — write it even when the way was given to you

summary is one sentence saying what the whole request is."""

# ---------- กฎข้อ 1 กับข้อ 9 มีสองแบบ AI เลือกเองว่าจะใช้แบบไหนกับคำขอนี้ ----------

#: ตัดตามฟีเจอร์ แต่ละใบใช้ได้จริงในตัวเอง (agile / user story)
VERTICAL_SLICE = """Slice the work VERTICALLY, not by technical layer. Each subtask should be
   one thin end-to-end capability a user or caller can actually exercise when it is done — it may
   touch the database, the API and the UI all at once, and that is fine.
   Good: "Log in with email and password", "Show an error when the password is wrong",
   "Stay logged in after a refresh".
   Bad (layer slicing): "Design the users table", "Write the login API", "Build the login form"
   — those three only become useful together, so nobody can finish or test one on its own.
   Split by layer ONLY when the work genuinely has no user-facing slice, such as setting up
   CI, a one-off data migration, or upgrading a library. Never split something broad
   like "do the frontend\""""

#: ตัดตามชั้นเทคโนโลยี ทำเรียงจากล่างขึ้นบน (waterfall)
LAYERED_SLICE = """Slice the work BY TECHNICAL LAYER, from the bottom up: data model first, then the
   API or business logic, then the user interface, then tests. Each subtask lives in one
   layer only and its title should say which, e.g. "Design the users table",
   "Write the login API", "Build the login form", "Write integration tests for login".
   Every subtask must still be something you can tell is finished — never something
   broad like "do the frontend\""""

#: กฎข้อ 9 ท่อนท้ายสำหรับแบบฟีเจอร์ — ควรว่างเป็นส่วนใหญ่
VERTICAL_DEPENDS = """Keep it minimal and real: a subtask depends on another only when starting
   it early would be wasted work, not merely because it feels later in the plan.
   Slices that touch different features, screens or endpoints are independent — leave
   dependsOn empty so the team can work on them in parallel.
   Aim for most subtasks to have an empty dependsOn; a chain where every task waits for
   the previous one means the work was sliced by layer, so go back and slice it vertically"""

#: กฎข้อ 9 ท่อนท้ายสำหรับแบบชั้น — ลูกโซ่เป็นเรื่องปกติ
LAYERED_DEPENDS = """Layers build on each other, so a chain is expected here: the API depends on the
   data model, the UI depends on the API, tests depend on what they test. Point each
   subtask at the layer directly beneath it that it actually calls or reads from.
   Subtasks in the same layer that do not share code are independent — leave those empty"""

# ให้เกณฑ์ตัดสินก่อน แล้วแนบกฎของทั้งสองแบบให้เลือกใช้
# ผู้ใช้บังคับได้ด้วยการเขียนใน context (ไม่มีปุ่มเลือกบนหน้าเว็บ ลดของให้กด)
# ลังเลให้เอนไปทาง vertical เพราะทีมทำขนานกันได้มากกว่า
SLICE_RULE = (
    """Decide which way to split fits THIS request, then use that way for every subtask
   and report it in `style`:
   - If the extra context from the user asks for a particular way — "by feature",
     "by layer", "agile", "waterfall", "in build order", or words to that effect, in any
     language — follow it. The user knows their team; do not second-guess them
   - Otherwise choose "vertical" (by feature) when the request is a product, module or
     feature set that users can exercise piece by piece — most requests are like this
   - Choose "layered" (by technical layer) when the request is ONE capability whose
     layers genuinely have to be built in order (a single endpoint end to end, a schema
     change, CI or infrastructure setup)
   When unsure, choose "vertical" — it lets more people work at the same time.

   If you chose vertical: """
    + VERTICAL_SLICE
    + """

   If you chose layered: """
    + LAYERED_SLICE
)

DEPENDS_RULE = (
    """Follow the guidance that matches the style you chose.
   If vertical: """
    + VERTICAL_DEPENDS
    + """
   If layered: """
    + LAYERED_DEPENDS
)

# ---------- งานที่สร้างจากเอกสาร ----------
#
# เอกสารอย่าง TOR บอกว่าระบบต้องทำอะไร แต่ทีมยังต้องเก็บ requirement ออกแบบ ทดสอบ และส่งมอบด้วย
# การ์ดจึงต้องครบทุกขั้น ไม่ใช่มีแต่งานเขียนระบบ ผู้ใช้ยังสั่งแบบอื่นผ่าน context ได้เหมือนเดิม

#: ตัดตามขั้นตอนการพัฒนา — ในขั้นพัฒนายังแบ่งตามความสามารถของระบบ ไม่แบ่งตามชั้นเทคโนโลยี
LIFECYCLE_SLICE = """Slice the work by DEVELOPMENT STAGE, in this order, so the cards cover the
   whole project and not only the coding:
   a. Requirements (category Other): gather and confirm the requirements with the people who
      issued the document, including anything it leaves unclear
   b. Design (category Design): the design work this system needs, such as the database,
      the screens and the API
   c. Development (category Frontend, Backend or Database): one subtask per capability in the
      document's scope, not one per technical layer
   d. Testing (category Testing): test the system against the document's acceptance conditions
   e. Deployment and handover (category DevOps, or Other for non-technical work): deploy the
      system and hand over the deliverables the document lists, such as manuals or training
   Always include stages a, b, d and e, even when the document does not spell them out, with
   one or two subtasks each. Never merge two stages into one subtask, even when the document
   delivers them together. The count in rule 8 is only a rough guide for stage c: never bundle
   several capabilities into one subtask to reach it.
   Start each title with its action so the stage is obvious, e.g. "เก็บ requirement กับผู้ว่าจ้าง",
   "ออกแบบฐานข้อมูล", "พัฒนาการจองห้องประชุม", "ทดสอบตามเกณฑ์ตรวจรับ", "Deploy ระบบ".
   For a stage that builds nothing, the description says what to do and what counts as done"""

#: แต่ละขั้นต่อจากขั้นก่อน แต่งานพัฒนาคนละความสามารถทำขนานกันได้
LIFECYCLE_DEPENDS = """Stages build on each other: design depends on requirements, each
   development subtask depends on the design subtasks it uses, testing depends on the development
   subtasks it tests, and deployment depends on testing. Development subtasks for different
   capabilities are independent unless one truly needs the other — do not chain them"""

DOCUMENT_SLICE_RULE = (
    """If the extra context from the user asks for a particular way — "by feature", "by layer",
   "agile", "waterfall", "in build order", or words to that effect, in any language — follow it
   and report it in `style`: "vertical" for by feature, "layered" for by layer. Otherwise split
   by stage and report "lifecycle".

   If by stage: """
    + LIFECYCLE_SLICE
    + """

   If vertical: """
    + VERTICAL_SLICE
    + """

   If layered: """
    + LAYERED_SLICE
)

DOCUMENT_DEPENDS_RULE = (
    """Follow the guidance that matches the style you chose.
   If lifecycle: """
    + LIFECYCLE_DEPENDS
    + """
   If vertical: """
    + VERTICAL_DEPENDS
    + """
   If layered: """
    + LAYERED_DEPENDS
)

MOCK = BreakdownResult(
    summary="[sample] Shopping cart, storefront and back office",
    mock=True,
    style="vertical",
    style_reason="[sample] Several separate capabilities, so each can be shipped on its own",
    subtasks=[
        SubtaskSuggestion(
            title="Add a product to the cart and see it there",
            description=(
                "One cart row per user, one cart_items row per product, the POST that "
                "fills them, and the Add to Cart button that calls it.\n"
                "Keep unit price on cart_items so old carts do not change when a product "
                "is repriced.\n"
                "Done when clicking the button on a product page shows that product in "
                "the cart after a refresh."
            ),
            category="Backend", tags=["FastAPI", "PostgreSQL", "React"],
            estimate_hours=6, complexity="medium",
            reason="First slice has to settle the cart tables the later slices build on",
            depends_on=[],
        ),
        SubtaskSuggestion(
            title="Change the quantity of an item already in the cart",
            description=(
                "Adding a product that is already in the cart raises its quantity instead "
                "of creating a second row, and the quantity box in the cart updates it.\n"
                "Reject quantities above the stock on hand with a 400 and show that "
                "message next to the item.\n"
                "Done when the cart never shows the same product twice."
            ),
            category="Backend", tags=["FastAPI", "React", "REST API"],
            estimate_hours=4, complexity="medium",
            reason="Duplicate handling and the stock check both live in this one path",
            depends_on=[0],
        ),
        SubtaskSuggestion(
            title="Confirm an order and have stock go down",
            description=(
                "Confirm button that deducts every item in the cart from stock inside one "
                "transaction, then empties the cart.\n"
                "If any item is short, roll the whole order back and say which one.\n"
                "Done when two people confirming the last item at the same time leaves "
                "stock at zero, never negative."
            ),
            category="Backend", tags=["FastAPI", "Transaction"],
            estimate_hours=5, complexity="high",
            reason="Must not let stock go negative under concurrent orders",
            depends_on=[0],
        ),
        SubtaskSuggestion(
            title="Search products by name on the storefront",
            description=(
                "Search box on the product list that filters by name, with the query kept "
                "in the URL so a search can be shared.\n"
                "Show an empty state when nothing matches.\n"
                "Done when a search survives a refresh."
            ),
            category="Frontend", tags=["React", "TypeScript"],
            estimate_hours=3, complexity="low",
            reason="Self-contained screen work that touches nothing the cart owns",
            depends_on=[],
        ),
    ],
)


#: จำนวนครั้งที่ลองส่งซ้ำเมื่อ Gemini ปฏิเสธเพราะประเทศ (รวมครั้งแรก)
LOCATION_ATTEMPTS = 4
#: 503 = ฝั่ง Google แน่นชั่วคราว ลองซ้ำอีกครั้งเดียวพอ เผื่อเวลาให้ทันก่อน proxy ตัด
OVERLOAD_ATTEMPTS = 2
OVERLOAD_WAIT_SECONDS = 2.0


def _location_blocked(status: int, body: str) -> bool:
    """Gemini ตัดสินประเทศจาก IP ขาออกของเซิร์ฟเวอร์ — Render มีหลาย IP บางตัวโดนปฏิเสธ"""
    return status == 400 and "location is not supported" in body.lower()


async def _post_gemini(url: str, payload: dict, api_key: str, timeout: float) -> httpx.Response:
    """ส่งคำขอไป Gemini แล้วลองใหม่เฉพาะกรณีที่ลองซ้ำแล้วมีโอกาสผ่าน

    - 400 location: ปฏิเสธทันทีไม่กินโควตา ลองใหม่ได้เลย และต้องเปิด client ใหม่ทุกรอบ
      เพราะ connection เดิมออกจาก IP เดิม — ได้ connection ใหม่ถึงมีโอกาสได้ IP ที่ผ่าน
    - 503: Google แน่นชั่วคราว รอสั้น ๆ แล้วลองอีกครั้ง
    - 429 (โควตาหมด) และอย่างอื่นไม่ลองซ้ำ เพราะซ้ำกี่รอบก็ได้ผลเดิม
    """
    headers = {"x-goog-api-key": api_key}
    gateway_token = get_settings().ai_gateway_token
    if gateway_token:
        # Cloudflare AI Gateway ส่ง x-goog-api-key ต่อให้ Google เอง ส่วน token นี้ไว้ผ่านด่าน gateway
        headers["cf-aig-authorization"] = f"Bearer {gateway_token}"
    location_tries = overload_tries = 0
    while True:
        async with httpx.AsyncClient(timeout=timeout) as client:
            res = await client.post(url, json=payload, headers=headers)
        if _location_blocked(res.status_code, res.text):
            location_tries += 1
            if location_tries < LOCATION_ATTEMPTS:
                log.info("Gemini ปฏิเสธเรื่องประเทศ ลองใหม่ครั้งที่ %s", location_tries + 1)
                continue
        elif res.status_code == 503:
            overload_tries += 1
            if overload_tries < OVERLOAD_ATTEMPTS:
                await asyncio.sleep(OVERLOAD_WAIT_SECONDS)
                continue
        return res


def _explain(status: int, body: str) -> str:
    """แปลง error ของ Gemini เป็นข้อความที่คนอ่านรู้เรื่อง

    ของเดิมโยน JSON ดิบขึ้นหน้าเว็บทั้งก้อน ซึ่งยาว อ่านไม่ออก และมักถูกตัดกลางประโยค
    ผู้ใช้ต้องรู้แค่ว่า "เกิดอะไร" กับ "ทำยังไงต่อ"
    """
    if status == 429:
        return "โควตา Gemini หมดแล้ว"
    if status == 503:
        return "ตอนนี้ Gemini มีคนใช้เยอะ ลองกดใหม่อีกครั้งใน 1-2 นาที"
    if status == 401 and get_settings().ai_gateway_token:
        # Google ตอบ key เสียเป็น 400/403 — 401 ตอนผ่าน gateway คือ Cloudflare ไม่รับ token
        return "Cloudflare AI Gateway ไม่รับ token — ตรวจค่า AI_GATEWAY_TOKEN"
    if status in (401, 403):
        return "GEMINI_API_KEY ใช้ไม่ได้หรือหมดอายุ — ขอ key ใหม่ที่ https://aistudio.google.com/apikey"
    if _location_blocked(status, body):
        return (
            "Gemini ไม่รับคำขอจากที่ตั้งของเซิร์ฟเวอร์ (ลองซ้ำให้แล้วหลายครั้ง) "
            "— กดใหม่อีกครั้ง หรือใช้จากเครื่องที่รันในไทย"
        )
    if status == 400:
        return f"Gemini ไม่รับคำขอนี้ (400) — {_first_message(body)}"
    return f"Gemini ตอบกลับ {status} — {_first_message(body)}"


def _first_message(body: str) -> str:
    """ดึงเฉพาะบรรทัด message จาก JSON ที่ Gemini ส่งมา ไม่เอาทั้งก้อน"""
    try:
        text = json.loads(body).get("error", {}).get("message", "")
    except (ValueError, AttributeError):
        text = body
    text = " ".join(text.split())
    return text[:160] if text else "ไม่มีรายละเอียดเพิ่มเติม"


#: ชนิดไฟล์ที่ Gemini อ่านได้ตรง ๆ แบบ inline — Word/Excel ไม่อยู่ในนี้ ต้องแปลงเป็น PDF ก่อน
READABLE_TYPES = {"application/pdf", "image/png", "image/jpeg", "text/plain"}


async def breakdown(
    title: str,
    context: str = "",
    count: int = 5,
    attachment: tuple[str, str, bytes] | None = None,
) -> BreakdownResult:
    """แตกงานจากข้อความ หรือจากเอกสารแนบ (filename, content_type, bytes)

    ตอนแนบไฟล์ title เป็นชื่อเรื่อง ส่วนเนื้อหางานจริงอยู่ในไฟล์ — ส่งให้ Gemini เป็น inline
    data ในคำขอเดียวกับ prompt ไม่ต้องดึงข้อความออกจาก PDF เอง โมเดลอ่านได้ทั้งตัวอักษร
    และหน้าที่สแกนเป็นรูป
    """
    # ตัวเลขหรือสัญลักษณ์ล้วน ("12345", "!!!") ไม่มีทางเป็นคำขอได้ ตัดทิ้งก่อนเสียโควตา Gemini
    # ตอนแนบไฟล์ไม่ต้องเช็ก เพราะ title เป็นแค่ชื่อเรื่อง เนื้องานอยู่ในไฟล์
    if attachment is None and not any(ch.isalpha() for ch in title):
        raise HTTPException(
            422, "Describe what to build in words, e.g. \"build a shopping cart\""
        )

    settings = get_settings()

    if settings.ai_mock and not settings.gemini_api_key:
        return MOCK.model_copy(update={"summary": f"[sample] {title}"})

    if not settings.gemini_api_key:
        raise HTTPException(
            503,
            "GEMINI_API_KEY is not set — get a key at https://aistudio.google.com/apikey "
            "and put it in .env (or set AI_MOCK=true to try the UI with sample data first)",
        )

    attachment_note = ""
    parts: list[dict] = []
    slice_rule, depends_rule = SLICE_RULE, DEPENDS_RULE
    style_options = '"vertical" or "layered"'
    if attachment is not None:
        slice_rule, depends_rule = DOCUMENT_SLICE_RULE, DOCUMENT_DEPENDS_RULE
        style_options = '"lifecycle", "vertical" or "layered"'
        filename, content_type, data = attachment
        if content_type not in READABLE_TYPES:
            raise HTTPException(
                415, "AI can read PDF, images and plain text — export Word/Excel files to PDF first"
            )
        attachment_note = (
            f'The attached document "{filename}" IS the request. Read it fully and break down '
            "the work it describes — scope of work, deliverables, acceptance conditions and "
            "any schedule or milestones in it. The request title above is only the name of "
            "the matter; do not invent features or deliverables the document does not ask for.\n"
        )
        encoded = base64.b64encode(data).decode()
        parts.append({"inline_data": {"mime_type": content_type, "data": encoded}})

    prompt = PROMPT.format(
        title=title,
        today=datetime.now(LOCAL_TZ).date().isoformat(),
        attachment_note=attachment_note,
        # ช่อง context เป็น optional — พิมพ์มั่วก็ตัดทิ้ง ไม่ปฏิเสธทั้งคำขอ
        # ไม่มีตัวอักษรเลย ("123", "...") ไม่ต้องส่ง ส่วนที่มีตัวอักษรให้ AI ตัดสินแล้วมองข้ามเอง
        context=(
            f"Extra context from the user: {context}\n"
            "(If this extra context is meaningless — random characters, a keyboard mash, or "
            "nothing to do with the work — ignore it completely. It never makes the request "
            "unclear and never changes the subtasks.)"
            if any(ch.isalpha() for ch in context)
            else ""
        ),
        categories=", ".join(CATEGORIES),
        count=count,
        slice_rule=slice_rule,
        depends_rule=depends_rule,
        style_options=style_options,
    )
    parts.append({"text": prompt})

    # ไม่ส่ง temperature — Gemini 3.6 ขึ้นไปไม่ใช้ค่าที่ตั้งเอง และ Google ประกาศว่าจะตอบ 400
    # ในรุ่นถัดไป ความคงที่ของคำตอบมาจาก prompt กับ responseSchema แทน (match_commit เหมือนกัน)
    payload = {
        "contents": [{"parts": parts}],
        "generationConfig": {
            "responseMimeType": "application/json",
            "responseSchema": RESPONSE_SCHEMA,
        },
    }

    url = _endpoint()
    try:
        # โมเดลรุ่นใหม่ใช้เวลาคิดนานกว่าเดิม เผื่อเวลาไว้เยอะหน่อย
        res = await _post_gemini(url, payload, settings.gemini_api_key, timeout=180)
    except httpx.HTTPError as exc:
        # ข้อความของ timeout เป็นสตริงว่าง ต้องเอาชื่อคลาสมาบอกด้วยถึงจะรู้เรื่อง
        raise HTTPException(502, f"Could not reach Gemini ({type(exc).__name__}): {exc}") from exc

    if res.status_code != 200:
        # เก็บรหัสจริงไว้ใน log ด้วย เพราะข้อความบนหน้าเว็บถูกย่อจนแยกไม่ออกทีหลังว่า
        # โควตาหมด (429) หรือฝั่ง Google แน่น (503) — API key อยู่ใน header ไม่ใช่ body จึง log ได้
        log.warning("Gemini ตอบ %s (breakdown): %s", res.status_code, res.text[:200])
        raise HTTPException(502, _explain(res.status_code, res.text))

    try:
        text = res.json()["candidates"][0]["content"]["parts"][0]["text"]
        data = json.loads(text)
    except (KeyError, IndexError, ValueError) as exc:
        raise HTTPException(502, f"Could not read the Gemini response: {exc}") from exc

    # คำขอมั่ว: ให้ผู้ใช้รู้ว่าต้องพิมพ์ใหม่ แทนที่จะโชว์งานที่ AI แต่งขึ้นจากการเดา
    # ลิสต์ว่างก็นับด้วย เพราะไม่มีอะไรให้เลือกเข้าบอร์ดอยู่ดี
    unclear = data.pop("unclear", False) if isinstance(data, dict) else False
    if unclear or not (isinstance(data, dict) and data.get("subtasks")):
        # summary เป็นคำแนะนำให้พิมพ์ใหม่เฉพาะตอน unclear — ถ้าแค่ลิสต์ว่าง summary คือสรุปงาน ใช้ไม่ได้
        hint = data.get("summary", "") if unclear else ""
        raise HTTPException(
            422,
            hint or "The AI couldn't tell what to build from this — describe the feature or system",
        )

    return BreakdownResult.model_validate({**data, "mock": False})


# ---------- จับคู่ commit กับการ์ด ----------
#
# ใช้ตอนที่ commit ไม่ได้เขียนรหัสงานมา (ซึ่งเกิดบ่อยกว่าที่คิด)
# ผลลัพธ์เป็นแค่ "ข้อเสนอ" ไม่ย้ายการ์ดเอง เพราะเดาผิดแล้วงานของคนอื่นขยับ
# จะสร้างความสับสนมากกว่าประโยชน์ที่ได้

#: 0 = ไม่ตรงกับงานไหนเลย — ใช้แทน null เพราะ responseSchema ไม่รองรับ nullable
MATCH_SCHEMA = {
    "type": "object",
    "properties": {
        "number": {"type": "integer"},
        "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
        "reason": {"type": "string"},
    },
    "required": ["number", "confidence", "reason"],
}

MATCH_PROMPT = """You are a tech lead deciding which card on the board a new commit belongs to.

Commit message: "{message}"

Unfinished tasks in this project:
{tasks}

Say which task this commit most likely refers to:

1. number = the task number that fits best. Answer 0 if none of them fit
2. Never guess — if the commit message is too broad, e.g. "fix bug", "update", "wip",
   or has nothing to do with any task, answer 0
3. confidence:
   high   = the message clearly talks about the same thing as the task title
   medium = related, but not word for word
   low    = plausible, but you are not sure
4. reason explains your choice in one line (or why nothing matched). Refer to the task by
   its title, never by its number — the number is only its position in this list, not the
   task code the user sees on the card, so "task 4" would point them at the wrong card.
   Answer in English."""


class AiUnavailable(Exception):
    """เรียก Gemini ไม่ได้ (ไม่มี key, โดนบล็อกประเทศ, โควตาหมด, คำตอบอ่านไม่ได้)

    แยกจากกรณี AI ตอบว่า "ไม่ตรงกับงานไหน" ซึ่งคืน None — ผู้เรียกจะได้รู้ว่า
    ควรใช้กฎแทน (AI ไม่ได้ตอบ) หรือควรเชื่อ AI ว่าไม่มีข้อเสนอ (AI ตอบแล้ว)
    """


async def match_commit(message: str, tasks: list[dict]) -> dict | None:
    """เดาว่า commit ตรงกับงานใบไหน — คืน None เมื่อ AI ตอบว่าไม่ตรงกับงานไหน

    tasks: [{"number": 3, "title": "...", "category": "Backend"}, ...]

    โยน AiUnavailable เมื่อถาม AI ไม่สำเร็จ ให้ผู้เรียกสลับไปใช้ commit_rules แทน
    error อื่นไม่ออกไปข้างนอก เพราะฟังก์ชันนี้ถูกเรียกหลังตอบ webhook ไปแล้ว
    """
    if not tasks:
        return None
    settings = get_settings()
    if not settings.gemini_api_key:
        raise AiUnavailable("GEMINI_API_KEY is not set")

    listing = "\n".join(
        f"- number {t['number']}: {t['title']}"
        + (f"  [{t['category']}]" if t.get("category") else "")
        for t in tasks
    )
    payload = {
        "contents": [{"parts": [{"text": MATCH_PROMPT.format(message=message, tasks=listing)}]}],
        "generationConfig": {
            "responseMimeType": "application/json",
            "responseSchema": MATCH_SCHEMA,
        },
    }

    try:
        res = await _post_gemini(
            _endpoint(),
            payload,
            settings.gemini_api_key,
            timeout=120,
        )
        if res.status_code != 200:
            # ทำงานอยู่เบื้องหลัง ไม่มีใครเห็น error — ไม่ log ไว้จะไม่รู้เลยว่าเงียบเพราะอะไร
            log.warning("Gemini ตอบ %s (match_commit): %s", res.status_code, res.text[:200])
            raise AiUnavailable(f"Gemini answered {res.status_code}")
        data = json.loads(res.json()["candidates"][0]["content"]["parts"][0]["text"])
    except (httpx.HTTPError, KeyError, IndexError, ValueError) as exc:
        raise AiUnavailable(f"{type(exc).__name__}: {exc}") from exc

    number = data.get("number") or 0
    if number <= 0 or not any(t["number"] == number for t in tasks):
        return None
    return {
        "number": number,
        "confidence": data.get("confidence") or "low",
        "reason": (data.get("reason") or "")[:300],
    }
