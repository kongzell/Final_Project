import re
import secrets
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import COOKIE_NAME, MAX_AGE, current_member, make_cookie, require_member
from app.config import get_settings
from app.db import get_session
from app.models import Member
from app.passwords import hash_password, verify_password
from app.routers.github import IMPORT_COLORS, auto_join_projects
from app.schemas import AuthStatus, LoginIn, MemberUpdate, MeOut, RegisterIn

#: ชื่อ@โดเมน.นามสกุล ไม่มีช่องว่าง — แค่มี "@" อย่างเดิม "a@" กับ "@@@" ก็ผ่าน
#: ไม่ได้ตรวจตามมาตรฐานเต็ม (ยาวมากและยังส่งไม่ถึงอยู่ดี) แค่กันพิมพ์ผิดที่เห็นชัด
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def looks_like_email(value: str) -> bool:
    return bool(_EMAIL.match(value))


router =APIRouter(prefix="/api/auth", tags=["auth"])

AUTHORIZE = "https://github.com/login/oauth/authorize"
TOKEN = "https://github.com/login/oauth/access_token"
USER_API = "https://api.github.com/user"

#: read:user  = โปรไฟล์คนที่ล็อกอิน
#: read:org   = รายชื่อสมาชิก org/team
#: repo       = จำเป็นสำหรับอ่าน collaborator ของ repo (GitHub บังคับ ไม่มี scope ที่แคบกว่านี้)
SCOPES = "read:user read:org repo"

#: state ของ OAuth เก็บใน cookie ของเบราว์เซอร์ที่กดล็อกอินเอง ไม่ใช่ในหน่วยความจำรวม
#: ถ้าเก็บรวม คนร้ายเอาลิงก์ callback ของบัญชีตัวเองให้เหยื่อกด เหยื่อจะล็อกอินเป็นคนร้ายได้
STATE_COOKIE = "3work_oauth_state"
STATE_MAX_AGE = 10 * 60


@router.get("/status", response_model=AuthStatus)
async def status(member: Member | None = Depends(current_member)) -> AuthStatus:
    settings = get_settings()
    return AuthStatus(
        configured=settings.github_ready,
        signup_open=settings.allow_signup,
        member=MeOut.model_validate(member) if member else None,
    )


# ---------- บัญชีแบบธรรมดา ----------
#
# อยู่ร่วมกับ GitHub OAuth ในตาราง members เดียวกัน ต่างกันแค่คอลัมน์ที่กรอก
# บัญชีแบบนี้ไม่มี token ของ GitHub จึงใช้ฟีเจอร์ที่ต้องเรียก GitHub API ไม่ได้
# (ดึง collaborator, ฟีด commit) — endpoint พวกนั้นบอกผู้ใช้เองผ่าน _need_token
# ส่วน webhook ยังทำงานตามปกติเพราะเป็นฝั่งเซิร์ฟเวอร์


@router.post("/register", response_model=MeOut, status_code=201)
async def register(
    payload: RegisterIn,
    request: Request,
    response: Response,
    session: AsyncSession = Depends(get_session),
) -> Member:
    """สมัครแล้วล็อกอินให้เลย — ยังไม่เห็นโปรเจคไหนจนกว่าจะมีคนเพิ่มเข้า เหมือนบัญชี GitHub"""
    if not get_settings().allow_signup:
        raise HTTPException(403, "Sign-up is closed — ask a project owner to create your account")

    username = payload.username.lower()
    taken = await session.scalar(select(Member.id).where(Member.username == username))
    if taken is not None:
        raise HTTPException(409, "That username is already taken")

    email = (payload.email or "").strip() or None
    if email and not looks_like_email(email):
        raise HTTPException(400, "That does not look like an email address")

    # สีสุ่มจากชุดเดียวกับตอนดึงคนจาก GitHub — ไม่มีรูปโปรไฟล์ avatar จะโชว์ตัวย่อชื่อบนสีนี้
    count = await session.scalar(select(func.count()).select_from(Member)) or 0
    member = Member(
        name=payload.name.strip(),
        role="Member",
        color=IMPORT_COLORS[count % len(IMPORT_COLORS)],
        username=username,
        password_hash=hash_password(payload.password),
        email=email,
    )
    session.add(member)
    await session.commit()
    await session.refresh(member)
    _set_cookie(response, member.id, request)
    return member


@router.post("/login", response_model=MeOut)
async def login(
    payload: LoginIn,
    request: Request,
    response: Response,
    session: AsyncSession = Depends(get_session),
) -> Member:
    member = await session.scalar(select(Member).where(Member.username == payload.username.lower()))
    # ข้อความเดียวกันไม่ว่าจะผิดตรงไหน — ไม่บอกว่ามี username นี้อยู่หรือไม่
    # และตรวจรหัสเสมอแม้หาคนไม่เจอ ให้เวลาตอบใกล้เคียงกันทั้งสองกรณี
    ok = verify_password(payload.password, member.password_hash if member else None)
    if not ok or member is None:
        raise HTTPException(401, "Username or password is incorrect")
    _set_cookie(response, member.id, request)
    return member


