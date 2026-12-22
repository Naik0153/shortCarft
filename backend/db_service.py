import base64
import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import httpx

from cache_service import cache_delete
from plans import PLANS, validate_non_disposable_email

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "cache" / "shortcraft.db"
DB_PATH.parent.mkdir(parents=True, exist_ok=True)
_SQLITE_LOCK = threading.Lock()


class AuthError(Exception):
    pass


class InsufficientCreditsError(Exception):
    def __init__(self, message: str, plan_id: str, balance: int):
        super().__init__(message)
        self.message = message
        self.plan_id = plan_id
        self.balance = balance


def _app_secret() -> bytes:
    return os.getenv("APP_SECRET", "shortcraft-dev-local-secret-change-in-prod").encode("utf-8")


def _supabase_cfg() -> Tuple[str, str, str]:
    return (
        os.getenv("SUPABASE_URL", "").strip().rstrip("/"),
        os.getenv("SUPABASE_ANON_KEY", "").strip(),
        os.getenv("SUPABASE_SERVICE_ROLE_KEY", "").strip(),
    )


def is_supabase_configured() -> bool:
    url, anon, svc = _supabase_cfg()
    return bool(url and anon and svc)


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _next_month_iso() -> str:
    now = _now_utc()
    if now.month == 12:
        nxt = now.replace(year=now.year + 1, month=1, day=1, hour=0, minute=0, second=0, microsecond=0)
    else:
        nxt = now.replace(month=now.month + 1, day=1, hour=0, minute=0, second=0, microsecond=0)
    return nxt.isoformat()


def _init_sqlite() -> None:
    with _SQLITE_LOCK:
        conn = sqlite3.connect(DB_PATH)
        try:
            conn.executescript(
                """
                create table if not exists users (
                    id text primary key,
                    email text not null unique,
                    password_hash text not null,
                    full_name text,
                    plan_id text not null default 'free',
                    credits_balance integer not null default 50,
                    credits_used_this_period integer not null default 0,
                    period_reset_at text not null,
                    stripe_customer_id text,
                    stripe_subscription_id text,
                    alert_80_sent integer not null default 0,
                    alert_100_sent integer not null default 0,
                    created_at text not null
                );
                create table if not exists credit_transactions (
                    id text primary key,
                    user_id text not null,
                    amount integer not null,
                    balance_after integer not null,
                    action text not null,
                    description text not null,
                    metadata text not null default '{}',
                    created_at text not null
                );
                create table if not exists videos (
                    id text primary key,
                    user_id text not null,
                    youtube_video_id text not null,
                    youtube_url text not null,
                    title text not null,
                    channel text,
                    duration real,
                    license text,
                    is_creative_commons integer not null default 0,
                    r2_original_key text,
                    r2_original_url text,
                    r2_thumbnail_key text,
                    r2_thumbnail_url text,
                    created_at text not null
                );
                create table if not exists generated_clips (
                    id text primary key,
                    user_id text not null,
                    video_id text,
                    youtube_video_id text not null,
                    title text not null,
                    start_sec real not null,
                    end_sec real not null,
                    duration_sec real not null,
                    virality_score integer,
                    resolution text not null default '4k',
                    caption_language text not null default 'en',
                    r2_clip_key text,
                    r2_clip_url text,
                    r2_thumbnail_key text,
                    r2_thumbnail_url text,
                    created_at text not null
                );
                """
            )
            conn.commit()
        finally:
            conn.close()


_init_sqlite()


def _hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 120_000)
    return f"{salt}${dk.hex()}"


def _verify_password(password: str, stored: str) -> bool:
    try:
        salt, expected_hex = stored.split("$", 1)
        dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 120_000)
        return hmac.compare_digest(dk.hex(), expected_hex)
    except Exception:
        return False


def _sign_local_token(user_id: str, email: str) -> str:
    payload = {
        "sub": user_id,
        "email": email,
        "exp": int((_now_utc() + timedelta(days=14)).timestamp()),
    }
    raw = base64.urlsafe_b64encode(json.dumps(payload).encode("utf-8")).decode("ascii")
    sig = hmac.new(_app_secret(), raw.encode("ascii"), hashlib.sha256).hexdigest()
    return f"sc1.{raw}.{sig}"


