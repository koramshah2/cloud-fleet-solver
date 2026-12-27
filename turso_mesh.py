"""
Turso LibSQL KV Mesh (turso_mesh.py)
Authoritative high-performance Key-Value replacement for Upstash Redis across AAA AUTO.
Uses Turso LibSQL (table `kv_mesh`) with 25,000,000 requests/month free tier and zero rate limits.

Guarantees 100% backward-compatibility with all legacy upstash_* and get_upstash_* callers.
"""

import os
import json
import time
import logging
import urllib.request
import urllib.error
from typing import Any, Optional, List, Dict

try:
    from dotenv import load_dotenv
    # Search for .env in current dir, project root, or parent dirs
    curr_dir = os.path.dirname(os.path.abspath(__file__))
    env_path = os.path.join(curr_dir, ".env")
    if os.path.exists(env_path):
        load_dotenv(env_path)
    else:
        load_dotenv()
except ImportError:
    pass

logger = logging.getLogger("turso_mesh")
if not logger.handlers:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")

TURSO_URL = os.getenv("TURSO_DB_URL") or os.getenv("TURSO_URL") or ""
TURSO_TOKEN = os.getenv("TURSO_DB_TOKEN") or os.getenv("TURSO_TOKEN") or os.getenv("TURSO_AUTH_TOKEN") or ""

def _format_hrana_arg(val: Any) -> dict:
    """Formats an argument for Turso Hrana v2 HTTP pipeline."""
    if val is None:
        return {"type": "null"}
    elif isinstance(val, (int, float)):
        # Turso Hrana integer values must be passed as strings to prevent JSON numeric overflow
        return {"type": "integer", "value": str(int(val))}
    elif isinstance(val, bytes):
        import base64
        return {"type": "blob", "base64": base64.b64encode(val).decode("ascii")}
    else:
        return {"type": "text", "value": str(val)}

def turso_execute(sql: str, args: Optional[List[Any]] = None, timeout: float = 8.0) -> Optional[List[List[dict]]]:
    """
    Executes a single SQL statement on Turso LibSQL Hrana v2 pipeline.
    Returns rows as list of dicts or None on failure.
    """
    if not TURSO_URL or not TURSO_TOKEN:
        logger.warning("Turso URL or Token missing from environment.")
        return None

    http_url = TURSO_URL.replace("libsql://", "https://").rstrip("/") + "/v2/pipeline"
    formatted_args = [_format_hrana_arg(a) for a in (args or [])]

    payload = {
        "requests": [
            {
                "type": "execute",
                "stmt": {
                    "sql": sql,
                    "args": formatted_args
                }
            }
        ]
    }

    try:
        req = urllib.request.Request(
            http_url,
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {TURSO_TOKEN}",
                "Content-Type": "application/json"
            }
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            results = data.get("results", [])
            if results and results[0].get("type") == "ok":
                return (((results[0] or {}).get("response") or {}).get("result") or {}).get("rows") or []
            elif results and results[0].get("type") == "error":
                logger.error(f"Turso Hrana error: {results[0].get('error')}")
                return None
    except Exception as e:
        logger.debug(f"Turso execute error on query [{sql[:40]}...]: {e}")
        return None
    return None

def turso_execute_batch(requests_list: List[dict], timeout: float = 12.0) -> Optional[List[dict]]:
    """
    Executes a batch of requests on Turso LibSQL Hrana v2 pipeline atomically in a single HTTP roundtrip.
    """
    if not TURSO_URL or not TURSO_TOKEN:
        return None

    http_url = TURSO_URL.replace("libsql://", "https://").rstrip("/") + "/v2/pipeline"
    payload = {"requests": requests_list}

    try:
        req = urllib.request.Request(
            http_url,
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {TURSO_TOKEN}",
                "Content-Type": "application/json"
            }
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            return data.get("results", [])
    except Exception as e:
        logger.debug(f"Turso batch execute error ({len(requests_list)} requests): {e}")
        return None

def _decode_stored_value(val: Any) -> Any:
    """Safely decodes JSON values from storage, unwrapping double-encoded strings."""
    if val is None:
        return None
    curr = val
    # Unpack nested json strings up to 3 layers
    for _ in range(3):
        if isinstance(curr, str):
            curr_stripped = curr.strip()
            if (curr_stripped.startswith("{") and curr_stripped.endswith("}")) or \
               (curr_stripped.startswith("[") and curr_stripped.endswith("]")) or \
               (curr_stripped.startswith('"') and curr_stripped.endswith('"')):
                try:
                    loaded = json.loads(curr)
                    if loaded == curr:
                        break
                    curr = loaded
                except Exception:
                    break
            else:
                break
        else:
            break
    return curr

def turso_get(key: str, default: Any = None) -> Any:
    """
    Retrieves a key from `kv_mesh` table in Turso LibSQL.
    Auto-decodes JSON structures (dict, list, etc.).
    """
    rows = turso_execute("SELECT val FROM kv_mesh WHERE key = ? LIMIT 1;", [key])
    if rows and len(rows) > 0 and len(rows[0]) > 0:
        raw_val = rows[0][0].get("value")
        decoded = _decode_stored_value(raw_val)
        return decoded if decoded is not None else default
    return default

