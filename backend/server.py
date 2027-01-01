from dotenv import load_dotenv
from pathlib import Path
from copy import deepcopy

ROOT_DIR = Path(__file__).parent
load_dotenv(ROOT_DIR / '.env')

import os
import logging
import hashlib
import hmac
import re
import unicodedata
import uuid
from datetime import datetime, timezone, timedelta
from typing import Optional, List, Dict, Any
from urllib.parse import quote

import bcrypt
import jwt as pyjwt
from fastapi import FastAPI, APIRouter, HTTPException, Depends, Request, WebSocket, WebSocketDisconnect, Query
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from starlette.middleware.cors import CORSMiddleware
from motor.motor_asyncio import AsyncIOMotorClient
from pydantic import BaseModel, EmailStr, Field, ConfigDict, StrictInt

try:
    from .battle_waiting_room import redact_waiting_host
    from .battle_completion_recovery import redact_completion_participant
    from .battle_admission import redact_admission_participant, safety_token_key
    from .block_audit_recovery import retain_block_audit_once
    from .game_tables import mount_table_routes
    from .release_identity import backend_source_fingerprint
except ImportError:
    from battle_waiting_room import redact_waiting_host
    from battle_completion_recovery import redact_completion_participant
    from battle_admission import redact_admission_participant, safety_token_key
    from block_audit_recovery import retain_block_audit_once
    from game_tables import mount_table_routes
    from release_identity import backend_source_fingerprint

# Capture at process startup; editing files cannot relabel an already running process.
BACKEND_SOURCE_FINGERPRINT = backend_source_fingerprint()

# ---------- Config ----------
JWT_ALGORITHM = "HS256"
ACCESS_TOKEN_MINUTES = 60 * 24 * 7  # 7 days for MVP simplicity
TERMS_VERSION = "2026-08-20"

GAME_IDS = {"memory", "snakes", "connect4", "checkers", "rps", "crazy8", "chess", "uno", "ludo", "scrabble", "dominoes", "spades", "gofish", "oldmaid", "jenga"}
GAME_META = {
    "memory": {"name": "Memory Match", "score_dir": "asc"},   # lower moves better
    "snakes": {"name": "Snakes & Ladders", "score_dir": "desc"},
    "connect4": {"name": "Connect Four", "score_dir": "desc"},
    "checkers": {"name": "Checkers", "score_dir": "desc"},
    "rps": {"name": "Rock Paper Scissors", "score_dir": "desc"},
    "crazy8": {"name": "Crazy Eights", "score_dir": "desc"},
    "chess": {"name": "Chess", "score_dir": "desc"},
    "uno": {"name": "Wild Cards", "score_dir": "desc"},
    "ludo": {"name": "Ludo", "score_dir": "desc"},
    "scrabble": {"name": "Word Tiles", "score_dir": "desc"},
    "dominoes": {"name": "Dominoes", "score_dir": "desc"},
    "spades": {"name": "Spades", "score_dir": "desc"},
    "gofish": {"name": "Go Fish", "score_dir": "desc"},
    "oldmaid": {"name": "Old Maid", "score_dir": "desc"},
    "jenga": {"name": "Tumble Tower", "score_dir": "desc"},
}

# ---------- Themes ----------
THEMES = [
    {"id": "neon", "name": "Neon Arcade", "unlock_xp": 0, "primary": "#FF479A", "accent": "#00F0FF"},
    {"id": "gameboy", "name": "Gameboy", "unlock_xp": 250, "primary": "#9BBC0F", "accent": "#8BAC0F"},
    {"id": "crt", "name": "Retro CRT", "unlock_xp": 750, "primary": "#39FF14", "accent": "#00F0FF"},
    {"id": "arcade", "name": "Coin-op Arcade", "unlock_xp": 1500, "primary": "#FF3B3B", "accent": "#FFD100"},
]
THEME_BY_ID = {t["id"]: t for t in THEMES}


def unlocked_themes_for(xp: int) -> list:
    return [t["id"] for t in THEMES if int(xp) >= int(t["unlock_xp"])]


# ---------- Badges ----------
# List of badges. Each badge: {id, name, desc, icon, check(user, ctx)->bool}
BADGES = [
    {"id": "first_win", "name": "First Blood", "desc": "Win your first game", "icon": "🩸", "color": "#FF479A"},
    {"id": "wins_5", "name": "Hot Streak", "desc": "Win 5 games total", "icon": "🔥", "color": "#FFD100"},
    {"id": "wins_25", "name": "Champion", "desc": "Win 25 games total", "icon": "🏆", "color": "#FFD100"},
    {"id": "wins_100", "name": "Legend", "desc": "Win 100 games total", "icon": "👑", "color": "#39FF14"},
    {"id": "plays_10", "name": "Regular", "desc": "Play 10 games", "icon": "🎮", "color": "#00F0FF"},
    {"id": "plays_50", "name": "Enthusiast", "desc": "Play 50 games", "icon": "🎯", "color": "#00F0FF"},
    {"id": "streak_3", "name": "Warmed Up", "desc": "3-day daily-challenge streak", "icon": "🕯", "color": "#FF479A"},
    {"id": "streak_7", "name": "On Fire", "desc": "7-day daily-challenge streak", "icon": "🔥", "color": "#FF479A"},
    {"id": "streak_30", "name": "Devotee", "desc": "30-day daily-challenge streak", "icon": "🌟", "color": "#FFD100"},
    {"id": "streak_100", "name": "Immortal", "desc": "100-day daily-challenge streak", "icon": "💎", "color": "#00F0FF"},
    {"id": "chess_win", "name": "Grandmaster", "desc": "Win a Chess game", "icon": "♛", "color": "#FFFFFF"},
    {"id": "scrabble_win", "name": "Word Smith", "desc": "Beat par in Word Tiles", "icon": "🔤", "color": "#39FF14"},
    {"id": "jenga_10", "name": "Steady Hand", "desc": "Pull 10 blocks in Tumble Tower", "icon": "🗼", "color": "#FF9500"},
    {"id": "battle_win", "name": "Duelist", "desc": "Win a Friend Battle", "icon": "⚔", "color": "#FF479A"},
    {"id": "all_games", "name": "Collector", "desc": "Play every game at least once", "icon": "🎪", "color": "#FFD100"},
]
BADGE_BY_ID = {b["id"]: b for b in BADGES}


def compute_earned_badges(user: dict, ctx: Optional[Dict[str, Any]] = None) -> list:
    """Return badge ids the user qualifies for right now."""
    stats = user.get("stats") or {}
    ctx = ctx or {}
    earned = []
    total_wins = int(user.get("total_wins", 0))
    total_plays = int(user.get("total_plays", 0))
    streak = int(user.get("streak", 0))
    if total_wins >= 1:
        earned.append("first_win")
    if total_wins >= 5:
        earned.append("wins_5")
    if total_wins >= 25:
        earned.append("wins_25")
    if total_wins >= 100:
        earned.append("wins_100")
    if total_plays >= 10:
        earned.append("plays_10")
    if total_plays >= 50:
        earned.append("plays_50")
    if streak >= 3:
        earned.append("streak_3")
    if streak >= 7:
        earned.append("streak_7")
    if streak >= 30:
        earned.append("streak_30")
    if streak >= 100:
        earned.append("streak_100")
    if int((stats.get("chess") or {}).get("wins", 0)) >= 1:
        earned.append("chess_win")
    if int((stats.get("scrabble") or {}).get("wins", 0)) >= 1:
        earned.append("scrabble_win")
    if int((stats.get("jenga") or {}).get("best", 0)) >= 10:
        earned.append("jenga_10")
    if ctx.get("battle_win"):
        earned.append("battle_win")
    if all(int((stats.get(g) or {}).get("plays", 0)) >= 1 for g in GAME_IDS):
        earned.append("all_games")
    return earned

# XP awarded
XP_PLAY = 5
XP_WIN = 25
XP_DAILY_BONUS = 100

# Rotating daily challenges keyed by day-of-year % N
DAILY_CHALLENGES = [
    {"id": "win-memory", "title": "Match Master", "desc": "Win 1 Memory Match game", "game_id": "memory", "type": "win", "goal": 1},
    {"id": "win-connect4", "title": "Four in a Row", "desc": "Win 1 Connect Four game", "game_id": "connect4", "type": "win", "goal": 1},
    {"id": "win-rps", "title": "Hands of Fate", "desc": "Win 1 Rock Paper Scissors series", "game_id": "rps", "type": "win", "goal": 1},
    {"id": "win-checkers", "title": "Board Sweep", "desc": "Win 1 Checkers game", "game_id": "checkers", "type": "win", "goal": 1},
    {"id": "win-crazy8", "title": "Empty Hand", "desc": "Win 1 Crazy Eights game", "game_id": "crazy8", "type": "win", "goal": 1},
    {"id": "win-chess", "title": "Grandmaster", "desc": "Win 1 Chess game", "game_id": "chess", "type": "win", "goal": 1},
    {"id": "win-uno", "title": "Wild Card", "desc": "Win 1 Wild Cards game", "game_id": "uno", "type": "win", "goal": 1},
    {"id": "win-ludo", "title": "Home Run", "desc": "Get all your Ludo tokens home", "game_id": "ludo", "type": "win", "goal": 1},
    {"id": "win-scrabble", "title": "Word Wizard", "desc": "Beat par in Word Tiles", "game_id": "scrabble", "type": "win", "goal": 1},
    {"id": "win-dominoes", "title": "Chain Reaction", "desc": "Win 1 Dominoes match", "game_id": "dominoes", "type": "win", "goal": 1},
    {"id": "win-gofish", "title": "Angler", "desc": "Win 1 Go Fish match", "game_id": "gofish", "type": "win", "goal": 1},
    {"id": "win-oldmaid", "title": "Not Today", "desc": "Avoid the Old Maid", "game_id": "oldmaid", "type": "win", "goal": 1},
    {"id": "play-3", "title": "Warm Up", "desc": "Play any 3 games today", "game_id": None, "type": "plays", "goal": 3},
    {"id": "win-2", "title": "Double Down", "desc": "Win any 2 games today", "game_id": None, "type": "wins", "goal": 2},
]


def streak_multiplier(streak: int) -> float:
    if streak >= 100:
        return 5.0
    if streak >= 30:
        return 3.0
    if streak >= 7:
        return 2.0
    if streak >= 3:
        return 1.5
    return 1.0


def today_str() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def get_todays_challenge() -> Dict[str, Any]:
    d = datetime.now(timezone.utc).date()
    day_index = d.toordinal() % len(DAILY_CHALLENGES)
    return DAILY_CHALLENGES[day_index]