def _verify_local_token(token: str) -> Optional[Dict[str, Any]]:
    if not token or not token.startswith("sc1."):
        return None
    try:
        _, raw, sig = token.split(".", 2)
        expected = hmac.new(_app_secret(), raw.encode("ascii"), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, expected):
            return None
        payload = json.loads(base64.urlsafe_b64decode(raw.encode("ascii")).decode("utf-8"))
        if int(payload.get("exp", 0)) < int(_now_utc().timestamp()):
            return None
        return payload
    except Exception:
        return None


def _send_usage_alert_email(to_email: str, pct: int, plan_name: str, remaining: int) -> None:
    api_key = os.getenv("RESEND_API_KEY", "").strip()
    from_email = os.getenv("ALERT_FROM_EMAIL", "alerts@shortcraft.app").strip()
    if not api_key or not to_email:
        return
    subject = (
        f"ShortCraft: You've reached {pct}% of your {plan_name} credits"
        if pct < 100
        else f"ShortCraft: You've used 100% of your {plan_name} credits"
    )
    html_body = (
        f"<p>Hi there,</p>"
        f"<p>You have used <strong>{pct}%</strong> of your monthly credits on the <strong>{plan_name}</strong> plan. "
        f"Remaining balance: <strong>{remaining}</strong> credits.</p>"
        f"<p>Upgrade or grab a credit top-up inside ShortCraft to keep exporting 4K Shorts.</p>"
    )
    try:
        httpx.post(
            "https://api.resend.com/emails",
            headers={"Authorization": f"Bearer {api_key}"},
            json={"from": from_email, "to": [to_email], "subject": subject, "html": html_body},
            timeout=5.0,
        )
    except Exception:
        pass


def _enrich_profile(row: Dict[str, Any]) -> Dict[str, Any]:
    plan_id = row.get("plan_id", "free")
    plan = PLANS.get(plan_id, PLANS["free"])
    allowance = plan["monthly_credits"]
    used = int(row.get("credits_used_this_period") or 0)
    balance = int(row.get("credits_balance") or 0)
    denom = max(1, max(allowance, used + balance))
    pct = min(100, int(round((used / allowance) * 100))) if allowance > 0 else 100
    return {
        "id": row["id"],
        "email": row["email"],
        "full_name": row.get("full_name") or "",
        "plan_id": plan_id,
        "plan_name": plan["name"],
        "credits_balance": balance,
        "credits_used_this_period": used,
        "monthly_allowance": allowance,
        "usage_percent": pct,
        "period_reset_at": row.get("period_reset_at"),
        "stripe_customer_id": row.get("stripe_customer_id"),
        "stripe_subscription_id": row.get("stripe_subscription_id"),
        "alert_80_sent": bool(row.get("alert_80_sent")),
        "alert_100_sent": bool(row.get("alert_100_sent")),
        "hard_stop": plan["hard_stop"],
        "can_topup": plan["can_topup"],
    }


def _sb_headers(service: bool = True) -> Dict[str, str]:
    _, anon, svc = _supabase_cfg()
    key = svc if service else anon
    return {
        "apikey": key,
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
    }