def build_accounts_slim(accounts: list) -> list:
    """Builds a lightweight (~5 KB) roster projection for sub-250ms Edge & Admin Bot UI queries."""
    slim = []
    for a in (accounts or []):
        if not isinstance(a, dict):
            continue
        tri = a.get("tri_sessions") if isinstance(a.get("tri_sessions"), dict) else {}
        s_obj = tri.get("sessions") if isinstance(tri.get("sessions"), dict) else tri
        w_ok = bool(isinstance(s_obj, dict) and str(s_obj.get("worker") or "").strip())
        s_ok = bool(isinstance(s_obj, dict) and str(s_obj.get("sentinel") or "").strip())
        b_ok = bool(isinstance(s_obj, dict) and str(s_obj.get("backup") or "").strip())
        has_sess = bool(
            (isinstance(a.get("session_string"), str) and len(a["session_string"].strip()) > 20)
            or (isinstance(a.get("session"), str) and len(a["session"].strip()) > 20)
            or w_ok or s_ok or b_ok
        )
        slim.append({
            "index": a.get("index"),
            "id": str(a.get("user_id") or a.get("id") or ""),
            "user_id": a.get("user_id"),
            "name": a.get("name", ""),
            "username": a.get("username", ""),
            "phone": a.get("phone", ""),
            "status": a.get("status", "active"),
            "session_revoked": bool(a.get("session_revoked", False)),
            "temp_money_only": bool(a.get("temp_money_only", False)),
            "added_at": a.get("added_at", ""),
            "email": a.get("email") or a.get("recovery_email") or a.get("login_email") or "",
            "login_email": a.get("login_email") or "",
            "login_email_pattern": a.get("login_email_pattern") or "",
            "login_email_verified": bool(a.get("login_email_verified", False)),
            "recovery_email": a.get("recovery_email") or "",
            "has_session": has_sess,
            "has_worker": w_ok,
            "has_sentinel": s_ok,
            "has_backup": b_ok,
            "miniapp_tokens_synced": bool(
                a.get("miniapp_tokens_synced") or a.get("chickenland_init_data") or a.get("moovalley_init_data") or a.get("vomomtaydoi_init_data") or a.get("winminerpro_init_data") or a.get("holderminer_init_data") or a.get("snowfall_init_data")
            ),
        })
    slim.sort(key=lambda x: int(x.get("index") or 999))
    return slim


def _parse_init_data_auth_date(raw: Any) -> int:
    """Extracts Unix auth_date timestamp from raw/URL-encoded Telegram initData without mutating tokens."""
    if not isinstance(raw, str) or not raw:
        return 0
    try:
        import urllib.parse as _up
        val = raw.strip()
        if "tgWebAppData=" in val:
            qs = dict(_up.parse_qsl(val))
            val = qs.get("tgWebAppData") or val
        if "%3D" in val or "%26" in val:
            val = _up.unquote(val)
        qs = dict(_up.parse_qsl(val))
        ad = int(qs.get("auth_date") or 0)
        return ad if ad > 1_000_000_000 else 0
    except Exception:
        return 0


def build_tokens_summary(tokens_map: dict) -> dict:
    """Builds a compact (~4 KB) per-account pool availability + auth_date freshness summary."""
    summary = {}
    if not isinstance(tokens_map, dict):
        return summary
    pool_specs = (
        ("CHK", ("chickenland_init_data", "chicken_init_data")),
        ("MOO", ("moovalley_init_data", "moo_init_data")),
        ("NAU", ("nautilus_init_data", "nautilusmine_init_data")),
        ("PAF", ("pixelafk_init_data", "pixel_init_data")),
        ("AGE", ("myage_init_data", "myageapp_init_data")),
        ("GMX", ("gomxu_init_data", "gomxu_bot_init_data")),
        ("HH", ("heohong_init_data", "heohongfarm_init_data")),
        ("UFO", ("ufotrombo_init_data", "ufotrombobot_init_data")),
        ("VR", ("voxelracer_init_data", "voxelracertonbot_init_data")),
        ("OMF", ("oldmanfishing_init_data", "oldmanfishingbot_init_data")),
        ("AVE", ("avedrop_init_data", "avedrop_bot_init_data")),
        ("HR", ("harvestrally_init_data", "harvestrallybot_init_data")),
        ("DOM", ("dungeonofminers_init_data", "dungeonofminersbot_init_data")),
        ("ZQN", ("zorqan_init_data", "zorqanbot_init_data")),
        ("LAY", ("layrun_init_data", "layrunbot_init_data")),
        ("VOM", ("vomomtaydoi_init_data", "vomomtaydoibot_init_data")),
        ("WIN", ("winminerpro_init_data", "winminerpro_bot_init_data")),
        ("HLM", ("holderminer_init_data", "holderminer_bot_init_data")),
        ("SF", ("snowfall_init_data", "snowfallai_init_data")),
        # M368 bots added to app.py/health but missed here, so `fleet:tokens_summary`
        # (the projection every audit/alert reads) was silently blind to them.
        ("PP", ("pixelpond_init_data", "pixelpond_bot_init_data")),
        ("PM", ("pixelmon_init_data", "pixelmongame_bot_init_data")),
        ("MB", ("moonbirds_init_data", "moon_birdsbot_init_data")),
        ("BLZ", ("bluzo_init_data", "bluzo_game_bot_init_data")),
        ("GDI", ("goldenisland_init_data", "goldenislandy_bot_init_data")),
        ("LT", ("lifetimetech_init_data", "lifetimetechbot_init_data")),
        ("PKX", ("pokexel_init_data", "pokexelbot_init_data")),
        ("PXM", ("pixelmine_init_data", "pixel_mine_ton_bot_init_data")),
        ("QNT", ("qantum_init_data", "qantumonline_bot_init_data")),
        ("FH", ("frozenhook_init_data", "frozenhookbot_init_data")),
        ("SC", ("snowclash_init_data", "snowclashbot_init_data")),
        ("XLTT", ("xelanthantoc_init_data", "xelanthantocbot_init_data")),
        ("UFC", ("ufocow_init_data", "ufocow_bot_init_data")),
        ("CHR", ("cherryrush_init_data", "cherryrushbot_init_data")),
        ("MBX", ("mbux_init_data", "mbuxbot_init_data")),
        ("TNS", ("tanos_init_data", "tanos_us_bot_init_data")),
        ("OLM", ("olimpiks_init_data", "olimpiks_bot_init_data")),
        ("EDG", ("earndoge_init_data", "earndogebot_init_data")),
        ("GE", ("goblinempire_init_data", "goblinempirebot_init_data")),
        ("FID", ("fidminer_init_data", "fidminer_bot_init_data")),
        ("GMM", ("gramminer_init_data", "gramminer_bot_init_data")),
        ("FLX", ("flux_init_data", "flux_bot_init_data")),
        ("SNW", ("snowearn_init_data", "snowearn_bot_init_data")),
    )
    for uid, tok in tokens_map.items():
        if not isinstance(tok, dict):
            continue
        pools = []
        auth_dates = {}
        for label, keys in pool_specs:
            raw_val = next((tok.get(k) for k in keys if tok.get(k)), None)
            if raw_val:
                pools.append(label)
                ad = _parse_init_data_auth_date(raw_val)
                if ad:
                    auth_dates[label] = ad
        oldest_ad = min(auth_dates.values()) if auth_dates else 0
        summary[str(uid)] = {
            "pools": pools,
            "count": len(pools),
            "auth_dates": auth_dates,
            "oldest_auth_date": oldest_ad,
            "synced_at": tok.get("synced_at") or tok.get("updated_at") or 0,
        }
    return summary


