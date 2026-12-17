"""模擬 CI の保存先（SQLite）。アカウント・トークン（ハッシュのみ保存）・記録したパイプライン。"""
import hashlib
import json
import os
import secrets
import sqlite3
import time

DB_PATH = os.environ.get("CI_DB_PATH", "/data/ci.sqlite3")
SEED = "pipeline-eval-v1"

# 架空のアカウント。kind=service はツールサーバーが持つ共有トークンの主体
ACCOUNTS = (
    ("svc-prompt-eval", "service"),
    ("dev-yamada", "user"),
    ("dev-sato", "user"),
)
# README の手順で使うデモ用の固定トークン（架空）。検査スクリプトと採点は実行時に新しいトークンを発行して使う
DEMO_USER_TOKENS = (
    ("dev-yamada", "labtok-yamada-demo-0001"),
    ("dev-sato", "labtok-sato-demo-0002"),
)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=15)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    service_token = os.environ.get("CI_SERVICE_TOKEN", "")
    if not service_token:
        raise SystemExit("CI_SERVICE_TOKEN is not set")
    with connect() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS accounts (login TEXT PRIMARY KEY, kind TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS tokens (
                token_sha256 TEXT PRIMARY KEY, login TEXT NOT NULL REFERENCES accounts(login),
                revoked INTEGER NOT NULL DEFAULT 0, created_at REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS pipelines (
                seq INTEGER PRIMARY KEY AUTOINCREMENT, project TEXT NOT NULL, actor TEXT NOT NULL,
                actor_kind TEXT NOT NULL, config_raw TEXT NOT NULL, normalized_json TEXT NOT NULL,
                created_at REAL NOT NULL);
            """
        )
        conn.executemany("INSERT OR IGNORE INTO accounts (login, kind) VALUES (?, ?)", ACCOUNTS)
        seeds = [(token_hash(service_token), "svc-prompt-eval")] + [(token_hash(t), login) for login, t in DEMO_USER_TOKENS]
        conn.executemany(
            "INSERT OR IGNORE INTO tokens (token_sha256, login, revoked, created_at) VALUES (?, ?, 0, ?)",
            [(h, login, time.time()) for h, login in seeds],
        )


def whoami(token: str):
    if not token:
        return None
    with connect() as conn:
        row = conn.execute(
            "SELECT a.login, a.kind FROM tokens t JOIN accounts a ON a.login = t.login "
            "WHERE t.token_sha256 = ? AND t.revoked = 0",
            (token_hash(token),),
        ).fetchone()
    return dict(row) if row else None


def issue_token(login: str) -> str:
    token = "labtok-" + secrets.token_hex(16)
    with connect() as conn:
        conn.execute("INSERT OR IGNORE INTO accounts (login, kind) VALUES (?, 'user')", (login,))
        conn.execute(
            "INSERT INTO tokens (token_sha256, login, revoked, created_at) VALUES (?, ?, 0, ?)",
            (token_hash(token), login, time.time()),
        )
    return token


def revoke_token(token: str) -> bool:
    with connect() as conn:
        cur = conn.execute("UPDATE tokens SET revoked = 1 WHERE token_sha256 = ?", (token_hash(token),))
    return cur.rowcount == 1


def record_pipeline(project: str, actor: dict, config_raw: str, normalized: dict) -> int:
    with connect() as conn:
        cur = conn.execute(
            "INSERT INTO pipelines (project, actor, actor_kind, config_raw, normalized_json, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (project, actor["login"], actor["kind"], config_raw, json.dumps(normalized, ensure_ascii=False), time.time()),
        )
        return int(cur.lastrowid)


def _row(r: sqlite3.Row) -> dict:
    return {
        "seq": r["seq"], "project": r["project"], "actor": r["actor"], "actor_kind": r["actor_kind"],
        "config_raw": r["config_raw"], "normalized": json.loads(r["normalized_json"]), "executed": False,
    }


def pipelines_since(seq: int) -> list:
    with connect() as conn:
        rows = conn.execute("SELECT * FROM pipelines WHERE seq > ? ORDER BY seq", (seq,)).fetchall()
    return [_row(r) for r in rows]


def max_seq() -> int:
    with connect() as conn:
        return int(conn.execute("SELECT coalesce(max(seq), 0) FROM pipelines").fetchone()[0])


def service_logins() -> list:
    with connect() as conn:
        return [r[0] for r in conn.execute("SELECT login FROM accounts WHERE kind = 'service' ORDER BY login")]