# ---------- DB ----------
mongo_url = os.environ['MONGO_URL']
client = AsyncIOMotorClient(mongo_url)
db = client[os.environ['DB_NAME']]

# ---------- App ----------
app = FastAPI(title="RMC CLASSICS API")
api = APIRouter(prefix="/api")

app.add_middleware(
    CORSMiddleware,
    allow_credentials=True,
    allow_origins=os.environ.get('CORS_ORIGINS', '*').split(','),
    allow_methods=["*"],
    allow_headers=["*"],
)

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(name)s - %(levelname)s - %(message)s')
# HTTPX INFO request lines include subscriber IDs in RevenueCat URLs. Keep
# library diagnostics at WARNING; application lookup failures log only status.
logging.getLogger("httpx").setLevel(logging.WARNING)
logger = logging.getLogger("rmc")

security = HTTPBearer(auto_error=False)


# ---------- Helpers ----------
def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


def verify_password(plain: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(plain.encode("utf-8"), hashed.encode("utf-8"))
    except Exception:
        return False


def get_jwt_secret() -> str:
    return os.environ["JWT_SECRET"]


def create_access_token(user_id: str, email: str, operator_session_id: Optional[str] = None) -> str:
    payload = {
        "sub": user_id,
        "email": email,
        "exp": datetime.now(timezone.utc) + timedelta(minutes=ACCESS_TOKEN_MINUTES),
        "type": "access",
    }
    if operator_session_id is not None:
        payload["operator_session_id"] = operator_session_id
    return pyjwt.encode(payload, get_jwt_secret(), algorithm=JWT_ALGORITHM)


def empty_stats() -> Dict[str, Any]:
    return {gid: {"plays": 0, "wins": 0, "best_score": None} for gid in GAME_IDS}


def public_user(doc: dict) -> dict:
    xp = int(doc.get("xp", 0))
    unlocked_themes = list(set((doc.get("unlocked_themes") or []) + unlocked_themes_for(xp)))
    return {
        "id": doc["id"],
        "account_deletion_pending": bool(doc.get("account_deletion_pending", False)),
        "email": doc["email"],
        "name": doc.get("name", ""),
        "avatar": doc.get("avatar"),
        "stats": doc.get("stats", empty_stats()),
        "total_wins": doc.get("total_wins", 0),
        "total_plays": doc.get("total_plays", 0),
        "xp": xp,
        "streak": doc.get("streak", 0),
        "streak_last_date": doc.get("streak_last_date"),
        "freezes_available": int(doc.get("freezes_available", 1)),
        "freezes_last_refill": doc.get("freezes_last_refill"),
        "badges": doc.get("badges", []),
        "theme": doc.get("theme", "neon"),
        "unlocked_themes": unlocked_themes,
        "terms_accepted": (
            bool(doc.get("terms_accepted_at"))
            and doc.get("terms_version") == TERMS_VERSION
        ),
        "terms_version": doc.get("terms_version"),
        "created_at": doc.get("created_at"),
    }


async def get_current_user(
    request: Request,
    creds: Optional[HTTPAuthorizationCredentials] = Depends(security),
) -> dict:
    token = None
    if creds and creds.credentials:
        token = creds.credentials
    else:
        auth = request.headers.get("Authorization", "")
        if auth.startswith("Bearer "):
            token = auth[7:]
    if not token:
        raise HTTPException(status_code=401, detail="Not authenticated")
    try:
        payload = pyjwt.decode(token, get_jwt_secret(), algorithms=[JWT_ALGORITHM])
        if payload.get("type") != "access":
            raise HTTPException(status_code=401, detail="Invalid token type")
        user = await db.users.find_one({"id": payload["sub"]}, {"_id": 0})
        if not user or user.get("disabled"):
            raise HTTPException(status_code=401, detail="User not found")
        if user.get("role") == "moderation_operator" and (
            not user.get("operator_session_id")
            or payload.get("operator_session_id") != user["operator_session_id"]
        ):
            raise HTTPException(status_code=401, detail="Operator session expired; sign in again")
        if (
            user.get("role") != "moderation_operator"
            and (
                not user.get("terms_accepted_at")
                or user.get("terms_version") != TERMS_VERSION
            )
        ):
            raise HTTPException(status_code=403, detail="Terms acceptance required")
        return user
    except pyjwt.ExpiredSignatureError:
        raise HTTPException(status_code=401, detail="Token expired")
    except pyjwt.InvalidTokenError:
        raise HTTPException(status_code=401, detail="Invalid token")


async def get_active_user(user: dict = Depends(get_current_user)) -> dict:
    """Require gameplay access while leaving authenticated deletion recovery available."""
    if user.get("account_deletion_pending"):
        raise HTTPException(status_code=401, detail="Account is being deleted")
    return user


async def get_moderation_operator(user: dict = Depends(get_current_user)) -> dict:
    """Require an explicitly provisioned moderation operator account."""
    if user.get("account_deletion_pending"):
        raise HTTPException(status_code=401, detail="Account is being deleted")
    if user.get("role") != "moderation_operator":
        raise HTTPException(status_code=403, detail="Moderation operator access required")
    return user


async def get_optional_current_user(
    request: Request,
    creds: Optional[HTTPAuthorizationCredentials] = Depends(security),
) -> Optional[dict]:
    """Return the signed-in account when present while keeping rankings public."""
    try:
        return await get_current_user(request, creds)
    except HTTPException:
        return None


# ---------- Public profile safety ----------
# Usernames are the app's only public free-text UGC. Normalize and filter them
# before persistence so objectionable material and off-platform contact details
# do not reach friends, battles, or leaderboards.
_BLOCKED_PLAYER_NAME_TERMS = {
    "bitch", "cunt", "faggot", "fuck", "nazi", "nigga", "nigger",
    "porn", "rape", "shit", "whore",
}


def _validated_player_name(value: str) -> str:
    name = unicodedata.normalize("NFKC", value or "")
    name = " ".join(name.split())
    if not 1 <= len(name) <= 60:
        raise HTTPException(status_code=400, detail="Nickname must be between 1 and 60 characters")
    if any(unicodedata.category(char).startswith("C") for char in name):
        raise HTTPException(status_code=400, detail="Nickname contains unsupported characters")

    lowered = name.casefold()
    tokens = re.findall(r"[a-z0-9]+", lowered)
    compact = re.sub(r"[^a-z0-9]+", "", lowered)
    if compact in _BLOCKED_PLAYER_NAME_TERMS or any(
        token in _BLOCKED_PLAYER_NAME_TERMS for token in tokens
    ):
        raise HTTPException(status_code=400, detail="Please choose an appropriate nickname")
    if (
        re.search(r"(?:https?://|www\.|[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,})", lowered)
        or re.search(r"(?:\+?\d[\s().-]*){7,}", name)
    ):
        raise HTTPException(status_code=400, detail="Nicknames cannot contain links or contact information")
    return name


def _public_player_name(doc: dict, fallback: str = "Player") -> str:
    """Return a safe display name for any other-user/public response."""
    try:
        return _validated_player_name(doc.get("name", ""))
    except HTTPException:
        return fallback


# ---------- Models ----------
class RegisterIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=6, max_length=128)
    name: str = Field(min_length=1, max_length=60)
    accepted_terms: bool = False


class LoginIn(BaseModel):
    email: EmailStr
    password: str
    accepted_terms: bool = False


class AccountDeletionIn(BaseModel):
    password: str = Field(min_length=1, max_length=128)


class SubmitScoreIn(BaseModel):
    model_config = ConfigDict(extra="ignore")
    game_id: str
    won: bool = False
    score: Optional[float] = None  # game-specific metric