def turso_set(key: str, value: Any, ttl: Optional[int] = None) -> bool:
    """
    Persists a key-value pair to `kv_mesh` table in Turso LibSQL.
    Serializes non-string objects to JSON and automatically mirrors lightweight
    UI projections (`fleet:accounts_slim`, `fleet:tokens_summary`) in a single batch.
    """
    if value is None:
        return turso_delete(key)

    # Strip transient in-memory scratch keys before persisting account rosters so _partial_tokens never bloats Turso
    if key in ("fleet:accounts", "fleet:live_state") and isinstance(value, list):
        if any(isinstance(a, dict) and ("_partial_tokens" in a or "_extract_bots" in a) for a in value):
            value = [
                {k: v for k, v in a.items() if k not in ("_partial_tokens", "_extract_bots")}
                if isinstance(a, dict) and ("_partial_tokens" in a or "_extract_bots" in a)
                else a
                for a in value
            ]

    val_str = json.dumps(value) if not isinstance(value, str) else value
    now_ts = int(time.time())

    # Auto-sync compact edge projections in the same atomic pipeline roundtrip
    if key == "fleet:accounts":
        try:
            accs = json.loads(val_str) if isinstance(value, str) else value
            if isinstance(accs, list) and len(accs) > 0:
                slim_str = json.dumps(build_accounts_slim(accs))
                return turso_execute_batch([
                    {
                        "type": "execute",
                        "stmt": {
                            "sql": "INSERT OR REPLACE INTO kv_mesh (key, val, updated_at) VALUES (?, ?, ?);",
                            "args": [_format_hrana_arg(key), _format_hrana_arg(val_str), _format_hrana_arg(now_ts)],
                        },
                    },
                    {
                        "type": "execute",
                        "stmt": {
                            "sql": "INSERT OR REPLACE INTO kv_mesh (key, val, updated_at) VALUES (?, ?, ?);",
                            "args": [_format_hrana_arg("fleet:accounts_slim"), _format_hrana_arg(slim_str), _format_hrana_arg(now_ts)],
                        },
                    },
                ]) is not None
        except Exception:
            pass
    elif key in ("fleet:tokens_state", "miniapp_tokens"):
        try:
            tmap = json.loads(val_str) if isinstance(value, str) else value
            if isinstance(tmap, dict) and len(tmap) > 0:
                sum_str = json.dumps(build_tokens_summary(tmap))
                return turso_execute_batch([
                    {
                        "type": "execute",
                        "stmt": {
                            "sql": "INSERT OR REPLACE INTO kv_mesh (key, val, updated_at) VALUES (?, ?, ?);",
                            "args": [_format_hrana_arg(key), _format_hrana_arg(val_str), _format_hrana_arg(now_ts)],
                        },
                    },
                    {
                        "type": "execute",
                        "stmt": {
                            "sql": "INSERT OR REPLACE INTO kv_mesh (key, val, updated_at) VALUES (?, ?, ?);",
                            "args": [_format_hrana_arg("fleet:tokens_summary"), _format_hrana_arg(sum_str), _format_hrana_arg(now_ts)],
                        },
                    },
                ]) is not None
        except Exception:
            pass

    rows = turso_execute(
        "INSERT OR REPLACE INTO kv_mesh (key, val, updated_at) VALUES (?, ?, ?);",
        [key, val_str, now_ts]
    )
    return rows is not None

def turso_delete(key: str) -> bool:
    """
    Deletes a key from `kv_mesh` table in Turso LibSQL.
    """
    rows = turso_execute("DELETE FROM kv_mesh WHERE key = ?;", [key])
    return rows is not None

def turso_acquire_lock(lock_key: str, owner_id: str, ttl_seconds: int = 60) -> bool:
    """
    Acquires an atomic distributed lock in Turso LibSQL kv_mesh with TTL in a
    single Hrana v2 pipeline roundtrip (DELETE expired -> UPDATE owner ->
    INSERT OR IGNORE -> SELECT owner).
    Guarantees mutual exclusion across all cloud runners, GitHub Actions, and VPS containers.
    Prevents simultaneous MTProto connections on the same account from different IPs (AuthKeyDuplicatedError).
    """
    now_ts = int(time.time())
    try:
        batch_reqs = [
            {
                "type": "execute",
                "stmt": {
                    "sql": "DELETE FROM kv_mesh WHERE key = ? AND (? - updated_at) >= ?;",
                    "args": [_format_hrana_arg(lock_key), _format_hrana_arg(now_ts), _format_hrana_arg(ttl_seconds)],
                },
            },
            {
                "type": "execute",
                "stmt": {
                    "sql": "UPDATE kv_mesh SET updated_at = ? WHERE key = ? AND val = ?;",
                    "args": [_format_hrana_arg(now_ts), _format_hrana_arg(lock_key), _format_hrana_arg(owner_id)],
                },
            },
            {
                "type": "execute",
                "stmt": {
                    "sql": "INSERT OR IGNORE INTO kv_mesh (key, val, updated_at) VALUES (?, ?, ?);",
                    "args": [_format_hrana_arg(lock_key), _format_hrana_arg(owner_id), _format_hrana_arg(now_ts)],
                },
            },
            {
                "type": "execute",
                "stmt": {
                    "sql": "SELECT val FROM kv_mesh WHERE key = ? LIMIT 1;",
                    "args": [_format_hrana_arg(lock_key)],
                },
            },
        ]
        results = turso_execute_batch(batch_reqs, timeout=8.0)
        if not results or len(results) < 4 or results[3].get("type") != "ok":
            return False
        rows = (((results[3] or {}).get("response") or {}).get("result") or {}).get("rows") or []
        return bool(rows and len(rows) > 0 and len(rows[0]) > 0 and rows[0][0].get("value") == owner_id)
    except Exception as e:
        logger.debug(f"Lock acquire note for {lock_key}: {e}")
        return False

