"""Append-only, hash-chained and HMAC-signed audit log (SQLite).

Every row links to the previous hash and carries an HMAC-SHA256 signature
keyed by ``SENTINEL_AUDIT_SECRET``. Tampering with any payload, hash link or
signature breaks ``verify_chain()``. A clearly-labelled dev fallback key keeps
offline demos working; production must set the environment secret.
"""
import hashlib, hmac, json, os, sqlite3, time, warnings

SCHEMA = """CREATE TABLE IF NOT EXISTS audit(
 id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, agent_id TEXT, symbol TEXT,
 requested REAL, final REAL, decision TEXT, payload TEXT, prev_hash TEXT, hash TEXT,
 prompt_hash TEXT, model_id TEXT, state_hash TEXT, human_approval_ts REAL, hmac_sig TEXT)"""

_COLUMNS = {
    "prompt_hash": "TEXT", "model_id": "TEXT", "state_hash": "TEXT",
    "human_approval_ts": "REAL", "hmac_sig": "TEXT",
}


def connect(db):
    c = sqlite3.connect(db)
    c.execute(SCHEMA)
    existing = {row[1] for row in c.execute("PRAGMA table_info(audit)")}
    for name, typ in _COLUMNS.items():
        if name not in existing:
            c.execute(f"ALTER TABLE audit ADD COLUMN {name} {typ}")
    c.commit()
    return c


def _secret() -> bytes:
    value = os.environ.get("SENTINEL_AUDIT_SECRET")
    if value:
        return value.encode()
    warnings.warn("SENTINEL_AUDIT_SECRET is unset; using local dev key (not production safe)",
                  RuntimeWarning, stacklevel=3)
    return b"sentinel-local-dev-audit-secret-DO-NOT-USE-IN-PRODUCTION"


def _sign(prev: str, digest: str, payload: str) -> str:
    msg = f"{prev}|{digest}|{payload}".encode()
    return hmac.new(_secret(), msg, hashlib.sha256).hexdigest()


def append(db, v: dict, *, prompt_hash=None, model_id=None, state_hash=None,
           human_approval_ts=None):
    c = connect(db)
    row = c.execute("SELECT hash FROM audit ORDER BY id DESC LIMIT 1").fetchone()
    prev = row[0] if row else "GENESIS"
    provenance = {
        "prompt_hash": prompt_hash if prompt_hash is not None else v.get("prompt_hash"),
        "model_id": model_id if model_id is not None else v.get("model_id"),
        "state_hash": state_hash if state_hash is not None else v.get("state_hash"),
        "human_approval_ts": (human_approval_ts if human_approval_ts is not None
                              else v.get("human_approval_ts")),
    }
    # Provenance lives INSIDE the signed payload as well as in its own columns,
    # so verify_chain() detects tampering with either representation.
    recorded = dict(v)
    recorded.update(provenance)
    payload = json.dumps(recorded, sort_keys=True, default=str)
    digest = hashlib.sha256((prev + payload).encode()).hexdigest()
    sig = _sign(prev, digest, payload)
    cur = c.execute(
        "INSERT INTO audit(ts,agent_id,symbol,requested,final,decision,payload,prev_hash,hash,"
        "prompt_hash,model_id,state_hash,human_approval_ts,hmac_sig)"
        " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (time.time(), v["agent_id"], v["symbol"], v["requested_usd"], v["final_usd"],
         v["decision"], payload, prev, digest,
         provenance["prompt_hash"], provenance["model_id"],
         provenance["state_hash"], provenance["human_approval_ts"],
         sig))
    c.commit()
    return cur.lastrowid, digest


def verify_chain(db) -> bool:
    c = connect(db)
    prev = "GENESIS"
    for payload, ph, digest, sig, prompt_hash, model_id, state_hash, approved in c.execute(
            "SELECT payload, prev_hash, hash, hmac_sig, prompt_hash, model_id, "
            "state_hash, human_approval_ts FROM audit ORDER BY id"):
        if ph != prev or hashlib.sha256((prev + payload).encode()).hexdigest() != digest:
            return False
        if not sig or not hmac.compare_digest(sig, _sign(prev, digest, payload)):
            return False
        try:
            signed = json.loads(payload)
        except (TypeError, ValueError):
            return False
        if (signed.get("prompt_hash") != prompt_hash
                or signed.get("model_id") != model_id
                or signed.get("state_hash") != state_hash
                or signed.get("human_approval_ts") != approved):
            return False  # provenance column tampering
        prev = digest
    return True


def verify(db) -> bool:
    """Backward-compatible alias used by the demos and API."""
    return verify_chain(db)


def daily_notional(db, agent_id):
    c = connect(db)
    r = c.execute("SELECT COALESCE(SUM(final),0) FROM audit WHERE agent_id=? AND ts>?",
                  (agent_id, time.time() - 86400)).fetchone()
    return r[0]


def recent_count(db, agent_id, secs=60):
    c = connect(db)
    return c.execute("SELECT COUNT(*) FROM audit WHERE agent_id=? AND ts>?",
                     (agent_id, time.time() - secs)).fetchone()[0]


def rows(db, limit=100):
    """Stable 9-column shape consumed by the API/tests."""
    c = connect(db)
    return c.execute("SELECT id,ts,agent_id,symbol,requested,final,decision,payload,hash "
                     "FROM audit ORDER BY id DESC LIMIT ?", (limit,)).fetchall()


def rows_full(db, limit=100):
    c = connect(db)
    return c.execute("SELECT id,ts,agent_id,symbol,requested,final,decision,payload,"
                     "prompt_hash,model_id,state_hash,human_approval_ts,hmac_sig "
                     "FROM audit ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