async def signup_user(email: str, password: str, full_name: str = "") -> Dict[str, Any]:
    clean_email = validate_non_disposable_email(email)
    if len(password or "") < 6:
        raise ValueError("Password must be at least 6 characters.")

    if is_supabase_configured():
        sb_url, sb_anon, _ = _supabase_cfg()
        async with httpx.AsyncClient(timeout=15.0) as client:
            r = await client.post(
                f"{sb_url}/auth/v1/signup",
                headers={"apikey": sb_anon, "Content-Type": "application/json"},
                json={
                    "email": clean_email,
                    "password": password,
                    "data": {"full_name": full_name.strip()},
                },
            )
            data = r.json()
            if r.status_code >= 400:
                msg = data.get("msg") or data.get("error_description") or data.get("message") or "Signup failed."
                raise AuthError(msg)

            user_obj = data.get("user") or data
            user_id = user_obj.get("id")
            token = data.get("access_token")
            if not user_id:
                raise AuthError("Supabase signup succeeded but returned no user ID.")

            # Ensure profile & 50 welcome credits exist (in case SQL trigger was not yet run)
            prof_res = await client.get(
                f"{sb_url}/rest/v1/profiles",
                headers=_sb_headers(True),
                params={"id": f"eq.{user_id}", "select": "*"},
            )
            profiles = prof_res.json() if prof_res.status_code == 200 else []
            if not profiles:
                new_prof = {
                    "id": user_id,
                    "email": clean_email,
                    "full_name": full_name.strip(),
                    "plan_id": "free",
                    "credits_balance": 50,
                    "credits_used_this_period": 0,
                    "period_reset_at": _next_month_iso(),
                }
                await client.post(
                    f"{sb_url}/rest/v1/profiles",
                    headers={**_sb_headers(True), "Prefer": "resolution=merge-duplicates,return=representation"},
                    json=new_prof,
                )
                await client.post(
                    f"{sb_url}/rest/v1/credit_transactions",
                    headers=_sb_headers(True),
                    json={
                        "user_id": user_id,
                        "amount": 50,
                        "balance_after": 50,
                        "action": "signup_grant",
                        "description": "Welcome bonus: 50 Free credits",
                    },
                )
                profile = new_prof
            else:
                profile = profiles[0]

            if not token:
                return {
                    "requires_email_confirmation": True,
                    "access_token": None,
                    "user": _enrich_profile(profile),
                    "message": "Account created with 50 Free credits! Please verify your email to sign in.",
                }
            return {
                "requires_email_confirmation": False,
                "access_token": token,
                "user": _enrich_profile(profile),
                "message": "Welcome! 50 Free credits granted.",
            }

    # Local SQLite Auth fallback
    now_iso = _now_utc().isoformat()
    reset_iso = _next_month_iso()
    user_id = str(uuid.uuid4())
    tx_id = str(uuid.uuid4())
    pw_hash = _hash_password(password)

    with _SQLITE_LOCK:
        conn = sqlite3.connect(DB_PATH)
        conn.row_factory = sqlite3.Row
        try:
            existing = conn.execute("select id from users where email = ?", (clean_email,)).fetchone()
            if existing:
                raise AuthError("An account with this email already exists. Please sign in.")
            conn.execute(
                """
                insert into users (id, email, password_hash, full_name, plan_id, credits_balance, credits_used_this_period, period_reset_at, created_at)
                values (?, ?, ?, ?, 'free', 50, 0, ?, ?)
                """,
                (user_id, clean_email, pw_hash, full_name.strip(), reset_iso, now_iso),
            )
            conn.execute(
                """
                insert into credit_transactions (id, user_id, amount, balance_after, action, description, metadata, created_at)
                values (?, ?, 50, 50, 'signup_grant', 'Welcome bonus: 50 Free credits', '{}', ?)
                """,
                (tx_id, user_id, now_iso),
            )
            conn.commit()
            row = dict(conn.execute("select * from users where id = ?", (user_id,)).fetchone())
        finally:
            conn.close()

    token = _sign_local_token(user_id, clean_email)
    return {
        "requires_email_confirmation": False,
        "access_token": token,
        "user": _enrich_profile(row),
        "message": "Welcome! 50 Free credits granted.",
    }


async def login_user(email: str, password: str) -> Dict[str, Any]:
    clean_email = validate_non_disposable_email(email)
    if is_supabase_configured():
        sb_url, sb_anon, _ = _supabase_cfg()
        async with httpx.AsyncClient(timeout=15.0) as client:
            r = await client.post(
                f"{sb_url}/auth/v1/token?grant_type=password",
                headers={"apikey": sb_anon, "Content-Type": "application/json"},
                json={"email": clean_email, "password": password},
            )
            data = r.json()
            if r.status_code >= 400:
                msg = data.get("error_description") or data.get("msg") or "Invalid email or password."
                raise AuthError(msg)
            token = data.get("access_token")
            user_id = (data.get("user") or {}).get("id")
            if not token or not user_id:
                raise AuthError("Invalid login response from Supabase.")
            profile = await get_profile_by_id(user_id)
            return {"access_token": token, "user": profile}

    with _SQLITE_LOCK:
        conn = sqlite3.connect(DB_PATH)
        conn.row_factory = sqlite3.Row
        try:
            row = conn.execute("select * from users where email = ?", (clean_email,)).fetchone()
            if not row or not _verify_password(password, row["password_hash"]):
                raise AuthError("Invalid email or password.")
            row_dict = dict(row)
        finally:
            conn.close()

    profile = await _maybe_reset_monthly_credits(row_dict)
    token = _sign_local_token(profile["id"], profile["email"])
    return {"access_token": token, "user": profile}