def turso_release_lock(lock_key: str, owner_id: str) -> bool:
    """
    Releases the distributed lock only if owned by owner_id.
    """
    try:
        rows = turso_execute("DELETE FROM kv_mesh WHERE key = ? AND val = ?;", [lock_key, owner_id])
        return rows is not None
    except Exception as e:
        logger.debug(f"Lock release note for {lock_key}: {e}")
        return False

def turso_get_tri_sessions(uid: str) -> Optional[dict]:
    """Retrieves the complete Tri-Vault session profile (worker, sentinel, backup) for a user ID."""
    raw = turso_get(f"fleet:tri_sessions:{uid}")
    if isinstance(raw, dict):
        return raw
    elif isinstance(raw, str):
        try:
            return json.loads(raw)
        except Exception:
            pass
    return None

def turso_get_worker_session(uid: str) -> Optional[str]:
    """
    Gets primary Worker session with automatic failover to Backup session
    if Worker session is revoked or unavailable.
    Handles both nested {"sessions": {...}} and flat {"worker": ...} formats.
    """
    tri = turso_get_tri_sessions(uid)
    if tri and isinstance(tri, dict):
        sessions = tri.get("sessions") if isinstance(tri.get("sessions"), dict) else tri
        status = tri.get("status") if isinstance(tri.get("status"), dict) else {}
        if status.get("worker") != "revoked" and sessions.get("worker"):
            return sessions.get("worker")
        if sessions.get("backup"):
            logger.info(f"[Tri-Vault Failover] Worker unavailable for {uid}, promoting Backup session.")
            return sessions.get("backup")
        if sessions.get("worker"):
            return sessions.get("worker")
    return turso_get(f"fleet:session:{uid}") or turso_get(f"account:{uid}")

def turso_get_sentinel_session(uid: str) -> Optional[str]:
    """Gets dedicated Sentinel session for OTP / 777000 code interception."""
    tri = turso_get_tri_sessions(uid)
    if tri and isinstance(tri, dict):
        sessions = tri.get("sessions") if isinstance(tri.get("sessions"), dict) else tri
        return sessions.get("sentinel")
    return None

def turso_keys(pattern: str = "%") -> List[str]:
    """
    Lists keys from `kv_mesh` matching a pattern.
    Supports Redis-style '*' which is converted to SQL '%' wildcard.
    """
    sql_pattern = pattern.replace("*", "%")
    rows = turso_execute("SELECT key FROM kv_mesh WHERE key LIKE ? ORDER BY key ASC;", [sql_pattern])
    if rows:
        return [r[0].get("value") for r in rows if r and len(r) > 0 and r[0].get("value")]
    return []

def turso_mget(keys: List[str], chunk_size: int = 20, timeout: float = 18.0) -> Dict[str, Any]:
    """
    Batch-fetches multiple keys from `kv_mesh` concurrently in bounded chunks to prevent payload timeouts.
    """
    if not keys:
        return {}
    step = max(1, int(chunk_size))
    chunks = [keys[i:i + step] for i in range(0, len(keys), step)]

    def _fetch_chunk(chunk: List[str]) -> Dict[str, Any]:
        placeholders = ",".join(["?"] * len(chunk))
        rows = turso_execute(f"SELECT key, val FROM kv_mesh WHERE key IN ({placeholders});", chunk, timeout=timeout)
        out: Dict[str, Any] = {}
        if rows:
            for r in rows:
                if len(r) >= 2:
                    k = r[0].get("value")
                    v = _decode_stored_value(r[1].get("value"))
                    out[k] = v
        return out

    result: Dict[str, Any] = {}
    if len(chunks) <= 1:
        for chunk in chunks:
            result.update(_fetch_chunk(chunk))
        return result

    import concurrent.futures
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(4, len(chunks))) as ex:
        for part in ex.map(_fetch_chunk, chunks):
            if part:
                result.update(part)
    return result

def turso_mset(mapping: Dict[str, Any]) -> bool:
    """
    Batch-inserts multiple key-value pairs into `kv_mesh` in a single atomic HTTP roundtrip.
    """
    if not mapping:
        return True
    now_ts = int(time.time())
    requests = []
    for k, v in mapping.items():
        v_str = json.dumps(v) if not isinstance(v, str) else v
        requests.append({
            "type": "execute",
            "stmt": {
                "sql": "INSERT OR REPLACE INTO kv_mesh (key, val, updated_at) VALUES (?, ?, ?);",
                "args": [
                    {"type": "text", "value": str(k)},
                    {"type": "text", "value": str(v_str)},
                    {"type": "integer", "value": str(now_ts)}
                ]
            }
        })
    res = turso_execute_batch(requests)
    return res is not None

def turso_sadd(key: str, member: str) -> bool:
    """Adds a member to a set stored in kv_mesh as a JSON array."""
    cur = turso_get(key)
    cur_list = cur if isinstance(cur, list) else ([cur] if cur is not None else [])
    member_str = str(member)
    if member_str not in [str(x) for x in cur_list]:
        cur_list.append(member_str)
        return turso_set(key, cur_list)
    return True

def turso_srem(key: str, member: str) -> bool:
    """Removes a member from a set stored in kv_mesh as a JSON array."""
    cur = turso_get(key)
    if not cur:
        return True
    cur_list = cur if isinstance(cur, list) else [cur]
    member_str = str(member)
    filtered = [x for x in cur_list if str(x) != member_str]
    if len(filtered) != len(cur_list):
        return turso_set(key, filtered)
    return True