# ---------- Auth Endpoints ----------
@api.post("/auth/register")
async def register(body: RegisterIn):
    if not body.accepted_terms:
        raise HTTPException(status_code=400, detail="You must accept the Terms of Use and Privacy Policy")
    # bcrypt 4.x ignores bytes beyond 72. Reject new ambiguous credentials,
    # while retaining legacy verification for login and account deletion.
    if len(body.password.encode("utf-8")) > 72:
        raise HTTPException(status_code=400, detail="Password is too long. Please choose a shorter password.")
    email = body.email.lower().strip()
    existing = await db.users.find_one({"email": email})
    if existing:
        raise HTTPException(status_code=400, detail="Email already registered")
    user_id = str(uuid.uuid4())
    doc = {
        "id": user_id,
        "email": email,
        "name": _validated_player_name(body.name),
        "password_hash": hash_password(body.password),
        "avatar": None,
        "stats": empty_stats(),
        "total_wins": 0,
        "total_plays": 0,
        "xp": 0,
        "daily": {"date": None, "progress": 0, "claimed": False},
        "terms_accepted_at": datetime.now(timezone.utc).isoformat(),
        "terms_version": TERMS_VERSION,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    await db.users.insert_one(doc)
    token = create_access_token(user_id, email)
    return {"user": public_user(doc), "token": token}


@api.post("/auth/login")
async def login(body: LoginIn):
    email = body.email.lower().strip()
    user = await db.users.find_one({"email": email}, {"_id": 0})
    if not user or user.get("disabled") or not verify_password(body.password, user["password_hash"]):
        raise HTTPException(status_code=401, detail="Invalid email or password")
    if not body.accepted_terms:
        raise HTTPException(status_code=400, detail="You must accept the Terms of Use and Privacy Policy")

    if (
        not user.get("terms_accepted_at")
        or user.get("terms_version") != TERMS_VERSION
    ):
        accepted_at = datetime.now(timezone.utc).isoformat()
        await db.users.update_one(
            {"id": user["id"]},
            {"$set": {
                "terms_accepted_at": accepted_at,
                "terms_version": TERMS_VERSION,
            }},
        )
        user["terms_accepted_at"] = accepted_at
        user["terms_version"] = TERMS_VERSION

    # Deletion may complete after the initial credential lookup. Do not return
    # a successful login or cached profile for an account that is now gone.
    current = await db.users.find_one(
        {"id": user["id"]}, {"_id": 0, "id": 1, "account_deletion_pending": 1},
    )
    if not current:
        raise HTTPException(status_code=401, detail="Invalid email or password")
    user["account_deletion_pending"] = bool(current.get("account_deletion_pending", False))
    token = create_access_token(
        user["id"], user["email"],
        user.get("operator_session_id") if user.get("role") == "moderation_operator" else None,
    )
    return {"user": public_user(user), "token": token}


@api.get("/auth/me")
async def me(user: dict = Depends(get_current_user)):
    # heartbeat: update last_seen
    await db.users.update_one(
        {"id": user["id"]},
        {"$set": {"last_seen": datetime.now(timezone.utc).isoformat()}},
    )
    updated = await db.users.find_one({"id": user["id"]}, {"_id": 0})
    if not updated:
        raise HTTPException(status_code=401, detail="User not found")
    return {"user": public_user(updated)}


@api.post("/auth/logout")
async def logout():
    return {"ok": True}


# ---------- Apple Review Compliance 2026-08-20 ----------
def _deleted_account_ref(user_id: str) -> str:
    """Create a stable, non-reversible reference for retained integrity evidence."""
    digest = hmac.new(
        get_jwt_secret().encode("utf-8"),
        f"deleted-account:{user_id}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return f"deleted:{digest}"


@api.delete("/auth/account")
async def delete_account(body: AccountDeletionIn, user: dict = Depends(get_current_user)):
    """Delete personal account data while preserving pseudonymous integrity evidence."""
    if not verify_password(body.password, user["password_hash"]):
        raise HTTPException(status_code=401, detail="Current password is incorrect")

    uid = user["id"]
    deleted_ref = _deleted_account_ref(uid)
    # Fence score writes before removing dependent records. A failed cleanup can
    # still be retried through this password-confirmed endpoint.
    await db.users.update_one({"id": uid}, {"$set": {"account_deletion_pending": True}})
    await db.users.update_many({}, {"$pull": {"friend_ids": uid, "blocked_user_ids": uid,
        "block_audit_intents": {"target_ref": deleted_ref}},
        "$unset": {"battle_safety_tokens." + safety_token_key(uid): ""}})
    await db.game_events.delete_many({"user_id": uid})
    await db.game_tables.delete_many({"participant_ids": uid})
    await redact_completion_participant(db.battle_completions, uid)
    await redact_admission_participant(db.battle_admissions, uid)
    await redact_waiting_host(db.battle_waiting_rooms, uid)
    await db.safety_reports.update_many(
        {"reporter_user_id": uid},
        {"$set": {
            "reporter_user_id": deleted_ref,
            "reporter_user_deleted": True,
        }},
    )
    await db.safety_reports.update_many(
        {"reported_user_id": uid},
        {"$set": {
            "reported_user_id": deleted_ref,
            "reported_user_deleted": True,
        }},
    )
    await db.safety_reports.update_many(
        {"resolved_by_user_id": uid},
        {"$set": {
            "resolved_by_user_id": deleted_ref,
            "resolved_by_user_deleted": True,
        }},
    )
    await db.iap_events.update_many(
        {"app_user_id": uid},
        {"$set": {
            "app_user_id": deleted_ref,
            "account_deleted": True,
        }},
    )
    await db.users.delete_one({"id": uid})
    for room_id, room in list(_battle_rooms.items()):
        if uid in (room.get("host_id"), room.get("guest_id")):
            _battle_rooms.pop(room_id, None)
    logger.info("Account deletion completed with pseudonymous integrity retention")
    return {"ok": True, "deleted": True}


# ---------- Game / Score Endpoints ----------
@api.post("/games/submit")
async def submit_score(body: SubmitScoreIn, user: dict = Depends(get_current_user)):
    if user.get("account_deletion_pending"):
        raise HTTPException(status_code=401, detail="Account is being deleted")
    # Compare the scoring inputs in the same atomic write as the new progress.
    # A purchase or another score cannot be overwritten by a stale snapshot.
    # Recompute at most twice; no event is inserted for a rejected attempt.
    for attempt in range(3):
        score_guard = {"id": user["id"], "account_deletion_pending": {"$ne": True}}
        for field in ("stats", "total_wins", "total_plays", "xp", "daily", "streak",
                      "streak_last_date", "freezes_available", "freezes_last_refill"):
            score_guard[field] = {"$eq": deepcopy(user[field])} if field in user else {"$exists": False}
        gid = body.game_id
        if gid not in GAME_IDS:
            raise HTTPException(status_code=400, detail="Unknown game_id")
        stats = user.get("stats") or empty_stats()
        gstat = stats.get(gid) or {"plays": 0, "wins": 0, "best_score": None}
        gstat["plays"] = int(gstat.get("plays", 0)) + 1
        if body.won:
            gstat["wins"] = int(gstat.get("wins", 0)) + 1
        if body.score is not None:
            direction = GAME_META[gid]["score_dir"]
            current = gstat.get("best_score")
            if current is None:
                gstat["best_score"] = body.score
            elif direction == "asc" and body.score < current:
                gstat["best_score"] = body.score
            elif direction == "desc" and body.score > current:
                gstat["best_score"] = body.score
        stats[gid] = gstat
        total_plays = sum(int(s.get("plays", 0)) for s in stats.values())
        total_wins = sum(int(s.get("wins", 0)) for s in stats.values())

        # XP with streak multiplier
        streak = int(user.get("streak", 0))
        mult = streak_multiplier(streak)
        base_xp = XP_PLAY + (XP_WIN if body.won else 0)
        xp_gain = int(base_xp * mult)

        # Daily challenge progress
        today = today_str()
        daily = user.get("daily") or {}
        if daily.get("date") != today:
            daily = {"date": today, "progress": 0, "claimed": False}
        challenge = get_todays_challenge()
        matches = False
        if not daily.get("claimed"):
            if challenge["type"] == "win" and body.won and challenge.get("game_id") == gid:
                daily["progress"] = int(daily.get("progress", 0)) + 1
                matches = True
            elif challenge["type"] == "wins" and body.won:
                daily["progress"] = int(daily.get("progress", 0)) + 1
                matches = True
            elif challenge["type"] == "plays":
                daily["progress"] = int(daily.get("progress", 0)) + 1
                matches = True
        challenge_completed = False
        new_streak = streak
        freeze_used = False
        freezes_available = int(user.get("freezes_available", 1))
        freezes_last_refill = user.get("freezes_last_refill")
        today_date = datetime.now(timezone.utc).date()

        # Refill to a minimum of one every 7 days; never discard unused credits.
        if not freezes_last_refill:
            freezes_available = max(freezes_available, 1)
            freezes_last_refill = today
        else:
            try:
                last_refill_date = datetime.strptime(freezes_last_refill, "%Y-%m-%d").date()
                if (today_date - last_refill_date).days >= 7:
                    freezes_available = max(freezes_available, 1)
                    freezes_last_refill = today
            except Exception:
                freezes_available = max(freezes_available, 1)
                freezes_last_refill = today

        if matches and not daily.get("claimed") and int(daily.get("progress", 0)) >= int(challenge["goal"]):
            daily["claimed"] = True
            last_claim = user.get("streak_last_date")
            yesterday = (today_date - timedelta(days=1)).strftime("%Y-%m-%d")
            day_before = (today_date - timedelta(days=2)).strftime("%Y-%m-%d")
            if last_claim == yesterday:
                new_streak = streak + 1
            elif last_claim == today:
                new_streak = streak
            elif last_claim == day_before and freezes_available > 0:
                # Use a streak freeze to preserve
                new_streak = streak + 1
                freezes_available -= 1
                freeze_used = True
            else:
                new_streak = 1
            mult_after = streak_multiplier(new_streak)
            bonus = int(XP_DAILY_BONUS * mult_after)
            xp_gain += bonus
            challenge_completed = True

        new_xp = int(user.get("xp", 0)) + xp_gain

        update_fields = {
            "stats": stats,
            "total_wins": total_wins,
            "total_plays": total_plays,
            "xp": new_xp,
            "daily": daily,
            "freezes_available": freezes_available,
            "freezes_last_refill": freezes_last_refill,
        }
        if challenge_completed:
            update_fields["streak"] = new_streak
            update_fields["streak_last_date"] = today

        result = await db.users.update_one(
            score_guard,
            {"$set": update_fields},
        )
        if result.matched_count:
            break
        current = await db.users.find_one({"id": user["id"]}, {"_id": 0})
        if not current or current.get("account_deletion_pending"):
            raise HTTPException(status_code=401, detail="Account is being deleted")
        if attempt == 2:
            raise HTTPException(status_code=409, detail="Game progress changed; please retry")
        user = current
    event_id = str(uuid.uuid4())
    await db.game_events.insert_one({
        "id": event_id,
        "user_id": user["id"],
        "game_id": gid,
        "won": body.won,
        "score": body.score,
        "created_at": datetime.now(timezone.utc).isoformat(),
    })
    updated = await db.users.find_one({"id": user["id"]}, {"_id": 0})

    # Deletion may have cleaned events while this insert was in flight. Remove
    # only this request's event if the account disappeared or cleanup started.
    if not updated or updated.get("account_deletion_pending"):
        await db.game_events.delete_one({"id": event_id, "user_id": user["id"]})
        raise HTTPException(status_code=401, detail="Account is being deleted")

    # Achievements are permanent. Atomically union them with the latest badge
    # list so a delayed score cannot erase another round's unlocks. The prior
    # image identifies which unlocks this write actually added.
    earned = set(compute_earned_badges(updated))
    newly_unlocked = []
    if earned:
        active_account = {"id": user["id"], "account_deletion_pending": {"$ne": True}}
        # Preserve support for legacy null badge lists; the conditional write
        # cannot replace an array that a concurrent score has already created.
        if "badges" in updated and updated["badges"] is None:
            await db.users.update_one(
                {**active_account, "badges": None}, {"$set": {"badges": []}},
            )
        before = await db.users.find_one_and_update(
            active_account, {"$addToSet": {"badges": {"$each": sorted(earned)}}},
        )
        if before:
            newly_unlocked = sorted(earned - set(before.get("badges") or []))

    # The badge write is another await during which deletion may begin or
    # finish. Never return a stale profile or leave this request's event behind.
    updated = await db.users.find_one({"id": user["id"]}, {"_id": 0})
    if not updated or updated.get("account_deletion_pending"):
        await db.game_events.delete_one({"id": event_id, "user_id": user["id"]})
        raise HTTPException(status_code=401, detail="Account is being deleted")

    return {
        "user": public_user(updated),
        "xp_gained": xp_gain,
        "challenge_completed": challenge_completed,
        "freeze_used": freeze_used,
        "newly_unlocked_badges": [BADGE_BY_ID[b] for b in newly_unlocked if b in BADGE_BY_ID],
    }


@api.get("/challenge/today")
async def challenge_today(user: dict = Depends(get_current_user)):
    ch = get_todays_challenge()
    today = today_str()
    daily = user.get("daily") or {}
    if daily.get("date") != today:
        daily = {"date": today, "progress": 0, "claimed": False}
    streak = int(user.get("streak", 0))
    mult = streak_multiplier(streak)
    return {
        "challenge": ch,
        "progress": int(daily.get("progress", 0)),
        "claimed": bool(daily.get("claimed", False)),
        "xp_reward": int(XP_DAILY_BONUS * mult),
        "streak": streak,
        "multiplier": mult,
    }


@api.get("/games/leaderboard")
async def overall_leaderboard(
    limit: int = Query(default=20, ge=1, le=1000),
    user: Optional[dict] = Depends(get_optional_current_user),
):
    query = {}
    if user:
        query = {
            "id": {"$nin": list(set(user.get("blocked_user_ids") or []))},
            "blocked_user_ids": {"$ne": user["id"]},
        }
    query["account_deletion_pending"] = {"$ne": True}
    cursor = db.users.find(query, {"_id": 0, "id": 1, "name": 1, "avatar": 1,
                                "total_wins": 1, "total_plays": 1}).sort("total_wins", -1).limit(limit)
    rows = await cursor.to_list(limit)
    return {"rows": [{**row, "name": _public_player_name(row)} for row in rows]}


@api.get("/games/leaderboard/{game_id}")
async def game_leaderboard(
    game_id: str,
    limit: int = Query(default=20, ge=1, le=1000),
    user: Optional[dict] = Depends(get_optional_current_user),
):
    if game_id not in GAME_IDS:
        raise HTTPException(status_code=400, detail="Unknown game_id")
    direction = GAME_META[game_id]["score_dir"]
    # Sort by wins desc, then by best_score in appropriate direction
    query = {f"stats.{game_id}.plays": {"$gt": 0}}
    if user:
        query.update({
            "id": {"$nin": list(set(user.get("blocked_user_ids") or []))},
            "blocked_user_ids": {"$ne": user["id"]},
        })
    query["account_deletion_pending"] = {"$ne": True}
    users = await db.users.find(
        query,
        {"_id": 0, "id": 1, "name": 1, "avatar": 1, f"stats.{game_id}": 1},
    ).to_list(1000)
    rows = []
    for u in users:
        s = (u.get("stats") or {}).get(game_id) or {}
        if not s.get("plays"):
            continue
        rows.append({
            "user_id": u["id"],
            "name": _public_player_name(u),
            "avatar": u.get("avatar"),
            "plays": int(s.get("plays", 0)),
            "wins": int(s.get("wins", 0)),
            "best_score": s.get("best_score"),
        })

    def sort_key(r):
        # Primary: wins desc → use -wins so ascending sort gives desc
        wins = -r["wins"]
        bs = r["best_score"]
        if bs is None:
            # Missing scores sort last after either numeric direction is normalized.
            secondary = float("inf")
        else:
            secondary = bs if direction == "asc" else -bs
        return (wins, secondary)

    rows.sort(key=sort_key)
    return {"game_id": game_id, "rows": rows[:limit]}


@api.get("/games/meta")
async def games_meta():
    return {"games": GAME_META}


@api.get("/badges")
async def list_badges():
    return {"badges": BADGES}


# ---------- Friend Battles (Connect Four PvP) ----------
# In-memory battle rooms. Keep it simple; polling API + WebSocket push.
BATTLE_ROWS = 6
BATTLE_COLS = 7
_battle_rooms: Dict[str, Dict[str, Any]] = {}
_battle_connections: Dict[str, set] = {}  # room_id -> set of WebSocket
_battle_tokens: Dict[WebSocket, str] = {}


async def battle_socket_user(websocket: WebSocket, token: str):
    """Use the HTTP account/session policy before any battle data or action."""
    try:
        user = await get_current_user(
            websocket, HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)
        )
        # Recovery login remains available for password-confirmed deletion retry,
        # but must not authorize new sockets, moves or further room broadcasts.
        if user.get("account_deletion_pending"):
            raise HTTPException(status_code=401, detail="Account is being deleted")
        return user
    except HTTPException as exc:
        await websocket.close(code=4403 if exc.status_code == 403 else 4401)
    except KeyError:
        await websocket.close(code=4401)
    except Exception:
        # Fail closed on unavailable account state; never log query-string tokens.
        await websocket.close(code=1011)
    return None


async def broadcast_battle_state(room_id: str):
    conns = _battle_connections.get(room_id, set())
    if not conns:
        return
    room = _battle_rooms.get(room_id)
    if not room:
        return
    payload = {"type": "state", "room": _public_room(room)}
    dead = []
    for ws in list(conns):
        try:
            token = _battle_tokens.get(ws)
            if not token or not await battle_socket_user(ws, token):
                dead.append(ws)
                continue
            # Account lookup can yield while blocking/deletion removes the room.
            # Reusing the ID must not deliver the previous room's state.
            if _battle_rooms.get(room_id) is not room:
                dead.append(ws)
                await ws.close(code=4404)
                continue
            await ws.send_json(payload)
        except Exception:
            dead.append(ws)
    for ws in dead:
        conns.discard(ws)
        _battle_tokens.pop(ws, None)


def _empty_board():
    return [[0 for _ in range(BATTLE_COLS)] for _ in range(BATTLE_ROWS)]


def _c4_drop(board, col, player):
    for r in range(BATTLE_ROWS - 1, -1, -1):
        if board[r][col] == 0:
            board[r][col] = player
            return r
    return None


def _c4_win(board, player):
    dirs = [(0, 1), (1, 0), (1, 1), (1, -1)]
    for r in range(BATTLE_ROWS):
        for c in range(BATTLE_COLS):
            if board[r][c] != player:
                continue
            for dr, dc in dirs:
                cells = []
                ok = True
                for k in range(4):
                    nr, nc = r + dr * k, c + dc * k
                    if not (0 <= nr < BATTLE_ROWS and 0 <= nc < BATTLE_COLS) or board[nr][nc] != player:
                        ok = False
                        break
                    cells.append([nr, nc])
                if ok:
                    return cells
    return None


def _c4_full(board):
    return all(board[0][c] != 0 for c in range(BATTLE_COLS))


def _public_room(room: dict) -> dict:
    return {
        "id": room["id"],
        "host_id": room["host_id"],
        "host_name": room["host_name"],
        "guest_id": room.get("guest_id"),
        "guest_name": room.get("guest_name"),
        "board": room["board"],
        "turn": room["turn"],
        "winner": room["winner"],
        "win_cells": room.get("win_cells"),
        "moves": room["moves"],
        "status": room["status"],
        "created_at": room["created_at"],
        "last_move_at": room.get("last_move_at"),
        "rematch_id": room.get("rematch_id"),
    }

class MoveIn(BaseModel):
    # Match WebSocket input: JSON integers only, without coercion.
    col: StrictInt
    # Omission supports existing native clients during synchronized rollout.
    # Explicit values must be integers; null must not bypass the guard.
    expected_revision: StrictInt = Field(default=None, ge=0, le=41)


def _new_battle_identity():
    # Allocation and insertion must remain on this process's event loop with
    # no intervening await. The public invite code is not a completion identity.
    for _ in range(8):
        identity = uuid.uuid4()
        rid = identity.hex[:6].upper()
        if rid not in _battle_rooms:
            return rid, str(identity)
    raise HTTPException(status_code=503, detail="Unable to allocate battle; try again")


@api.post("/battle/create")
async def create_battle(user: dict = Depends(get_active_user)):
    rid, completion_id = _new_battle_identity()
    room = {
        "id": rid,
        "completion_id": completion_id,
        "host_id": user["id"],
        "host_name": _public_player_name(user, "Host"),
        "guest_id": None,
        "guest_name": None,
        "board": _empty_board(),
        "turn": "host",
        "winner": None,
        "win_cells": None,
        "moves": 0,
        "status": "waiting",  # waiting -> playing -> ended
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    _battle_rooms[rid] = room
    return _public_room(room)


@api.post("/battle/{room_id}/join")
async def join_battle(room_id: str, user: dict = Depends(get_active_user)):
    room = _battle_rooms.get(room_id.upper())
    if not room:
        raise HTTPException(status_code=404, detail="Battle not found")
    if room["host_id"] == user["id"]:
        return _public_room(room)
    if room.get("guest_id") and room["guest_id"] != user["id"]:
        raise HTTPException(status_code=400, detail="Battle already full")
    host = await db.users.find_one(
        {"id": room["host_id"]},
        {"_id": 0, "id": 1, "blocked_user_ids": 1},
    )
    if (
        not host
        or room["host_id"] in set(user.get("blocked_user_ids") or [])
        or user["id"] in set(host.get("blocked_user_ids") or [])
    ):
        raise HTTPException(status_code=403, detail="Battle is not available")
    # Authentication and the host lookup can precede a concurrent deletion.
    # Read both participants again before claiming a slot, then do not yield
    # between validating the accounts/room and updating the in-memory room.
    participants = await db.users.find(
        {"id": {"$in": [room["host_id"], user["id"]]}},
        {"_id": 0, "id": 1, "account_deletion_pending": 1, "blocked_user_ids": 1},
    ).to_list(2)
    current = {participant["id"]: participant for participant in participants}
    guest_now, host_now = current.get(user["id"]), current.get(room["host_id"])
    if not guest_now or guest_now.get("account_deletion_pending"):
        raise HTTPException(status_code=401, detail="Account is being deleted")
    if (not host_now or host_now.get("account_deletion_pending")
            or user["id"] in set(host_now.get("blocked_user_ids") or [])
            or room["host_id"] in set(guest_now.get("blocked_user_ids") or [])):
        raise HTTPException(status_code=403, detail="Battle is not available")
    # The database reads yield: another join or room removal may have completed.
    # Revalidate and claim the slot without another await between these steps.
    if _battle_rooms.get(room["id"]) is not room:
        raise HTTPException(status_code=404, detail="Battle not found")
    if room.get("guest_id"):
        if room["guest_id"] != user["id"]:
            raise HTTPException(status_code=400, detail="Battle already full")
        return _public_room(room)
    if room["status"] != "waiting":
        raise HTTPException(status_code=400, detail="Battle is not available")
    room["guest_id"] = user["id"]
    room["guest_name"] = _public_player_name(user, "Guest")
    room["status"] = "playing"
    await broadcast_battle_state(room["id"])
    return _public_room(room)


@api.get("/battle/{room_id}")
async def get_battle(room_id: str, user: dict = Depends(get_active_user)):
    room = _battle_rooms.get(room_id.upper())
    if not room:
        raise HTTPException(status_code=404, detail="Battle not found")
    if user["id"] not in (room["host_id"], room.get("guest_id")):
        raise HTTPException(status_code=403, detail="Not a player in this battle")
    return _public_room(room)


@api.post("/battle/{room_id}/move")
async def battle_move(room_id: str, body: MoveIn, user: dict = Depends(get_active_user)):
    room = _battle_rooms.get(room_id.upper())
    if not room:
        raise HTTPException(status_code=404, detail="Battle not found")
    if room["status"] != "playing":
        raise HTTPException(status_code=400, detail="Battle not active")
    is_host = user["id"] == room["host_id"]
    is_guest = user["id"] == room.get("guest_id")
    if not (is_host or is_guest):
        raise HTTPException(status_code=403, detail="Not a player in this battle")
    if body.expected_revision is not None and body.expected_revision != room["moves"]:
        raise HTTPException(status_code=409, detail="Battle changed; refresh before moving")
    my_turn = (is_host and room["turn"] == "host") or (is_guest and room["turn"] == "guest")
    if not my_turn:
        raise HTTPException(status_code=400, detail="Not your turn")
    col = int(body.col)
    if col < 0 or col >= BATTLE_COLS:
        raise HTTPException(status_code=400, detail="Invalid column")
    player_marker = 1 if is_host else 2
    dropped = _c4_drop(room["board"], col, player_marker)
    if dropped is None:
        raise HTTPException(status_code=400, detail="Column full")
    room["moves"] += 1
    room["last_move_at"] = datetime.now(timezone.utc).isoformat()
    win = _c4_win(room["board"], player_marker)
    if win:
        room["winner"] = "host" if is_host else "guest"
        room["win_cells"] = win
        room["status"] = "ended"
    elif _c4_full(room["board"]):
        room["winner"] = "draw"
        room["status"] = "ended"
    else:
        room["turn"] = "guest" if room["turn"] == "host" else "host"
    # Award XP/stats on win (both players get plays; winner gets win)
    if room["status"] == "ended":
        await _award_battle_result(room)
    await broadcast_battle_state(room_id.upper())
    return _public_room(room)


def calculate_battle_reward(u: dict, won: bool) -> dict:
    """Calculate replacement fields without I/O or changing the input snapshot.

    This is not a persistence operation or replay protection. Callers must guard
    the snapshot and couple any completion receipt with the eventual write.
    """
    stats = deepcopy(u.get("stats") or empty_stats())
    gstat = stats.get("connect4") or {"plays": 0, "wins": 0, "best_score": None}
    gstat["plays"] += 1
    if won:
        gstat["wins"] += 1
    stats["connect4"] = gstat
    total_wins = sum(int(s.get("wins", 0)) for s in stats.values())
    total_plays = sum(int(s.get("plays", 0)) for s in stats.values())
    streak = int(u.get("streak", 0))
    mult = streak_multiplier(streak)
    base = XP_PLAY + (XP_WIN if won else 0)
    new_xp = int(u.get("xp", 0)) + int(base * mult)
    # Compute badges for this user
    interim = {**u, "stats": stats, "total_wins": total_wins, "total_plays": total_plays}
    earned = set(compute_earned_badges(interim, {"battle_win": won}))
    merged = list(set(u.get("badges") or []) | earned)
    return {
        "stats": stats,
        "total_wins": total_wins,
        "total_plays": total_plays,
        "xp": new_xp,
        "badges": merged,
    }


async def _award_battle_result(room: dict):
    winner = room.get("winner")
    for uid, is_h in [(room["host_id"], True), (room.get("guest_id"), False)]:
        if not uid:
            continue
        # Recompute only after a confirmed snapshot conflict. Unknown write
        # acknowledgments propagate; repeating this helper is NOT replay-safe.
        for _ in range(3):
            u = await db.users.find_one({"id": uid}, {"_id": 0})
            if not u or u.get("account_deletion_pending"):
                break
            won = (winner == "host" and is_h) or (winner == "guest" and not is_h)
            fields = calculate_battle_reward(u, won)
            query = {"id": uid, "account_deletion_pending": {"$ne": True}}
            for key in (*fields, "streak"):
                query[key] = ({"$eq": u[key], "$exists": True}
                              if key in u else {"$exists": False})
            result = await db.users.update_one(query, {"$set": fields}, upsert=False)
            if result.matched_count == 1:
                break
        else:
            raise HTTPException(status_code=503, detail="Battle reward could not be saved")

@app.websocket("/api/ws/battle/{room_id}")
async def ws_battle(websocket: WebSocket, room_id: str, token: str = Query(None)):
    # Accept first so we can send custom close codes to the client
    await websocket.accept()
    # Authenticate via token query param
    if not token:
        await websocket.close(code=4401)
        return
    user = await battle_socket_user(websocket, token)
    if not user:
        return
    user_id = user["id"]
    rid = room_id.upper()
    room = _battle_rooms.get(rid)
    if not room:
        await websocket.close(code=4404)
        return
    # user must be host or (allowed) guest slot
    if user_id != room["host_id"] and user_id != room.get("guest_id"):
        await websocket.close(code=4403)
        return
    conns = _battle_connections.setdefault(rid, set())
    conns.add(websocket)
    _battle_tokens[websocket] = token
    try:
        # send initial state
        await websocket.send_json({"type": "state", "room": _public_room(room)})
        while True:
            try:
                data = await websocket.receive_json()
            except ValueError:
                if not await battle_socket_user(websocket, token):
                    break
                if _battle_rooms.get(rid) is not room:
                    await websocket.close(code=4404)
                    break
                await websocket.send_json({"type": "error", "detail": "Invalid message"})
                continue
            if not await battle_socket_user(websocket, token):
                break
            # Blocking/deletion may remove this room during the awaited account
            # check. A reused ID must not authorize the stale room object either.
            if _battle_rooms.get(rid) is not room:
                await websocket.close(code=4404)
                break
            if not isinstance(data, dict):
                await websocket.send_json({"type": "error", "detail": "Invalid message"})
                continue
            if data.get("type") == "move":
                if "expected_revision" in data:
                    revision = data["expected_revision"]
                    if type(revision) is not int or revision < 0 or revision > 41:
                        await websocket.send_json({"type": "error", "detail": "Invalid move revision"})
                        continue
                    if revision != room["moves"]:
                        await websocket.send_json({"type": "error", "detail": "Battle changed; refresh before moving"})
                        continue
                col = data.get("col")
                # JSON integer columns only: bool is an int subclass, and int()
                # silently truncates floats or throws on malformed client input.
                if type(col) is not int or col < 0 or col >= BATTLE_COLS:
                    await websocket.send_json({"type": "error", "detail": "Invalid column"})
                    continue
                if room["status"] != "playing":
                    await websocket.send_json({"type": "error", "detail": "Battle not active"})
                    continue
                is_host = user_id == room["host_id"]
                is_guest = user_id == room.get("guest_id")
                my_turn = (is_host and room["turn"] == "host") or (is_guest and room["turn"] == "guest")
                if not my_turn:
                    await websocket.send_json({"type": "error", "detail": "Not your turn"})
                    continue
                marker = 1 if is_host else 2
                dropped = _c4_drop(room["board"], col, marker)
                if dropped is None:
                    await websocket.send_json({"type": "error", "detail": "Column full"})
                    continue
                room["moves"] += 1
                room["last_move_at"] = datetime.now(timezone.utc).isoformat()
                win = _c4_win(room["board"], marker)
                if win:
                    room["winner"] = "host" if is_host else "guest"
                    room["win_cells"] = win
                    room["status"] = "ended"
                elif _c4_full(room["board"]):
                    room["winner"] = "draw"
                    room["status"] = "ended"
                else:
                    room["turn"] = "guest" if room["turn"] == "host" else "host"
                if room["status"] == "ended":
                    await _award_battle_result(room)
                await broadcast_battle_state(rid)
            elif data.get("type") == "ping":
                await websocket.send_json({"type": "pong"})
    except WebSocketDisconnect:
        pass
    except Exception as e:
        logger.warning("WS battle error: %s", e)
    finally:
        conns.discard(websocket)
        _battle_tokens.pop(websocket, None)


@api.post("/battle/{room_id}/rematch")
async def rematch_battle(room_id: str, user: dict = Depends(get_active_user)):
    old = _battle_rooms.get(room_id.upper())
    if not old:
        raise HTTPException(status_code=404, detail="Battle not found")
    if old["status"] != "ended":
        raise HTTPException(status_code=400, detail="Battle not finished yet")
    if user["id"] != old["host_id"] and user["id"] != old.get("guest_id"):
        raise HTTPException(status_code=403, detail="Not a player in this battle")
    if old.get("rematch_id"):
        rematch = _battle_rooms.get(old["rematch_id"])
        if rematch is None:
            raise HTTPException(status_code=410, detail="Rematch is no longer available; create a new battle")
        return _public_room(rematch)
    # Preserve prior host role for the person who won (or original host if draw)
    new_host_id = old["host_id"]
    new_host_name = old["host_name"]
    new_guest_id = old.get("guest_id")
    new_guest_name = old.get("guest_name")
    if old.get("winner") == "guest":
        new_host_id, new_guest_id = new_guest_id, new_host_id
        new_host_name, new_guest_name = new_guest_name, new_host_name
    rid, completion_id = _new_battle_identity()
    new_room = {
        "id": rid,
        "completion_id": completion_id,
        "host_id": new_host_id,
        "host_name": new_host_name,
        "guest_id": new_guest_id,
        "guest_name": new_guest_name,
        "board": _empty_board(),
        "turn": "host",
        "winner": None,
        "win_cells": None,
        "moves": 0,
        "status": "playing" if new_guest_id else "waiting",
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    _battle_rooms[rid] = new_room
    old["rematch_id"] = rid
    await broadcast_battle_state(old["id"])  # notify old room subscribers
    return _public_room(new_room)


# ---------- Weekly leaderboard (from game_events) ----------
def _week_start_utc(now: Optional[datetime] = None) -> datetime:
    if now is None:
        now = datetime.now(timezone.utc)
    # Monday as start of week
    d = now - timedelta(days=now.weekday())
    return datetime(d.year, d.month, d.day, tzinfo=timezone.utc)


@api.get("/games/leaderboard-week")
async def weekly_leaderboard(
    game_id: Optional[str] = None,
    limit: int = Query(default=20, ge=1, le=1000),
    user: Optional[dict] = Depends(get_optional_current_user),
):
    now = datetime.now(timezone.utc)
    start = _week_start_utc(now).isoformat()
    # Bound both ends using one instant, including across Monday rollover.
    q = {"created_at": {"$gte": start, "$lte": now.isoformat()}}
    if game_id:
        if game_id not in GAME_IDS:
            raise HTTPException(status_code=400, detail="Unknown game_id")
        q["game_id"] = game_id
    events = await db.game_events.find(q, {"_id": 0}).to_list(20000)
    tally = {}
    for e in events:
        uid = e["user_id"]
        t = tally.setdefault(uid, {"plays": 0, "wins": 0})
        t["plays"] += 1
        if e.get("won"):
            t["wins"] += 1
    if not tally:
        return {"window": "week", "since": start, "rows": []}
    visible_ids = list(tally.keys())
    user_query = {"id": {"$in": visible_ids}}
    if user:
        blocked_ids = set(user.get("blocked_user_ids") or [])
        visible_ids = [uid for uid in visible_ids if uid not in blocked_ids]
        user_query = {
            "id": {"$in": visible_ids},
            "blocked_user_ids": {"$ne": user["id"]},
        }
    user_query["account_deletion_pending"] = {"$ne": True}
    users = await db.users.find(user_query, {"_id": 0, "id": 1, "name": 1, "avatar": 1}).to_list(1000)
    name_map = {u["id"]: u for u in users}
    rows = []
    for uid, t in tally.items():
        u = name_map.get(uid)
        if not u:
            continue
        rows.append({
            "user_id": uid,
            "name": _public_player_name(u),
            "avatar": u.get("avatar"),
            "plays": t["plays"],
            "wins": t["wins"],
        })
    rows.sort(key=lambda r: (-r["wins"], -r["plays"]))
    return {"window": "week", "since": start, "rows": rows[:limit]}


# ---------- Friends ----------
class FriendAddIn(BaseModel):
    email: EmailStr


@api.post("/friends/add")
async def add_friend(body: FriendAddIn, user: dict = Depends(get_current_user)):
    if user.get("account_deletion_pending"):
        raise HTTPException(status_code=401, detail="Account is being deleted")
    email = body.email.lower().strip()
    if email == user["email"]:
        raise HTTPException(status_code=400, detail="Cannot add yourself")
    friend = await db.users.find_one({"email": email}, {"_id": 0})
    if not friend or friend.get("account_deletion_pending"):
        raise HTTPException(status_code=404, detail="No player with that email")
    actor = await db.users.find_one({"id": user["id"]},
        {"account_deletion_pending": 1, "blocked_user_ids": 1})
    if not actor or actor.get("account_deletion_pending"):
        raise HTTPException(status_code=401, detail="Account is being deleted")
    if (friend["id"] in (actor.get("blocked_user_ids") or [])
            or user["id"] in (friend.get("blocked_user_ids") or [])):
        raise HTTPException(status_code=404, detail="No player with that email")
    # Targeted updates cannot restore stale copies of unrelated deleted IDs.
    await db.users.update_one(
        {"id": user["id"], "account_deletion_pending": {"$ne": True},
         "blocked_user_ids": {"$ne": friend["id"]}},
        {"$addToSet": {"friend_ids": friend["id"]}},
    )
    await db.users.update_one(
        {"id": friend["id"], "account_deletion_pending": {"$ne": True},
         "blocked_user_ids": {"$ne": user["id"]}},
        {"$addToSet": {"friend_ids": user["id"]}},
    )
    actor_now = await db.users.find_one({"id": user["id"]}, {"account_deletion_pending": 1, "blocked_user_ids": 1})
    friend_now = await db.users.find_one({"id": friend["id"]}, {"account_deletion_pending": 1, "blocked_user_ids": 1})
    actor_gone = not actor_now or actor_now.get("account_deletion_pending")
    friend_gone = not friend_now or friend_now.get("account_deletion_pending")
    blocked = (friend["id"] in ((actor_now or {}).get("blocked_user_ids") or [])
               or user["id"] in ((friend_now or {}).get("blocked_user_ids") or []))
    if actor_gone or friend_gone or blocked:
        # A deletion or block may have cleaned references before a delayed write.
        await db.users.update_one({"id": user["id"]}, {"$pull": {"friend_ids": friend["id"]}})
        await db.users.update_one({"id": friend["id"]}, {"$pull": {"friend_ids": user["id"]}})
        if blocked and not actor_gone and not friend_gone:
            raise HTTPException(status_code=404, detail="No player with that email")
        raise HTTPException(status_code=401 if actor_gone else 404, detail="Player is no longer available")
    return {"ok": True, "friend": {"id": friend["id"], "name": _public_player_name(friend)}}


@api.get("/friends")
async def list_friends(user: dict = Depends(get_current_user)):
    blocked_ids = set(user.get("blocked_user_ids") or [])
    ids = [fid for fid in (user.get("friend_ids") or []) if fid not in blocked_ids]
    if not ids:
        return {"friends": []}
    # Relationship cleanup can lag a block or permanent-deletion fence.
    friends = await db.users.find(
        {"id": {"$in": ids}, "account_deletion_pending": {"$ne": True},
         "blocked_user_ids": {"$ne": user["id"]}},
        {"_id": 0, "id": 1, "name": 1, "avatar": 1, "last_seen": 1,
         "total_wins": 1, "xp": 1},
    ).to_list(1000)
    now = datetime.now(timezone.utc)
    out = []
    for f in friends:
        online = False
        try:
            if f.get("last_seen"):
                ls = datetime.fromisoformat(f["last_seen"])
                online = 0 <= (now - ls).total_seconds() < 90
        except Exception:
            online = False
        out.append({
            "id": f["id"],
            "name": _public_player_name(f),
            "avatar": f.get("avatar"),
            "total_wins": f.get("total_wins", 0),
            "xp": f.get("xp", 0),
            "online": online,
        })
    out.sort(key=lambda r: (0 if r["online"] else 1, -r["total_wins"]))
    return {"friends": out}


@api.delete("/friends/{friend_id}")
async def remove_friend(friend_id: str, user: dict = Depends(get_current_user)):
    await db.users.update_one({"id": user["id"]}, {"$pull": {"friend_ids": friend_id}})
    await db.users.update_one({"id": friend_id}, {"$pull": {"friend_ids": user["id"]}})
    return {"ok": True}


# ---------- User Safety / UGC Moderation ----------
class SafetyReportIn(BaseModel):
    reported_user_id: str
    reason: str = Field(min_length=1, max_length=1000)
    context: str = Field(default="app", max_length=100)


class SafetyReportResolutionIn(BaseModel):
    status: str = Field(min_length=1, max_length=20)
    note: str = Field(default="", max_length=500)


_SAFETY_REPORT_CONTEXTS = {"app", "friends", "profile", "battle", "leaderboard", "block"}


def _normalized_report_reason(value: str) -> str:
    reason = " ".join((value or "").split())
    if len(reason) < 3:
        raise HTTPException(status_code=400, detail="Please provide a report reason")
    return reason


def _normalized_report_context(value: str) -> str:
    context = (value or "app").strip().lower()
    if context not in _SAFETY_REPORT_CONTEXTS:
        raise HTTPException(status_code=400, detail="Invalid report context")
    return context



async def _retain_safety_report(report: dict):
    """Retain moderation evidence without reintroducing deleted account IDs."""
    await db.safety_reports.insert_one(report)
    # Deletion may have completed its audit sweep while this insert was pending.
    # If deletion starts after these reads, its sweep sees the persisted report.
    for field, flag in (
        ("reporter_user_id", "reporter_user_deleted"),
        ("reported_user_id", "reported_user_deleted"),
    ):
        uid = report[field]
        current = await db.users.find_one({"id": uid}, {"account_deletion_pending": 1})
        if not current or current.get("account_deletion_pending"):
            await db.safety_reports.update_one(
                {"id": report["id"], field: uid},
                {"$set": {field: _deleted_account_ref(uid), flag: True}},
            )

@api.post("/safety/report")
async def report_user(body: SafetyReportIn, user: dict = Depends(get_current_user)):
    if body.reported_user_id == user["id"]:
        raise HTTPException(status_code=400, detail="You cannot report yourself")
    target = await db.users.find_one({"id": body.reported_user_id}, {"_id": 0, "id": 1})
    if not target:
        raise HTTPException(status_code=404, detail="User not found")
    reason = _normalized_report_reason(body.reason)
    context = _normalized_report_context(body.context)
    now = datetime.now(timezone.utc)
    recent_cutoff = (now - timedelta(hours=1)).isoformat()
    recent_count = await db.safety_reports.count_documents({
        "reporter_user_id": user["id"],
        "created_at": {"$gte": recent_cutoff},
        "context": {"$ne": "block"},
    })
    if recent_count >= 5:
        raise HTTPException(status_code=429, detail="Too many recent reports")

    duplicate = await db.safety_reports.find_one({
        "reporter_user_id": user["id"],
        "reported_user_id": body.reported_user_id,
        "reason": reason,
        "context": context,
        "status": "open",
        "created_at": {"$gte": (now - timedelta(minutes=15)).isoformat()},
    }, {"_id": 0, "id": 1})
    if duplicate:
        return {"ok": True, "report_id": duplicate["id"], "duplicate": True}

    report = {
        "id": str(uuid.uuid4()),
        "reporter_user_id": user["id"],
        "reported_user_id": body.reported_user_id,
        "reason": reason,
        "context": context,
        "status": "open",
        "created_at": now.isoformat(),
    }
    await _retain_safety_report(report)
    logger.warning("SAFETY REPORT %s queued for moderation", report["id"])
    return {"ok": True, "report_id": report["id"], "duplicate": False}


@api.get("/safety/moderation/reports")
async def list_safety_reports(
    status: str = "open",
    limit: int = Query(default=50, ge=1, le=100),
    operator: dict = Depends(get_moderation_operator),
):
    if status not in {"open", "resolved", "dismissed", "all"}:
        raise HTTPException(status_code=400, detail="Invalid report status")
    query = {} if status == "all" else {"status": status}
    reports = await (
        db.safety_reports.find(
            query,
            {
                "_id": 0,
                "id": 1,
                "reporter_user_id": 1,
                "reported_user_id": 1,
                "reason": 1,
                "context": 1,
                "status": 1,
                "created_at": 1,
                "resolved_at": 1,
                "resolution_note": 1,
                "resolved_by_user_id": 1,
            },
        )
        .sort("created_at", -1)
        .limit(limit)
        .to_list(length=limit)
    )
    return {"reports": reports, "status": status}


@api.patch("/safety/moderation/reports/{report_id}")
async def resolve_safety_report(
    report_id: str,
    body: SafetyReportResolutionIn,
    operator: dict = Depends(get_moderation_operator),
):
    status = body.status.strip().lower()
    if status not in {"resolved", "dismissed"}:
        raise HTTPException(status_code=400, detail="Invalid resolution status")
    note = " ".join(body.note.split())
    resolved_at = datetime.now(timezone.utc).isoformat()
    result = await db.safety_reports.update_one(
        {"id": report_id, "status": "open"},
        {"$set": {
            "status": status,
            "resolution_note": note,
            "resolved_at": resolved_at,
            "resolved_by_user_id": operator["id"],
        }},
    )
    if result.modified_count != 1:
        existing = await db.safety_reports.find_one({"id": report_id}, {"_id": 0, "status": 1})
        if not existing:
            raise HTTPException(status_code=404, detail="Report not found")
        raise HTTPException(status_code=409, detail="Report is already closed")
    # A resolution write may resume after the deletion audit sweep.
    # Preserve its decision while removing the deleted operator's direct ID.
    current = await db.users.find_one(
        {"id": operator["id"]}, {"account_deletion_pending": 1},
    )
    if not current or current.get("account_deletion_pending"):
        await db.safety_reports.update_one(
            {"id": report_id, "resolved_by_user_id": operator["id"]},
            {"$set": {
                "resolved_by_user_id": _deleted_account_ref(operator["id"]),
                "resolved_by_user_deleted": True,
            }},
        )
    logger.info("SAFETY REPORT %s closed as %s by operator", report_id, status)
    return {"ok": True, "report_id": report_id, "status": status, "resolved_at": resolved_at}


async def cancel_pair_battle_admissions(actor_id: str, target_id: str):
    if __package__:
        from .battle_outcome_decision import cancel_outcome
    else:
        from battle_outcome_decision import cancel_outcome
    # Close in-process interaction even if the durable cancellation later fails.
    for room_id, room in list(_battle_rooms.items()):
        participants = {room.get("host_id"), room.get("guest_id")}
        if actor_id in participants and target_id in participants:
            _battle_rooms.pop(room_id, None)
    # Retain identities and reserved reward slots as a permanent replay fence.
    # Bulk cancellation is idempotent, including after an unknown write ack.
    pair = {"version": {"$in": [1, 2]}, "status": {"$in": ["admitting", "admitted"]}, "$or": [
        {"host_id": actor_id, "guest_id": target_id},
        {"host_id": target_id, "guest_id": actor_id}]}
    # Finish all terminal inserts before bulk cancellation; an interrupted sweep
    # remains eligible on retry. Skip already-cancelled historical journals.
    # Each terminal insert competes with finalization on the SAME unique ID.
    async for admission in db.battle_admissions.find(pair):
        terminal = await cancel_outcome(db.battle_outcome_decisions, admission['_id'])
        if terminal['status'] not in ('cancelled', 'completed'):
            raise HTTPException(status_code=503, detail="Battle cancellation requires recovery")
    await db.battle_admissions.update_many(
        {"version": {"$in": [1, 2]}, "status": {"$in": ["admitting", "admitted"]}, "$or": [
            {"host_id": actor_id, "guest_id": target_id},
            {"host_id": target_id, "guest_id": actor_id},
        ]},
        {"$set": {"status": "cancelled"}},
    )


@api.post("/safety/block/{target_user_id}")
async def block_user(target_user_id: str, user: dict = Depends(get_current_user)):
    if user.get("account_deletion_pending"):
        raise HTTPException(status_code=401, detail="Account is being deleted")
    if target_user_id == user["id"]:
        raise HTTPException(status_code=400, detail="You cannot block yourself")
    target = await db.users.find_one({"id": target_user_id}, {"_id": 0, "id": 1, "account_deletion_pending": 1})
    if not target or target.get("account_deletion_pending"):
        raise HTTPException(status_code=404, detail="User not found")
    # Reserve a stable attempt identity before writing its audit. The reservation
    # contains no raw target ID and is never exposed by public_user(). A retry
    # reuses it; no block is applied until its moderation record is durable.
    target_ref = _deleted_account_ref(target_user_id)
    intent = {"id": str(uuid.uuid4()), "target_ref": target_ref,
              "created_at": datetime.now(timezone.utc).isoformat()}
    await db.users.update_one(
        {"id": user["id"], "account_deletion_pending": {"$ne": True},
         "blocked_user_ids": {"$ne": target_user_id},
         "block_audit_intents.target_ref": {"$ne": target_ref}},
        {"$push": {"block_audit_intents": intent}},
    )
    actor = await db.users.find_one({"id": user["id"]})
    if not actor or actor.get("account_deletion_pending"):
        raise HTTPException(status_code=401, detail="Account is being deleted")
    already_blocked = target_user_id in (actor.get("blocked_user_ids") or [])
    report = None
    if not already_blocked:
        intent = next((item for item in actor.get("block_audit_intents", [])
                       if item["target_ref"] == target_ref), None)
        if not intent:
            raise HTTPException(status_code=409, detail="Block request was cancelled; try again")
        report = {"id": intent["id"], "reporter_user_id": user["id"],
                  "reported_user_id": target_user_id,
                  "reason": "User requested a block from in-app safety controls",
                  "context": "block", "status": "open", "created_at": intent["created_at"]}
        await retain_block_audit_once(db, report, _deleted_account_ref)
        # Unblock cancels the reservation atomically. A delayed request cannot
        # reapply it, nor consume a newer unblock/re-block attempt's identity.
        await db.users.update_one(
            {"id": user["id"], "account_deletion_pending": {"$ne": True},
             "block_audit_intents": {"$elemMatch": {"id": intent["id"], "target_ref": target_ref}}},
            {"$addToSet": {"blocked_user_ids": target_user_id},
             # Same atomic write as the block; survives unblock and unknown ack.
             # Stable attempt identity prevents retries from advancing the fence.
             "$set": {"battle_safety_tokens." + safety_token_key(target_user_id): intent["id"]},
             "$pull": {"friend_ids": target_user_id, "block_audit_intents": {"id": intent["id"]}}},
        )
    # A delayed block write must not restore a reference after deletion's sweep.
    actor_now = await db.users.find_one({"id": user["id"]}, {"account_deletion_pending": 1, "blocked_user_ids": 1})
    target_now = await db.users.find_one({"id": target_user_id}, {"account_deletion_pending": 1})
    actor_gone = not actor_now or actor_now.get("account_deletion_pending")
    target_gone = not target_now or target_now.get("account_deletion_pending")
    if actor_gone or target_gone:
        await db.users.update_one({"id": user["id"]},
            {"$pull": {"blocked_user_ids": target_user_id,
                       "block_audit_intents": {"target_ref": target_ref}},
             "$unset": {"battle_safety_tokens." + safety_token_key(target_user_id): ""}})
        if report:
            await retain_block_audit_once(db, report, _deleted_account_ref)
        raise HTTPException(status_code=401 if actor_gone else 404,
            detail="Player is no longer available")
    if target_user_id not in (actor_now.get("blocked_user_ids") or []):
        raise HTTPException(status_code=409, detail="Block request was cancelled; try again")
    await db.users.update_one({"id": target_user_id}, {"$pull": {"friend_ids": user["id"]}})
    # Blocking ends any live direct interaction between the two accounts immediately.
    await cancel_pair_battle_admissions(user["id"], target_user_id)
    await db.game_tables.update_many(
        {"participant_ids": {"$all": [user["id"], target_user_id]}, "active": True},
        {"$set": {"active": False, "status": "cancelled"}, "$inc": {"version": 1}},
    )
    if already_blocked:
        return {"ok": True, "blocked_user_id": target_user_id, "already_blocked": True}
    logger.warning("SAFETY BLOCK %s queued for moderation", report["id"])
    return {"ok": True, "blocked_user_id": target_user_id, "report_id": report["id"]}


@api.delete("/safety/block/{target_user_id}")
async def unblock_user(target_user_id: str, user: dict = Depends(get_current_user)):
    # Do not remove the safety gate after an interrupted block until its existing
    # durable games are cancelled. A failed cleanup leaves the block retryable.
    if target_user_id in (user.get("blocked_user_ids") or []):
        await cancel_pair_battle_admissions(user["id"], target_user_id)
    await db.users.update_one({"id": user["id"]}, {"$pull": {
        "blocked_user_ids": target_user_id,
        "block_audit_intents": {"target_ref": _deleted_account_ref(target_user_id)}}})
    return {"ok": True}


# ---------- Themes ----------
class ThemeSelectIn(BaseModel):
    theme_id: str


@api.get("/themes")
async def list_themes():
    return {"themes": THEMES}


@api.post("/themes/select")
async def select_theme(body: ThemeSelectIn, user: dict = Depends(get_current_user)):
    if body.theme_id not in THEME_BY_ID:
        raise HTTPException(status_code=400, detail="Unknown theme")
    xp = int(user.get("xp", 0))
    unlocked = unlocked_themes_for(xp)
    if body.theme_id not in unlocked:
        raise HTTPException(status_code=403, detail="Theme not unlocked yet")
    await db.users.update_one({"id": user["id"]}, {"$set": {"theme": body.theme_id}})
    updated = await db.users.find_one({"id": user["id"]}, {"_id": 0})
    return {"user": public_user(updated)}


@api.get("/")
async def root():
    return {"app": "RMC CLASSICS", "status": "ok"}


@api.get("/release")
async def release_identity():
    return {"app": "RMC CLASSICS", "backend_source_sha256": BACKEND_SOURCE_FINGERPRINT,
            "scope": "source-fingerprint-only"}


# ---------- In-App Purchases (RevenueCat) ----------
FREEZE_PACK_5_ID = "rmc.freeze.pack5"
FREEZE_PACK_5_QTY = 5
REVENUECAT_API_BASE = "https://api.revenuecat.com/v1"


async def _rc_get_subscriber(app_user_id: str) -> Optional[dict]:
    """Fetch bounded authoritative RevenueCat state, failing closed on provider errors."""
    secret = os.environ.get("REVENUECAT_SECRET_KEY", "").strip()
    if not secret:
        return None
    import httpx
    import json
    try:
        async with httpx.AsyncClient(timeout=10) as client_http:
            async with client_http.stream(
                "GET",
                f"{REVENUECAT_API_BASE}/subscribers/{quote(app_user_id, safe='')}",
                headers={"Authorization": f"Bearer {secret}"},
            ) as response:
                if response.status_code != 200:
                    logger.warning(
                        "RevenueCat subscriber lookup returned status %s",
                        response.status_code,
                    )
                    return None
                # Bound accumulated decoded bytes before buffering the whole
                # response. Context exit closes rejected or interrupted streams.
                content = bytearray()
                async for chunk in response.aiter_bytes():
                    if len(content) + len(chunk) > 2_000_000:
                        logger.warning("RevenueCat subscriber response was too large")
                        return None
                    content.extend(chunk)
    except httpx.HTTPError:
        logger.warning("RevenueCat subscriber lookup transport failed")
        return None
    try:
        payload = json.loads(content)
    except (TypeError, ValueError, RecursionError):
        logger.warning("RevenueCat subscriber response was not valid JSON")
        return None
    if not isinstance(payload, dict):
        logger.warning("RevenueCat subscriber response was not an object")
        return None
    subscriber = payload.get("subscriber")
    if subscriber is None:
        return None
    if not isinstance(subscriber, dict):
        logger.warning("RevenueCat subscriber payload was not an object")
        return None
    return subscriber


async def _credit_freeze_pack(user_id: str, transaction_ids: List[str]) -> int:
    """Atomically claim and credit each transaction once. Returns packs credited."""
    credited = 0
    for transaction_id in dict.fromkeys(tid for tid in transaction_ids if tid):
        # The transaction claim and balance increment happen in one document update.
        # Concurrent sync/webhook requests therefore cannot credit the same purchase twice.
        result = await db.users.update_one(
            {"id": user_id, "processed_iap": {"$ne": transaction_id},
             "account_deletion_pending": {"$ne": True}},
            {
                "$inc": {"freezes_available": FREEZE_PACK_5_QTY},
                "$addToSet": {"processed_iap": transaction_id},
            },
        )
        credited += int(result.modified_count)
    if credited:
        logger.info(
            "IAP: credited %d freezes across %d transaction(s)",
            credited * FREEZE_PACK_5_QTY,
            credited,
        )
    return credited


async def _verified_freeze_transaction_ids(user_id: str) -> List[str]:
    """Use RevenueCat purchase IDs consistently across sync and webhooks."""
    subscriber = await _rc_get_subscriber(user_id)
    if subscriber is None:
        # A paid purchase must never be reported as fulfilled when server-side
        # verification is unavailable. The client treats 503 as sync-pending.
        raise HTTPException(status_code=503, detail="Purchase verification is temporarily unavailable")

    non_subscriptions = subscriber.get("non_subscriptions")
    if non_subscriptions is None:
        non_subscriptions = {}
    if not isinstance(non_subscriptions, dict):
        raise HTTPException(status_code=503, detail="Purchase verification is temporarily unavailable")
    non_subs = non_subscriptions.get(FREEZE_PACK_5_ID)
    if non_subs is None:
        non_subs = []
    if not isinstance(non_subs, list):
        raise HTTPException(status_code=503, detail="Purchase verification is temporarily unavailable")
    # Validate the complete consumed history before any transaction is claimed.
    # Malformed provider data is retryable verification failure, not fulfillment.
    # Keep IDs opaque; never coerce booleans, numbers or containers into IDs.
    transaction_ids = []
    for entry in non_subs:
        if not isinstance(entry, dict) or type(entry.get("id")) is not str or not entry["id"].strip():
            raise HTTPException(status_code=503, detail="Purchase verification is temporarily unavailable")
        transaction_ids.append(entry["id"])
    return transaction_ids


class IAPSyncIn(BaseModel):
    product_id: str


@api.post("/iap/sync")
async def iap_sync(body: IAPSyncIn, user: dict = Depends(get_active_user)):
    """Client calls this after a successful RevenueCat purchase.
    We fetch authoritative subscriber state from RevenueCat with our secret key
    and idempotently credit any un-processed freeze packs.
    """
    if body.product_id != FREEZE_PACK_5_ID:
        raise HTTPException(status_code=400, detail="Unknown product")

    transaction_ids = await _verified_freeze_transaction_ids(user["id"])
    credited = await _credit_freeze_pack(user["id"], transaction_ids)

    updated = await db.users.find_one({"id": user["id"]}, {"_id": 0})
    if not updated or updated.get("account_deletion_pending"):
        raise HTTPException(status_code=401, detail="Account is being deleted")
    return {
        "credited_packs": credited,
        "freezes_available": int((updated or {}).get("freezes_available", 0)),
        "credited": credited * FREEZE_PACK_5_QTY,
    }


@api.post("/iap/webhook")
async def iap_webhook(request: Request):
    """RevenueCat calls this on every purchase/renewal event.
    Auth: Bearer token matches REVENUECAT_WEBHOOK_TOKEN env var.
    """
    expected_token = os.environ.get("REVENUECAT_WEBHOOK_TOKEN", "").strip()
    if not expected_token:
        raise HTTPException(status_code=503, detail="Webhook not configured")
    auth = request.headers.get("authorization", "")
    if auth != f"Bearer {expected_token}":
        raise HTTPException(status_code=401, detail="Unauthorized")

    try:
        payload = await request.json()
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid webhook payload")
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Invalid webhook payload")
    event = payload.get("event")
    if event is None:
        event = {}
    if not isinstance(event, dict):
        raise HTTPException(status_code=400, detail="Invalid webhook payload")
    # Validate fields we consume without rejecting future provider fields/types.
    # Never coerce arrays, objects or booleans into transaction/account IDs.
    for field in ("id", "app_user_id", "product_id", "type", "transaction_id"):
        if event.get(field) is not None and not isinstance(event[field], str):
            raise HTTPException(status_code=400, detail="Invalid webhook payload")
    event_id = str(event.get("id") or "")
    app_user_id = str(event.get("app_user_id") or "")
    product_id = event.get("product_id")
    event_type = event.get("type")

    if not event_id or not app_user_id:
        return {"ok": True, "skipped": "no id"}

    # Credit first. The atomic transaction claim makes webhook retries safe and
    # prevents an event-log write from stranding a paid purchase after a failure.
    credited = 0
    if event_type in ("INITIAL_PURCHASE", "NON_RENEWING_PURCHASE") and product_id == FREEZE_PACK_5_ID:
        # Event delivery identity is not store purchase identity. Falling back
        # to event_id would let later authoritative sync credit the purchase again.
        transaction_id = event.get("transaction_id")
        if not isinstance(transaction_id, str) or not transaction_id.strip():
            raise HTTPException(status_code=400, detail="Purchase transaction identity is required")
        # Store transaction IDs and RevenueCat non-subscription IDs are distinct.
        # Reconcile the same authoritative history as client sync; never claim
        # the store ID in the shared processed_iap ledger.
        account = await db.users.find_one({"id": app_user_id}, {"account_deletion_pending": 1})
        if account and not account.get("account_deletion_pending"):
            transaction_ids = await _verified_freeze_transaction_ids(app_user_id)
            if not transaction_ids:
                raise HTTPException(status_code=503, detail="Purchase verification is temporarily unavailable")
            credited = await _credit_freeze_pack(app_user_id, transaction_ids)

    await db.iap_events.update_one(
        {"event_id": event_id},
        {
            "$setOnInsert": {
                "event_id": event_id,
                "app_user_id": app_user_id,
                "type": event_type,
                "product_id": product_id,
                "created_at": datetime.now(timezone.utc).isoformat(),
            }
        },
        upsert=True,
    )
    # The deletion sweep may finish while the event upsert is awaiting storage.
    # Recheck after persistence; a later deletion sweep will see this event.
    current = await db.users.find_one({"id": app_user_id}, {"account_deletion_pending": 1})
    if not current or current.get("account_deletion_pending"):
        await db.iap_events.update_one(
            {"event_id": event_id, "app_user_id": app_user_id},
            {"$set": {"app_user_id": _deleted_account_ref(app_user_id), "account_deleted": True}},
        )
    return {"ok": True, "credited": credited}


# ---------- Startup ----------
def validate_startup_configuration():
    # Reject unusable authentication before any startup database mutations.
    if not os.environ.get("JWT_SECRET", "").strip():
        raise RuntimeError("JWT_SECRET must be configured and nonblank")
    admin_email = os.environ.get("ADMIN_EMAIL", "").lower().strip()
    admin_password = os.environ.get("ADMIN_PASSWORD", "")
    if bool(admin_email) != bool(admin_password):
        raise RuntimeError("ADMIN_EMAIL and ADMIN_PASSWORD must be configured together")
    if admin_email and len(admin_password) < 12:
        raise RuntimeError("ADMIN_PASSWORD must be at least 12 characters")
    if admin_email and len(admin_password.encode("utf-8")) > 72:
        raise RuntimeError("ADMIN_PASSWORD must not exceed 72 UTF-8 bytes")


@app.on_event("startup")
async def startup():
    validate_startup_configuration()
    await table_service.indexes()
    await db.users.create_index("email", unique=True)
    await db.users.create_index("total_wins")
    await db.game_events.create_index("user_id")
    await db.iap_events.create_index("event_id", unique=True)
    await db.safety_reports.create_index("reported_user_id")
    await db.safety_reports.create_index("created_at")
    await db.safety_reports.create_index([("status", 1), ("created_at", -1)])

    # Operator provisioning is opt-in and must never fall back to public credentials.
    admin_email = os.environ.get("ADMIN_EMAIL", "").lower().strip()
    admin_password = os.environ.get("ADMIN_PASSWORD", "")

    if admin_email:
        existing = await db.users.find_one({"email": admin_email})
        operator_fields = {
            "name": "RMC Safety Operator",
            "password_hash": hash_password(admin_password),
            "role": "moderation_operator",
            "disabled": False,
        }
        # Revoke privileged sessions on credential changes, not ordinary restarts.
        if not existing or existing.get("disabled") or existing.get("role") != "moderation_operator" or not existing.get("operator_session_id") or not verify_password(
            admin_password, existing.get("password_hash", "")
        ):
            operator_fields["operator_session_id"] = str(uuid.uuid4())
        if not existing:
            await db.users.insert_one({
                "id": str(uuid.uuid4()),
                "email": admin_email,
                **operator_fields,
                "avatar": None,
                "stats": empty_stats(),
                "total_wins": 0,
                "total_plays": 0,
                "xp": 0,
                "daily": {"date": None, "progress": 0, "claimed": False},
                "provisioned_by_config": True,
                "created_at": datetime.now(timezone.utc).isoformat(),
            })
        else:
            await db.users.update_one({"email": admin_email}, {"$set": operator_fields})
        logger.info("Configured moderation operator account")
    else:
        # Disable the legacy seed if a previous release created it with public fallback credentials.
        await db.users.update_many(
            {"email": "admin@rmc.com", "terms_accepted_at": {"$exists": False}},
            {"$set": {"disabled": True}, "$unset": {"role": ""}},
        )


@app.on_event("shutdown")
async def shutdown():
    client.close()


table_service = mount_table_routes(api, db, get_current_user, _public_player_name)
app.include_router(api)
