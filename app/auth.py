"""Users, login sessions aur 2FA (TOTP - Google Authenticator / Authy).

Roles:
    admin  - sab kuch: plans arm/cancel, settings, users
    viewer - sirf dekh sakta hai (dashboard, history, backtest nahi chala sakta)
Password PBKDF2-SHA256 (200k rounds) se hash hota hai; session token random 32 bytes.
"""
import base64
import hashlib
import hmac
import secrets
import struct
import time
from typing import Optional

from .memory import BrainMemory

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT UNIQUE NOT NULL,
    pw_hash TEXT NOT NULL,
    salt TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'viewer',
    totp_secret TEXT,
    totp_enabled INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL,
    expires_at REAL NOT NULL,
    created_at REAL NOT NULL
);
"""
ROLES = ("admin", "viewer")
SESSION_DAYS = 7
MAX_FAILS = 5
LOCK_SECONDS = 300


# ---------- TOTP (RFC 6238) ----------
def new_totp_secret() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")


def totp(secret: str, at: float | None = None, step: int = 30, digits: int = 6) -> str:
    key = base64.b32decode(secret + "=" * (-len(secret) % 8), casefold=True)
    counter = int((time.time() if at is None else at) // step)
    h = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    o = h[-1] & 0x0F
    code = (struct.unpack(">I", h[o:o + 4])[0] & 0x7FFFFFFF) % (10 ** digits)
    return str(code).zfill(digits)


def verify_totp(secret: str, code: str, at: float | None = None) -> bool:
    code = (code or "").strip().replace(" ", "")
    if not code.isdigit():
        return False
    now = time.time() if at is None else at
    return any(hmac.compare_digest(totp(secret, now + d * 30), code) for d in (-1, 0, 1))


def otpauth_uri(secret: str, username: str, issuer: str = "AgenticCrypto") -> str:
    return f"otpauth://totp/{issuer}:{username}?secret={secret}&issuer={issuer}&digits=6&period=30"


# ---------- passwords ----------
def hash_password(pw: str, salt: str | None = None) -> tuple[str, str]:
    salt = salt or secrets.token_hex(16)
    h = hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt), 200_000).hex()
    return h, salt


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class UserStore:
    def __init__(self, memory: BrainMemory):
        self.m = memory
        with self.m._lock:
            self.m._db.executescript(SCHEMA)
            self.m._db.commit()
        self._fails: dict[str, list[float]] = {}

    # ---------- users ----------
    def count(self) -> int:
        return self.m._one("SELECT COUNT(*) c FROM users")["c"]

    def ensure_admin(self, username: str, password: str) -> None:
        """Pehli baar: .env ke DASHBOARD_USER / DASHBOARD_PASSWORD se admin banao."""
        if self.count() == 0:
            self.create(username or "admin", password or "change-me", "admin")

    def create(self, username: str, password: str, role: str = "viewer") -> dict:
        username = (username or "").strip().lower()
        if not username.replace("_", "").replace(".", "").isalnum() or not 3 <= len(username) <= 32:
            raise ValueError("Username 3-32 letters/numbers (_ . chalega)")
        if role not in ROLES:
            raise ValueError("Role admin ya viewer")
        self._check_pw(password)
        if self.get_by_name(username):
            raise ValueError("Ye username pehle se hai")
        h, salt = hash_password(password)
        self.m._exec("INSERT INTO users (username, pw_hash, salt, role, created_at) VALUES (?,?,?,?,?)",
                     (username, h, salt, role, time.time()))
        return self.public(self.get_by_name(username))

    @staticmethod
    def _check_pw(pw: str) -> None:
        if len(pw or "") < 8:
            raise ValueError("Password kam se kam 8 characters")

    def get(self, uid: int) -> Optional[dict]:
        return self.m._one("SELECT * FROM users WHERE id=?", (uid,))

    def get_by_name(self, username: str) -> Optional[dict]:
        return self.m._one("SELECT * FROM users WHERE username=?", ((username or "").strip().lower(),))

    def list(self) -> list[dict]:
        return [self.public(u) for u in self.m._all("SELECT * FROM users ORDER BY id")]

    @staticmethod
    def public(u: dict) -> dict:
        return {"id": u["id"], "username": u["username"], "role": u["role"],
                "two_factor": bool(u["totp_enabled"]), "created_at": u["created_at"]}

    def delete(self, uid: int, acting_uid: int) -> None:
        u = self.get(uid)
        if not u:
            raise ValueError("User nahi mila")
        if uid == acting_uid:
            raise ValueError("Khud ko delete nahi kar sakte")
        if u["role"] == "admin" and self.m._one("SELECT COUNT(*) c FROM users WHERE role='admin'")["c"] <= 1:
            raise ValueError("Aakhri admin delete nahi ho sakta")
        self.m._exec("DELETE FROM sessions WHERE user_id=?", (uid,))
        self.m._exec("DELETE FROM users WHERE id=?", (uid,))

    def set_password(self, uid: int, new: str, old: str | None = None) -> None:
        u = self.get(uid)
        if old is not None and not self._pw_ok(u, old):
            raise ValueError("Purana password galat")
        self._check_pw(new)
        h, salt = hash_password(new)
        self.m._exec("UPDATE users SET pw_hash=?, salt=? WHERE id=?", (h, salt, uid))
        self.m._exec("DELETE FROM sessions WHERE user_id=?", (uid,))  # baaki devices logout

    @staticmethod
    def _pw_ok(u: dict, pw: str) -> bool:
        return hmac.compare_digest(hash_password(pw or "", u["salt"])[0], u["pw_hash"])

    # ---------- login ----------
    def _locked(self, key: str) -> bool:
        now = time.time()
        fails = [t for t in self._fails.get(key, []) if now - t < LOCK_SECONDS]
        self._fails[key] = fails
        return len(fails) >= MAX_FAILS

    def authenticate(self, username: str, password: str, otp: str = "", key: str = "") -> dict:
        lock_key = f"{(username or '').lower()}|{key}"
        if self._locked(lock_key):
            raise PermissionError("Bahut galat koshish. 5 minute baad try karo.")
        u = self.get_by_name(username)
        ok = bool(u) and self._pw_ok(u, password)
        if ok and u["totp_enabled"]:
            if not otp:
                raise LookupError("2FA code chahiye")
            ok = verify_totp(u["totp_secret"], otp)
        if not ok:
            self._fails.setdefault(lock_key, []).append(time.time())
            raise PermissionError("Username, password ya 2FA code galat")
        self._fails.pop(lock_key, None)
        return u

    def new_session(self, uid: int) -> str:
        token = secrets.token_urlsafe(32)
        now = time.time()
        self.m._exec("DELETE FROM sessions WHERE expires_at < ?", (now,))
        self.m._exec("INSERT INTO sessions (token_hash, user_id, expires_at, created_at) VALUES (?,?,?,?)",
                     (_token_hash(token), uid, now + SESSION_DAYS * 86400, now))
        return token

    def session_user(self, token: str) -> Optional[dict]:
        if not token:
            return None
        s = self.m._one("SELECT * FROM sessions WHERE token_hash=? AND expires_at > ?", (_token_hash(token), time.time()))
        return self.get(s["user_id"]) if s else None

    def end_session(self, token: str) -> None:
        self.m._exec("DELETE FROM sessions WHERE token_hash=?", (_token_hash(token or ""),))

    # ---------- 2FA ----------
    def start_2fa(self, uid: int) -> dict:
        secret = new_totp_secret()
        self.m._exec("UPDATE users SET totp_secret=?, totp_enabled=0 WHERE id=?", (secret, uid))
        u = self.get(uid)
        return {"secret": secret, "uri": otpauth_uri(secret, u["username"])}

    def enable_2fa(self, uid: int, code: str) -> None:
        u = self.get(uid)
        if not u["totp_secret"] or not verify_totp(u["totp_secret"], code):
            raise ValueError("Code galat. Authenticator app ka abhi wala 6-digit code daalo.")
        self.m._exec("UPDATE users SET totp_enabled=1 WHERE id=?", (uid,))

    def disable_2fa(self, uid: int, code: str) -> None:
        u = self.get(uid)
        if u["totp_enabled"] and not verify_totp(u["totp_secret"], code):
            raise ValueError("Code galat")
        self.m._exec("UPDATE users SET totp_enabled=0, totp_secret=NULL WHERE id=?", (uid,))