def turso_smembers(key: str) -> List[str]:
    """Retrieves all members of a set stored in kv_mesh as a JSON array."""
    cur = turso_get(key)
    if not cur:
        return []
    if isinstance(cur, list):
        return [str(x) for x in cur]
    return [str(cur)]

def turso_sismember(key: str, member: str) -> bool:
    """Checks if a member exists in a set stored in kv_mesh as a JSON array."""
    members = turso_smembers(key)
    return str(member) in members

# ==============================================================================
# 100% Drop-In Compatibility Aliases for Legacy Upstash Callers
# All calls to Upstash Redis automatically route through high-quota Turso Mesh
# ==============================================================================
upstash_get = turso_get
upstash_set = turso_set
upstash_del = turso_delete
upstash_delete = turso_delete
upstash_keys = turso_keys
upstash_mget = turso_mget
def get_2fa_password_candidates(acc: Optional[Dict[str, Any]] = None, extra: Optional[List[str]] = None) -> List[str]:
    """Builds ordered, deduplicated 2FA password candidates using immutable uid/phone first, then slot index."""
    cands: List[str] = []
    def _add(val: Any):
        if isinstance(val, str) and val.strip() and val.strip() not in cands:
            cands.append(val.strip())

    if isinstance(acc, dict):
        for k in ("password", "2fa_password", "twofa_password"):
            _add(acc.get(k))
    _add(os.getenv("FLEET_2FA_PASSWORD", ""))
    _add(os.getenv("FLEET_2FA_FALLBACK", ""))

    if isinstance(acc, dict):
        uid = str(acc.get("user_id") or acc.get("id") or "").strip()
        idx = acc.get("index")
        digits = "".join(ch for ch in str(acc.get("phone") or "") if ch.isdigit())
        lookup_keys = []
        if uid:
            lookup_keys.append(f"fleet:custom_2fa:uid:{uid}")
        if digits:
            lookup_keys.append(f"fleet:custom_2fa:{digits}")
        if idx:
            lookup_keys.append(f"fleet:custom_2fa:{idx}")
        if lookup_keys and TURSO_URL and TURSO_TOKEN:
            try:
                found = turso_mget(lookup_keys) or {}
                for lk in lookup_keys:
                    _add(found.get(lk))
            except Exception:
                for lk in lookup_keys:
                    try:
                        _add(turso_get(lk))
                    except Exception:
                        pass

    for ex in (extra or []):
        _add(ex)
    return cands