@router.get("/github")
async def start_github(request: Request) -> RedirectResponse:
    settings = get_settings()
    if not settings.github_ready:
        raise HTTPException(
            503,
            "GITHUB_CLIENT_ID / GITHUB_CLIENT_SECRET are not set — "
            "create an OAuth App at https://github.com/settings/developers and put them in .env",
        )
    state = secrets.token_urlsafe(24)
    params = {
        "client_id": settings.github_client_id,
        "redirect_uri": settings.github_callback_url,
        "scope": SCOPES,
        "state": state,
    }
    response = RedirectResponse(f"{AUTHORIZE}?{urlencode(params)}")
    # SameSite=Lax ยังถูกส่งตอน GitHub redirect กลับมา เพราะเป็นการเปิดหน้าตรง ๆ แบบ GET
    response.set_cookie(
        STATE_COOKIE,
        state,
        max_age=STATE_MAX_AGE,
        httponly=True,
        samesite="lax",
        secure=request.url.scheme == "https",
        path="/api/auth",
    )
    return response


@router.get("/github/callback")
async def github_callback(
    request: Request,
    code: str = "",
    state: str = "",
    session: AsyncSession = Depends(get_session),
) -> RedirectResponse:
    settings = get_settings()
    expected = request.cookies.get(STATE_COOKIE)
    if not state or not expected or not secrets.compare_digest(state, expected):
        raise HTTPException(400, "Invalid state — please sign in again")
    if not code:
        raise HTTPException(400, "GitHub did not send a code back")

    async with httpx.AsyncClient(timeout=30) as client:
        token_res = await client.post(
            TOKEN,
            headers={"Accept": "application/json"},
            data={
                "client_id": settings.github_client_id,
                "client_secret": settings.github_client_secret,
                "code": code,
                "redirect_uri": settings.github_callback_url,
            },
        )
        token = token_res.json().get("access_token")
        if not token:
            raise HTTPException(502, f"Token exchange failed: {token_res.text[:200]}")

        user_res = await client.get(
            USER_API,
            headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"},
        )
        if user_res.status_code != 200:
            raise HTTPException(502, f"Could not read the profile: {user_res.status_code}")
        profile = user_res.json()

    member = await _upsert_member(session, profile, token)
    # เข้าโปรเจคที่ผูกกับ repo ของตัวเองให้เลย จะได้ไม่เจอหน้าเปล่าตอนล็อกอินครั้งแรก
    await auto_join_projects(session, member)
    response = RedirectResponse(url="/", status_code=303)
    _set_cookie(response, member.id, request)
    # ใช้แล้วทิ้ง — กันการเอา state เดิมมาใช้ซ้ำ
    response.delete_cookie(STATE_COOKIE, path="/api/auth")
    return response


@router.patch("/me", response_model=MeOut)
async def update_me(
    payload: MemberUpdate,
    member: Member = Depends(require_member),
    session: AsyncSession = Depends(get_session),
) -> Member:
    """เปลี่ยนบทบาทของตัวเอง — GitHub ไม่มีข้อมูลตำแหน่งงาน ต้องเลือกเอง"""
    if payload.role is not None:
        member.role = payload.role
    if payload.color is not None:
        member.color = payload.color
    if payload.email is not None:
        # ว่าง = เลิกรับแจ้งเตือน เก็บเป็น NULL ไม่ใช่สตริงว่าง
        cleaned = payload.email.strip()
        if cleaned and not looks_like_email(cleaned):
            raise HTTPException(400, "That does not look like an email address")
        member.email = cleaned or None
    await session.commit()
    await session.refresh(member)
    return member


@router.post("/logout", status_code=204)
async def logout(response: Response) -> None:
    response.delete_cookie(COOKIE_NAME, path="/")


# ---------- helper ----------

def _set_cookie(response: Response, member_id: str, request: Request) -> None:
    response.set_cookie(
        COOKIE_NAME,
        make_cookie(member_id),
        max_age=MAX_AGE,
        httponly=True,
        samesite="lax",
        # ตั้ง secure เฉพาะตอนเสิร์ฟผ่าน https ไม่งั้น cookie จะไม่ติดบน localhost
        secure=request.url.scheme == "https",
        path="/",
    )


async def _upsert_member(session: AsyncSession, profile: dict, token: str) -> Member:
    """หา member จาก github_id ถ้าไม่มีก็สร้างใหม่"""
    github_id = str(profile["id"])
    member = await session.scalar(select(Member).where(Member.github_id == github_id))

    if member is None:
        member = Member(
            name=profile.get("name") or profile["login"],
            role="Member",
            color="#7b68ee",
            github_id=github_id,
            # เติมจาก GitHub แค่ตอนสร้างบัญชี หลังจากนั้นอีเมลเป็นของผู้ใช้ตั้งเองในเว็บ
            # ถ้าเติมทุกครั้งที่ล็อกอิน คนที่ลบอีเมลเพื่อเลิกรับแจ้งเตือนจะได้อีเมลกลับมาเอง
            # และคนที่ตั้งอีเมล private บน GitHub จะโดนทับเป็นว่างจนแจ้งเตือนหยุดส่ง
            email=profile.get("email"),
        )
        session.add(member)

    member.github_login = profile["login"]
    member.avatar_url = profile.get("avatar_url")
    member.token = token
    await session.commit()
    await session.refresh(member)
    return member