async def get_user_from_token(token: Optional[str]) -> Dict[str, Any]:
    if not token:
        raise AuthError("Authentication required. Please sign in or create a free account.")
    if token.lower().startswith("bearer "):
        token = token[7:].strip()

    if is_supabase_configured():
        sb_url, sb_anon, _ = _supabase_cfg()
        async with httpx.AsyncClient(timeout=15.0) as client:
            r = await client.get(
                f"{sb_url}/auth/v1/user",
                headers={"apikey": sb_anon, "Authorization": f"Bearer {token}"},
            )
            if r.status_code >= 400:
                raise AuthError("Session expired or invalid. Please sign in again.")
            user_id = r.json().get("id")
            if not user_id:
                raise AuthError("Invalid session user.")
            return await get_profile_by_id(user_id)

    payload = _verify_local_token(token)
    if not payload:
        raise AuthError("Session expired or invalid. Please sign in again.")
    return await get_profile_by_id(payload["sub"])


async def get_profile_by_id(user_id: str) -> Dict[str, Any]:
    if is_supabase_configured():
        sb_url, _, _ = _supabase_cfg()
        async with httpx.AsyncClient(timeout=15.0) as client:
            r = await client.get(
                f"{sb_url}/rest/v1/profiles",
                headers=_sb_headers(True),
                params={"id": f"eq.{user_id}", "select": "*"},
            )
            rows = r.json() if r.status_code == 200 else []
            if not rows:
                raise AuthError("User profile not found.")
            return await _maybe_reset_monthly_credits(rows[0])

    with _SQLITE_LOCK:
        conn = sqlite3.connect(DB_PATH)
        conn.row_factory = sqlite3.Row
        try:
            row = conn.execute("select * from users where id = ?", (user_id,)).fetchone()
            if not row:
                raise AuthError("User not found.")
            row_dict = dict(row)
        finally:
            conn.close()
    return await _maybe_reset_monthly_credits(row_dict)


async def _maybe_reset_monthly_credits(row: Dict[str, Any]) -> Dict[str, Any]:
    reset_str = row.get("period_reset_at")
    if not reset_str:
        return _enrich_profile(row)
    try:
        reset_dt = datetime.fromisoformat(reset_str.replace("Z", "+00:00"))
    except Exception:
        return _enrich_profile(row)

    if _now_utc() < reset_dt:
        return _enrich_profile(row)

    plan_id = row.get("plan_id", "free")
    plan = PLANS.get(plan_id, PLANS["free"])
    old_bal = int(row.get("credits_balance") or 0)
    rollover = min(old_bal, plan["max_rollover"]) if plan["rollover"] else 0
    new_bal = plan["monthly_credits"] + rollover
    next_reset = _next_month_iso()
    desc = (
        f"Monthly reset ({plan['name']}): {plan['monthly_credits']} credits"
        + (f" + {rollover} rollover" if rollover > 0 else "")
    )
    now_iso = _now_utc().isoformat()

    if is_supabase_configured():
        sb_url, _, _ = _supabase_cfg()
        async with httpx.AsyncClient(timeout=15.0) as client:
            await client.patch(
                f"{sb_url}/rest/v1/profiles",
                headers=_sb_headers(True),
                params={"id": f"eq.{row['id']}"},
                json={
                    "credits_balance": new_bal,
                    "credits_used_this_period": 0,
                    "period_reset_at": next_reset,
                    "alert_80_sent": False,
                    "alert_100_sent": False,
                },
            )
            await client.post(
                f"{sb_url}/rest/v1/credit_transactions",
                headers=_sb_headers(True),
                json={
                    "user_id": row["id"],
                    "amount": new_bal,
                    "balance_after": new_bal,
                    "action": "monthly_reset",
                    "description": desc,
                },
            )
    else:
        with _SQLITE_LOCK:
            conn = sqlite3.connect(DB_PATH)
            try:
                conn.execute(
                    """
                    update users
                    set credits_balance = ?, credits_used_this_period = 0, period_reset_at = ?, alert_80_sent = 0, alert_100_sent = 0
                    where id = ?
                    """,
                    (new_bal, next_reset, row["id"]),
                )
                conn.execute(
                    """
                    insert into credit_transactions (id, user_id, amount, balance_after, action, description, metadata, created_at)
                    values (?, ?, ?, ?, 'monthly_reset', ?, '{}', ?)
                    """,
                    (str(uuid.uuid4()), row["id"], new_bal, new_bal, desc, now_iso),
                )
                conn.commit()
            finally:
                conn.close()

    row["credits_balance"] = new_bal
    row["credits_used_this_period"] = 0
    row["period_reset_at"] = next_reset
    row["alert_80_sent"] = False
    row["alert_100_sent"] = False
    cache_delete(f"shortcraft:profile:{row['id']}")
    return _enrich_profile(row)