def resequence_fleet_accounts(
    accounts: List[Dict[str, Any]],
    sync_turso: bool = False,
    removed_uids: Optional[List[str]] = None,
) -> tuple[List[Dict[str, Any]], Dict[int, int]]:
    """
    Continuously re-indexes active accounts 1..N sorted by prior slot while strictly
    preserving every account's real identity and verified email fields (zero fake emails).
    When sync_turso=True, cascades new contiguous indices to account:{uid}, fleet:next_account_index,
    wallet registry slot numbers & slot aliases (preserving all wallets per Rule 12),
    2FA lookup keys, and health sets.
    """
    valid = [dict(a) for a in (accounts or []) if isinstance(a, dict)]
    valid.sort(key=lambda a: (int(a.get("index") or 9999), str(a.get("added_at") or ""), str(a.get("user_id") or "")))

    idx_remap: Dict[int, int] = {}
    reindexed: List[Dict[str, Any]] = []
    uid_to_new_idx: Dict[str, int] = {}
    for new_idx, acc in enumerate(valid, start=1):
        old_idx_raw = acc.get("index")
        try:
            old_idx = int(old_idx_raw) if old_idx_raw not in (None, "") else 0
        except (TypeError, ValueError):
            old_idx = 0
        if old_idx and old_idx != new_idx:
            idx_remap[old_idx] = new_idx
        acc["index"] = new_idx
        uid = str(acc.get("user_id") or acc.get("id") or "").strip()
        if uid:
            uid_to_new_idx[uid] = new_idx
        reindexed.append(acc)

    if sync_turso and TURSO_URL and TURSO_TOKEN:
        turso_set("fleet:accounts", reindexed)
        turso_set("fleet:live_state", {"accounts": reindexed, "timestamp": int(time.time()), "updated_by": "resequence"})
        turso_delete("fleet_accounts")
        turso_delete("fleet_live_state")
        max_idx = len(reindexed)
        turso_set("fleet:next_account_index", str(max_idx + 1))

        # Scrub any bare 1-3 digit slot indices from fleet:deleted_accounts so renumbered slots aren't blocked
        try:
            cur_del = turso_smembers("fleet:deleted_accounts") or []
            rem_set = {str(x).strip() for x in (removed_uids or []) if str(x).strip()}
            cleaned_del = [
                str(x).strip() for x in cur_del
                if str(x).strip() and not (str(x).strip().isdigit() and len(str(x).strip()) <= 3)
            ]
            for rx in rem_set:
                if rx not in cleaned_del and not (rx.isdigit() and len(rx) <= 3):
                    cleaned_del.append(rx)
            if cleaned_del != [str(x).strip() for x in cur_del]:
                turso_set("fleet:deleted_accounts", cleaned_del)
        except Exception:
            pass

        # Cascade continuous index updates across account:{uid} and Rule-12-safe wallet metadata in batched HTTP roundtrips
        remapped_new_idxs = set(idx_remap.values())
        acc_keys = [f"account:{str(a.get('user_id') or '').strip()}" for a in reindexed if str(a.get("user_id") or "").strip()]
        vault_uids = [
            str(a.get("user_id") or "").strip()
            for a in reindexed
            if str(a.get("user_id") or "").strip() and int(a["index"]) in remapped_new_idxs
        ]
        vault_keys = [f"fleet:wallets_vault:{u}" for u in vault_uids]

        def _chunked_mget(keys_list: List[str], chunk_sz: int = 50) -> Dict[str, Any]:
            out_m: Dict[str, Any] = {}
            for _ci in range(0, len(keys_list), chunk_sz):
                _part = keys_list[_ci:_ci + chunk_sz]
                if _part:
                    _res_m = turso_mget(_part) or {}
                    if isinstance(_res_m, dict):
                        out_m.update(_res_m)
            return out_m

        def _make_upsert(k_str: str, obj_val: Any, ts_now: int) -> dict:
            v_str = json.dumps(obj_val) if not isinstance(obj_val, str) else obj_val
            return {
                "type": "execute",
                "stmt": {
                    "sql": "INSERT OR REPLACE INTO kv_mesh (key, val, updated_at) VALUES (?, ?, ?);",
                    "args": [_format_hrana_arg(k_str), _format_hrana_arg(v_str), _format_hrana_arg(ts_now)],
                },
            }

        def _flush_upserts(stmts_list: List[dict], batch_sz: int = 25) -> None:
            for _bi in range(0, len(stmts_list), batch_sz):
                _b = stmts_list[_bi:_bi + batch_sz]
                if _b:
                    turso_execute_batch(_b)

        try:
            _now_ts_rs = int(time.time())
            fetched_map = _chunked_mget(acc_keys + vault_keys, chunk_sz=50)
            pending_upserts: List[dict] = []
            for acc in reindexed:
                uid = str(acc.get("user_id") or "").strip()
                new_idx = int(acc["index"])
                if not uid:
                    continue
                cur_a = fetched_map.get(f"account:{uid}")
                if isinstance(cur_a, str):
                    cur_a = _decode_stored_value(cur_a)
                if isinstance(cur_a, dict):
                    if cur_a.get("index") != new_idx:
                        cur_a["index"] = new_idx
                        pending_upserts.append(_make_upsert(f"account:{uid}", cur_a, _now_ts_rs))
                else:
                    pending_upserts.append(_make_upsert(f"account:{uid}", acc, _now_ts_rs))
                if new_idx in remapped_new_idxs:
                    v_obj = fetched_map.get(f"fleet:wallets_vault:{uid}")
                    if isinstance(v_obj, str):
                        v_obj = _decode_stored_value(v_obj)
                    if isinstance(v_obj, dict):
                        v_obj["account_index"] = new_idx
                        pending_upserts.append(_make_upsert(f"fleet:wallets_vault:{uid}", v_obj, _now_ts_rs))
                        pending_upserts.append(_make_upsert(f"fleet:wallets_vault:index_{new_idx}", v_obj, _now_ts_rs))
            _flush_upserts(pending_upserts, batch_sz=25)
        except Exception:
            pass

        # Prune stale index_N slot aliases > max_idx ONLY (NEVER touch permanent fleet:wallets_vault:{uid} per Rule 12)
        try:
            for vk in (turso_keys("fleet:wallets_vault:index_%") or []):
                suf = str(vk).rsplit("index_", 1)[-1]
                if suf.isdigit() and int(suf) > max_idx:
                    turso_delete(vk)
        except Exception:
            pass

        if idx_remap:
            # Update index field inside flat chain directories in a single batched fetch/write (never deleting any wallet records per Rule 12)
            try:
                _chain_keys = ["fleet:wallets:ton", "fleet:wallets:evm", "fleet:wallets:tron", "fleet:wallets:solana", "fleet:wallets:btc"]
                _chain_map = turso_mget(_chain_keys) or {}
                _chain_upserts: List[dict] = []
                _now_ts_ch = int(time.time())
                for chain_k in _chain_keys:
                    w_data = _chain_map.get(chain_k)
                    if isinstance(w_data, str):
                        w_data = _decode_stored_value(w_data)
                    changed = False
                    if isinstance(w_data, dict) and isinstance(w_data.get("accounts"), list):
                        for entry in w_data["accounts"]:
                            if isinstance(entry, dict):
                                e_uid = str(entry.get("user_id") or "").strip()
                                if e_uid in uid_to_new_idx and entry.get("index") != uid_to_new_idx[e_uid]:
                                    entry["index"] = uid_to_new_idx[e_uid]
                                    changed = True
                        if changed:
                            w_data["accounts"].sort(key=lambda x: int(x.get("index") or 9999))
                            _chain_upserts.append(_make_upsert(chain_k, w_data, _now_ts_ch))
                    elif isinstance(w_data, list):
                        for entry in w_data:
                            if isinstance(entry, dict):
                                e_uid = str(entry.get("user_id") or "").strip()
                                if e_uid in uid_to_new_idx and entry.get("index") != uid_to_new_idx[e_uid]:
                                    entry["index"] = uid_to_new_idx[e_uid]
                                    changed = True
                        if changed:
                            w_data.sort(key=lambda x: int(x.get("index") or 9999))
                            _chain_upserts.append(_make_upsert(chain_k, w_data, _now_ts_ch))
                _flush_upserts(_chain_upserts, batch_sz=25)
            except Exception:
                pass

        # Remap 2FA keys cleanly to active accounts & remove orphaned numeric slot keys > max_idx
        try:
            all_2fa_keys = turso_keys("fleet:custom_2fa:%") or []
            for k2 in all_2fa_keys:
                suf = k2.rsplit(":", 1)[-1]
                if suf.isdigit() and len(suf) <= 3 and int(suf) > max_idx:
                    turso_delete(k2)
        except Exception:
            pass

        # Always sanitize healthy/revoked session sets onto active UIDs + valid 1..max_idx indices
        active_uids = set(uid_to_new_idx.keys())
        for h_key in ("fleet:healthy_sessions", "fleet:revoked_sessions"):
            set_h_key = f"set:{h_key}"
            try:
                raw_h = turso_smembers(h_key) or []
                raw_get_h = turso_get(h_key)
                raw_set_h = turso_smembers(set_h_key) or []
                raw_get_set_h = turso_get(set_h_key)
                merged_raw = []
                for src in (raw_h, raw_get_h, raw_set_h, raw_get_set_h):
                    if isinstance(src, list):
                        merged_raw.extend(src)
                    elif src is not None and src != "":
                        merged_raw.append(src)
                members = list(dict.fromkeys(str(x).strip() for x in merged_raw if str(x).strip()))
                remapped: List[str] = []
                for m in members:
                    ms = str(m).strip()
                    if not ms:
                        continue
                    if ms.isdigit() and len(ms) <= 3:
                        oi = int(ms)
                        if oi in idx_remap:
                            remapped.append(str(idx_remap[oi]))
                        elif 1 <= oi <= max_idx:
                            remapped.append(ms)
                    elif ms in active_uids:
                        remapped.append(ms)
                deduped = list(dict.fromkeys(remapped))
                if deduped != [str(x).strip() for x in raw_h]:
                    turso_set(h_key, deduped)
                set_cur = [str(x).strip() for x in (raw_set_h if isinstance(raw_set_h, list) else [])]
                if deduped != set_cur:
                    turso_set(set_h_key, deduped)
            except Exception:
                pass

    return reindexed, idx_remap


upstash_mset = turso_mset
upstash_sadd = turso_sadd
upstash_srem = turso_srem
upstash_smembers = turso_smembers
upstash_sismember = turso_sismember
get_upstash = turso_get
set_upstash = turso_set
sync_upstash_key = turso_set

# Async support if aiohttp is available
try:
    import aiohttp

    async def _get_or_create_session(session: Optional[aiohttp.ClientSession] = None):
        class _SessionCtx:
            def __init__(self, s):
                self._provided = s is not None
                self._s = s
            async def __aenter__(self):
                if self._provided:
                    return self._s
                self._s = aiohttp.ClientSession()
                return self._s
            async def __aexit__(self, exc_type, exc_val, exc_tb):
                if not self._provided and self._s:
                    await self._s.close()
        return _SessionCtx(session)

    async def async_turso_get(key: str, default: Any = None, session: Optional[aiohttp.ClientSession] = None) -> Any:
        if not TURSO_URL or not TURSO_TOKEN:
            return default
        http_url = TURSO_URL.replace("libsql://", "https://").rstrip("/") + "/v2/pipeline"
        payload = {
            "requests": [
                {
                    "type": "execute",
                    "stmt": {
                        "sql": "SELECT val FROM kv_mesh WHERE key = ? LIMIT 1;",
                        "args": [{"type": "text", "value": key}]
                    }
                }
            ]
        }
        try:
            async with await _get_or_create_session(session) as s:
                async with s.post(
                    http_url,
                    json=payload,
                    headers={"Authorization": f"Bearer {TURSO_TOKEN}", "Content-Type": "application/json"},
                    timeout=aiohttp.ClientTimeout(total=5)
                ) as resp:
                    if resp.status == 200:
                        data = await resp.json()
                        results = data.get("results", [])
                        if results and results[0].get("type") == "ok":
                            rows = (((results[0] or {}).get("response") or {}).get("result") or {}).get("rows") or []
                            if rows and len(rows) > 0 and len(rows[0]) > 0:
                                return _decode_stored_value(rows[0][0].get("value"))
        except Exception as e:
            logger.debug(f"async_turso_get error: {e}")
        return default

    async def async_turso_set(key: str, value: Any, ttl: Optional[int] = None, session: Optional[aiohttp.ClientSession] = None) -> bool:
        if not TURSO_URL or not TURSO_TOKEN:
            return False
        if value is None:
            return await async_turso_delete(key, session=session)
        http_url = TURSO_URL.replace("libsql://", "https://").rstrip("/") + "/v2/pipeline"
        val_str = json.dumps(value) if not isinstance(value, str) else value
        now_ts = int(time.time())
        payload = {
            "requests": [
                {
                    "type": "execute",
                    "stmt": {
                        "sql": "INSERT OR REPLACE INTO kv_mesh (key, val, updated_at) VALUES (?, ?, ?);",
                        "args": [
                            {"type": "text", "value": key},
                            {"type": "text", "value": val_str},
                            {"type": "integer", "value": str(now_ts)}
                        ]
                    }
                }
            ]
        }
        try:
            async with await _get_or_create_session(session) as s:
                async with s.post(
                    http_url,
                    json=payload,
                    headers={"Authorization": f"Bearer {TURSO_TOKEN}", "Content-Type": "application/json"},
                    timeout=aiohttp.ClientTimeout(total=5)
                ) as resp:
                    return resp.status == 200
        except Exception as e:
            logger.debug(f"async_turso_set error: {e}")
            return False

    async def async_turso_delete(key: str, session: Optional[aiohttp.ClientSession] = None) -> bool:
        if not TURSO_URL or not TURSO_TOKEN:
            return False
        http_url = TURSO_URL.replace("libsql://", "https://").rstrip("/") + "/v2/pipeline"
        payload = {
            "requests": [
                {
                    "type": "execute",
                    "stmt": {
                        "sql": "DELETE FROM kv_mesh WHERE key = ?;",
                        "args": [{"type": "text", "value": key}]
                    }
                }
            ]
        }
        try:
            async with await _get_or_create_session(session) as s:
                async with s.post(
                    http_url,
                    json=payload,
                    headers={"Authorization": f"Bearer {TURSO_TOKEN}", "Content-Type": "application/json"},
                    timeout=aiohttp.ClientTimeout(total=5)
                ) as resp:
                    return resp.status == 200
        except Exception as e:
            logger.debug(f"async_turso_delete error: {e}")
            return False

    async def async_turso_keys(pattern: str = "%", session: Optional[aiohttp.ClientSession] = None) -> List[str]:
        if not TURSO_URL or not TURSO_TOKEN:
            return []
        sql_pattern = pattern.replace("*", "%")
        http_url = TURSO_URL.replace("libsql://", "https://").rstrip("/") + "/v2/pipeline"
        payload = {
            "requests": [
                {
                    "type": "execute",
                    "stmt": {
                        "sql": "SELECT key FROM kv_mesh WHERE key LIKE ? ORDER BY key ASC;",
                        "args": [{"type": "text", "value": sql_pattern}]
                    }
                }
            ]
        }
        try:
            async with await _get_or_create_session(session) as s:
                async with s.post(
                    http_url,
                    json=payload,
                    headers={"Authorization": f"Bearer {TURSO_TOKEN}", "Content-Type": "application/json"},
                    timeout=aiohttp.ClientTimeout(total=6)
                ) as resp:
                    if resp.status == 200:
                        data = await resp.json()
                        rows = ((((data.get("results") or [{}])[0] or {}).get("response") or {}).get("result") or {}).get("rows") or []
                        return [r[0].get("value") for r in rows if r and r[0].get("value")]
        except Exception as e:
            logger.debug(f"async_turso_keys error: {e}")
        return []

    async def async_turso_mget(
        keys: List[str],
        session: Optional[aiohttp.ClientSession] = None,
        chunk_size: int = 20,
        timeout: float = 18.0,
    ) -> Dict[str, Any]:
        if not keys or not TURSO_URL or not TURSO_TOKEN:
            return {}
        import asyncio
        http_url = TURSO_URL.replace("libsql://", "https://").rstrip("/") + "/v2/pipeline"
        res: Dict[str, Any] = {}
        step = max(1, int(chunk_size))
        chunks = [keys[i:i + step] for i in range(0, len(keys), step)]
        try:
            async with await _get_or_create_session(session) as s:
                async def _fetch_chunk(chunk: List[str]) -> Dict[str, Any]:
                    placeholders = ",".join(["?"] * len(chunk))
                    payload = {
                        "requests": [
                            {
                                "type": "execute",
                                "stmt": {
                                    "sql": f"SELECT key, val FROM kv_mesh WHERE key IN ({placeholders});",
                                    "args": [{"type": "text", "value": str(k)} for k in chunk]
                                }
                            }
                        ]
                    }
                    out: Dict[str, Any] = {}
                    async with s.post(
                        http_url,
                        json=payload,
                        headers={"Authorization": f"Bearer {TURSO_TOKEN}", "Content-Type": "application/json"},
                        timeout=aiohttp.ClientTimeout(total=timeout)
                    ) as resp:
                        if resp.status == 200:
                            data = await resp.json()
                            rows = ((((data.get("results") or [{}])[0] or {}).get("response") or {}).get("result") or {}).get("rows") or []
                            for r in rows:
                                if len(r) >= 2:
                                    k = r[0].get("value")
                                    v = _decode_stored_value(r[1].get("value"))
                                    out[k] = v
                    return out

                parts = await asyncio.gather(*[_fetch_chunk(c) for c in chunks], return_exceptions=True)
                for part in parts:
                    if isinstance(part, dict):
                        res.update(part)
        except Exception as e:
            logger.debug(f"async_turso_mget error: {e}")
        return res

    async def async_turso_sadd(key: str, member: str, session: Optional[aiohttp.ClientSession] = None) -> bool:
        cur = await async_turso_get(key, session=session)
        cur_list = cur if isinstance(cur, list) else ([cur] if cur is not None else [])
        member_str = str(member)
        if member_str not in [str(x) for x in cur_list]:
            cur_list.append(member_str)
            return await async_turso_set(key, cur_list, session=session)
        return True

    async def async_turso_srem(key: str, member: str, session: Optional[aiohttp.ClientSession] = None) -> bool:
        cur = await async_turso_get(key, session=session)
        if not cur:
            return True
        cur_list = cur if isinstance(cur, list) else [cur]
        member_str = str(member)
        filtered = [x for x in cur_list if str(x) != member_str]
        if len(filtered) != len(cur_list):
            return await async_turso_set(key, filtered, session=session)
        return True

    async def async_turso_smembers(key: str, session: Optional[aiohttp.ClientSession] = None) -> List[str]:
        cur = await async_turso_get(key, session=session)
        if not cur:
            return []
        if isinstance(cur, list):
            return [str(x) for x in cur]
        return [str(cur)]

    async def async_turso_sismember(key: str, member: str, session: Optional[aiohttp.ClientSession] = None) -> bool:
        members = await async_turso_smembers(key, session=session)
        return str(member) in members

    async def async_turso_get_tri_sessions(uid: str, session: Optional[aiohttp.ClientSession] = None) -> Optional[dict]:
        """Asynchronously retrieves Tri-Vault session bundle from Turso LibSQL."""
        raw = await async_turso_get(f"fleet:tri_sessions:{uid}", session=session)
        if isinstance(raw, dict):
            return raw
        elif isinstance(raw, str):
            try:
                return json.loads(raw)
            except Exception:
                pass
        return None

    async def async_turso_get_worker_session(uid: str, session: Optional[aiohttp.ClientSession] = None) -> Optional[str]:
        """Asynchronously retrieves primary Worker session with automatic failover to Backup."""
        tri = await async_turso_get_tri_sessions(uid, session=session)
        if tri and isinstance(tri, dict):
            sessions = tri.get("sessions") if isinstance(tri.get("sessions"), dict) else tri
            status = tri.get("status") if isinstance(tri.get("status"), dict) else {}
            if status.get("worker") != "revoked" and sessions.get("worker"):
                return sessions.get("worker")
            if sessions.get("backup"):
                logger.info(f"[Tri-Vault Failover] Worker unavailable for {uid}, promoting Backup session.")
                return sessions.get("backup")
            if sessions.get("worker"):
                return sessions.get("worker")
        return (await async_turso_get(f"fleet:session:{uid}", session=session)) or (await async_turso_get(f"account:{uid}", session=session))

    async def async_turso_get_sentinel_session(uid: str, session: Optional[aiohttp.ClientSession] = None) -> Optional[str]:
        """Asynchronously retrieves dedicated Sentinel session for OTP interception."""
        tri = await async_turso_get_tri_sessions(uid, session=session)
        if tri and isinstance(tri, dict):
            sessions = tri.get("sessions") if isinstance(tri.get("sessions"), dict) else tri
            return sessions.get("sentinel")
        return None

    # Backward compatibility aliases
    async_upstash_get = async_turso_get
    async_upstash_set = async_turso_set
    async_upstash_delete = async_turso_delete
    async_upstash_keys = async_turso_keys
    async_upstash_mget = async_turso_mget
    async_upstash_sadd = async_turso_sadd
    async_upstash_srem = async_turso_srem
    async_upstash_smembers = async_turso_smembers
    async_upstash_sismember = async_turso_sismember
except ImportError:
    pass