async def deduct_credit(
    user_id: str,
    amount: int,
    action: str,
    description: str,
    metadata: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Server-side authoritative credit deduction before running any expensive operation."""
    profile = await get_profile_by_id(user_id)
    plan_id = profile["plan_id"]
    balance = profile["credits_balance"]

    if balance < amount:
        if plan_id == "free":
            raise InsufficientCreditsError(
                "You've used all your free credits. Upgrade to Pro for 1,000/mo.",
                plan_id="free",
                balance=balance,
            )
        raise InsufficientCreditsError(
            "You're out of credits for this billing period. Buy a credit top-up pack or upgrade your plan.",
            plan_id=plan_id,
            balance=balance,
        )

    new_bal = balance - amount
    new_used = profile["credits_used_this_period"] + amount
    allowance = profile["monthly_allowance"]
    pct = (new_used / max(1, allowance)) * 100.0

    alert_80 = profile["alert_80_sent"]
    alert_100 = profile["alert_100_sent"]
    triggered_alert = None

    if pct >= 100.0 and not alert_100:
        alert_100 = True
        alert_80 = True
        triggered_alert = 100
        _send_usage_alert_email(profile["email"], 100, profile["plan_name"], new_bal)
    elif pct >= 80.0 and not alert_80:
        alert_80 = True
        triggered_alert = 80
        _send_usage_alert_email(profile["email"], 80, profile["plan_name"], new_bal)

    now_iso = _now_utc().isoformat()
    meta = metadata or {}

    if is_supabase_configured():
        sb_url, _, _ = _supabase_cfg()
        async with httpx.AsyncClient(timeout=15.0) as client:
            # Atomic balance guard with PostgREST gte check
            r = await client.patch(
                f"{sb_url}/rest/v1/profiles",
                headers={**_sb_headers(True), "Prefer": "return=representation"},
                params={"id": f"eq.{user_id}", "credits_balance": f"gte.{amount}"},
                json={
                    "credits_balance": new_bal,
                    "credits_used_this_period": new_used,
                    "alert_80_sent": alert_80,
                    "alert_100_sent": alert_100,
                },
            )
            updated_rows = r.json() if r.status_code == 200 else []
            if not updated_rows:
                raise InsufficientCreditsError(
                    "Insufficient credits.", plan_id=plan_id, balance=balance
                )
            await client.post(
                f"{sb_url}/rest/v1/credit_transactions",
                headers=_sb_headers(True),
                json={
                    "user_id": user_id,
                    "amount": -amount,
                    "balance_after": new_bal,
                    "action": action,
                    "description": description,
                    "metadata": meta,
                },
            )
            enriched = _enrich_profile(updated_rows[0])
    else:
        with _SQLITE_LOCK:
            conn = sqlite3.connect(DB_PATH)
            conn.row_factory = sqlite3.Row
            try:
                cur = conn.execute(
                    """
                    update users
                    set credits_balance = credits_balance - ?,
                        credits_used_this_period = credits_used_this_period + ?,
                        alert_80_sent = ?,
                        alert_100_sent = ?
                    where id = ? and credits_balance >= ?
                    """,
                    (amount, amount, int(alert_80), int(alert_100), user_id, amount),
                )
                if cur.rowcount == 0:
                    raise InsufficientCreditsError(
                        "Insufficient credits.", plan_id=plan_id, balance=balance
                    )
                row = dict(conn.execute("select * from users where id = ?", (user_id,)).fetchone())
                conn.execute(
                    """
                    insert into credit_transactions (id, user_id, amount, balance_after, action, description, metadata, created_at)
                    values (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (str(uuid.uuid4()), user_id, -amount, row["credits_balance"], action, description, json.dumps(meta), now_iso),
                )
                conn.commit()
                enriched = _enrich_profile(row)
            finally:
                conn.close()

    if triggered_alert:
        enriched["just_triggered_alert"] = triggered_alert
    return enriched


async def grant_credits(
    user_id: str,
    amount: int,
    action: str,
    description: str,
    new_plan_id: Optional[str] = None,
    stripe_customer_id: Optional[str] = None,
    stripe_subscription_id: Optional[str] = None,
    reset_usage: bool = False,
) -> Dict[str, Any]:
    profile = await get_profile_by_id(user_id)
    new_bal = profile["credits_balance"] + amount
    if reset_usage and new_plan_id and new_plan_id in PLANS:
        # On plan upgrade grant, ensure user gets at least the new plan's monthly allowance
        new_bal = max(new_bal, PLANS[new_plan_id]["monthly_credits"])
    now_iso = _now_utc().isoformat()

    updates: Dict[str, Any] = {"credits_balance": new_bal}
    if new_plan_id:
        updates["plan_id"] = new_plan_id
    if reset_usage:
        updates["credits_used_this_period"] = 0
        updates["alert_80_sent"] = False
        updates["alert_100_sent"] = False
        updates["period_reset_at"] = _next_month_iso()
    if stripe_customer_id:
        updates["stripe_customer_id"] = stripe_customer_id
    if stripe_subscription_id:
        updates["stripe_subscription_id"] = stripe_subscription_id

    if is_supabase_configured():
        sb_url, _, _ = _supabase_cfg()
        async with httpx.AsyncClient(timeout=15.0) as client:
            r = await client.patch(
                f"{sb_url}/rest/v1/profiles",
                headers={**_sb_headers(True), "Prefer": "return=representation"},
                params={"id": f"eq.{user_id}"},
                json=updates,
            )
            rows = r.json()
            await client.post(
                f"{sb_url}/rest/v1/credit_transactions",
                headers=_sb_headers(True),
                json={
                    "user_id": user_id,
                    "amount": amount,
                    "balance_after": new_bal,
                    "action": action,
                    "description": description,
                },
            )
            return _enrich_profile(rows[0])

    with _SQLITE_LOCK:
        conn = sqlite3.connect(DB_PATH)
        conn.row_factory = sqlite3.Row
        try:
            set_clauses = ", ".join(f"{k} = ?" for k in updates.keys())
            conn.execute(f"update users set {set_clauses} where id = ?", (*updates.values(), user_id))
            conn.execute(
                """
                insert into credit_transactions (id, user_id, amount, balance_after, action, description, metadata, created_at)
                values (?, ?, ?, ?, ?, ?, '{}', ?)
                """,
                (str(uuid.uuid4()), user_id, amount, new_bal, action, description, now_iso),
            )
            conn.commit()
            row = dict(conn.execute("select * from users where id = ?", (user_id,)).fetchone())
        finally:
            conn.close()
    cache_delete(f"shortcraft:profile:{user_id}")
    return _enrich_profile(row)


async def list_user_transactions(user_id: str, limit: int = 50) -> List[Dict[str, Any]]:
    if is_supabase_configured():
        sb_url, _, _ = _supabase_cfg()
        async with httpx.AsyncClient(timeout=15.0) as client:
            r = await client.get(
                f"{sb_url}/rest/v1/credit_transactions",
                headers=_sb_headers(True),
                params={"user_id": f"eq.{user_id}", "order": "created_at.desc", "limit": str(limit)},
            )
            return r.json() if r.status_code == 200 else []

    with _SQLITE_LOCK:
        conn = sqlite3.connect(DB_PATH)
        conn.row_factory = sqlite3.Row
        try:
            rows = conn.execute(
                "select * from credit_transactions where user_id = ? order by created_at desc limit ?",
                (user_id, limit),
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()


async def save_video_metadata(
    user_id: str,
    youtube_video_id: str,
    youtube_url: str,
    title: str,
    channel: str,
    duration: float,
    license_str: str,
    is_cc: bool,
    r2_original_key: Optional[str] = None,
    r2_original_url: Optional[str] = None,
    r2_thumbnail_key: Optional[str] = None,
    r2_thumbnail_url: Optional[str] = None,
) -> str:
    vid_uuid = str(uuid.uuid4())
    now_iso = _now_utc().isoformat()
    record = {
        "id": vid_uuid,
        "user_id": user_id,
        "youtube_video_id": youtube_video_id,
        "youtube_url": youtube_url,
        "title": title,
        "channel": channel,
        "duration": duration,
        "license": license_str,
        "is_creative_commons": is_cc,
        "r2_original_key": r2_original_key,
        "r2_original_url": r2_original_url,
        "r2_thumbnail_key": r2_thumbnail_key,
        "r2_thumbnail_url": r2_thumbnail_url,
        "created_at": now_iso,
    }
    if is_supabase_configured():
        sb_url, _, _ = _supabase_cfg()
        async with httpx.AsyncClient(timeout=15.0) as client:
            await client.post(f"{sb_url}/rest/v1/videos", headers=_sb_headers(True), json=record)
        return vid_uuid

    with _SQLITE_LOCK:
        conn = sqlite3.connect(DB_PATH)
        try:
            conn.execute(
                """
                insert into videos (id, user_id, youtube_video_id, youtube_url, title, channel, duration, license, is_creative_commons, r2_original_key, r2_original_url, r2_thumbnail_key, r2_thumbnail_url, created_at)
                values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    vid_uuid, user_id, youtube_video_id, youtube_url, title, channel, duration,
                    license_str, int(is_cc), r2_original_key, r2_original_url, r2_thumbnail_key, r2_thumbnail_url, now_iso,
                ),
            )
            conn.commit()
        finally:
            conn.close()
    return vid_uuid


def save_clip_metadata_sync(
    user_id: str,
    youtube_video_id: str,
    title: str,
    start_sec: float,
    end_sec: float,
    duration_sec: float,
    resolution: str,
    caption_language: str,
    r2_clip_key: Optional[str],
    r2_clip_url: str,
    r2_thumbnail_key: Optional[str],
    r2_thumbnail_url: str,
    virality_score: Optional[int] = None,
) -> None:
    clip_uuid = str(uuid.uuid4())
    now_iso = _now_utc().isoformat()
    record = {
        "id": clip_uuid,
        "user_id": user_id,
        "youtube_video_id": youtube_video_id,
        "title": title,
        "start_sec": start_sec,
        "end_sec": end_sec,
        "duration_sec": duration_sec,
        "virality_score": virality_score,
        "resolution": resolution,
        "caption_language": caption_language,
        "r2_clip_key": r2_clip_key,
        "r2_clip_url": r2_clip_url,
        "r2_thumbnail_key": r2_thumbnail_key,
        "r2_thumbnail_url": r2_thumbnail_url,
        "created_at": now_iso,
    }
    if is_supabase_configured():
        sb_url, _, _ = _supabase_cfg()
        try:
            httpx.post(f"{sb_url}/rest/v1/generated_clips", headers=_sb_headers(True), json=record, timeout=10.0)
        except Exception:
            pass
        return

    with _SQLITE_LOCK:
        conn = sqlite3.connect(DB_PATH)
        try:
            conn.execute(
                """
                insert into generated_clips (id, user_id, video_id, youtube_video_id, title, start_sec, end_sec, duration_sec, virality_score, resolution, caption_language, r2_clip_key, r2_clip_url, r2_thumbnail_key, r2_thumbnail_url, created_at)
                values (?, ?, NULL, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    clip_uuid, user_id, youtube_video_id, title, start_sec, end_sec, duration_sec,
                    virality_score, resolution, caption_language, r2_clip_key, r2_clip_url, r2_thumbnail_key, r2_thumbnail_url, now_iso,
                ),
            )
            conn.commit()
        finally:
            conn.close()


async def list_user_clips(user_id: str, limit: int = 30) -> List[Dict[str, Any]]:
    if is_supabase_configured():
        sb_url, _, _ = _supabase_cfg()
        async with httpx.AsyncClient(timeout=15.0) as client:
            r = await client.get(
                f"{sb_url}/rest/v1/generated_clips",
                headers=_sb_headers(True),
                params={"user_id": f"eq.{user_id}", "order": "created_at.desc", "limit": str(limit)},
            )
            return r.json() if r.status_code == 200 else []

    with _SQLITE_LOCK:
        conn = sqlite3.connect(DB_PATH)
        conn.row_factory = sqlite3.Row
        try:
            rows = conn.execute(
                "select * from generated_clips where user_id = ? order by created_at desc limit ?",
                (user_id, limit),
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()
