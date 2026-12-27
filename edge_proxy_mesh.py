#!/usr/bin/env python3
"""
edge_proxy_mesh.py
=============================================================================
Universal Distributed Edge Mesh Proxy Client for AAA AUTO Fleet.
Routes outgoing bot API requests through the 5 Cloudflare Worker edge nodes,
dispersing traffic globally across Cloudflare's anycast residential/edge IP pool.
Prevents multiple IP bans, datacenter ASN blocking, and concurrent request stampedes.
=============================================================================
"""

import os
import json
import time
import random
import asyncio
import datetime
import threading
import urllib.parse
import requests
from typing import Dict, Any, Optional, Tuple, List

# 4 Dedicated Data-Plane Cloudflare Workers (Node 4 `agorameet` is strictly isolated for Control Plane webhooks & dashboards)
CF_EDGE_PROXIES = [
    "https://restore-agy.aaa-bot.workers.dev/api/fleet-proxy",
    "https://restore-agy.aaaai2.workers.dev/api/fleet-proxy",
    "https://restore-agy.aaa222.workers.dev/api/fleet-proxy",
    "https://restore-agy.aaaai.workers.dev/api/fleet-proxy",
]

OVERFLOW_EDGE_PROXIES = [
    "https://znbbaozpevurvbfkxakz.supabase.co/functions/v1/fleet-proxy",
]

# Per-node 429 / error-1027 cooldown map (30m cooldown prevents re-hammering exhausted 100k/day CF workers
# every few minutes) so traffic fails over cleanly to Supabase Edge & Deno Deploy `fleet-proxy`.
_EDGE_COOLDOWN_UNTIL: Dict[str, float] = {}
_EDGE_COOLDOWN_SEC = 1800.0
_EDGE_HOST_COOLDOWN_UNTIL: Dict[Tuple[str, str], float] = {}
_EDGE_HOST_COOLDOWN_SEC = 600.0
EDGE_SOFT_SPILLOVER_RATIO = float(os.getenv("EDGE_SOFT_SPILLOVER_RATIO", "0.75") or 0.75)
_DENO_OVERFLOW_CACHE: Dict[str, Any] = {"ts": 0.0, "urls": []}

_EDGE_QUOTA_LOCK = threading.Lock()
_EDGE_QUOTA_STATE: Dict[str, Any] = {
    "day": "",
    "counts": {},
    "pending": {},
    "host_counts": {},
    "host_pending": {},
    "last_sync_ts": 0.0,
    "cooldown_dirty": False,
    "syncing": False,
}


def _extract_host(raw_url: str) -> str:
    """Extracts lowercase hostname from a URL safely."""
    try:
        return (urllib.parse.urlparse(str(raw_url or "")).hostname or "").lower()
    except Exception:
        return ""


def _normalize_proxy_url(raw_url: str) -> str:
    """Normalizes a worker base URL or endpoint URL into `/api/fleet-proxy`."""
    u = str(raw_url or "").strip().rstrip("/")
    if not u.startswith("https://"):
        return ""
    if u.endswith("/api/fleet-proxy") or "/functions/v1/fleet-proxy" in u:
        return u
    if u.endswith("/api"):
        return f"{u}/fleet-proxy"
    return f"{u}/api/fleet-proxy"


def get_cf_data_plane_proxies() -> List[str]:
    """Returns active Data-Plane CF Workers including dynamic CF_WORKER_URL_6..20, excluding control plane."""
    out: List[str] = []
    raw_list: List[str] = list(CF_EDGE_PROXIES)
    for idx in range(6, 21):
        val = (os.getenv(f"CF_WORKER_URL_{idx}") or "").strip()
        if val:
            raw_list.append(val)
    for val in (os.getenv("EXTRA_CF_EDGE_PROXIES") or "").split(","):
        if val.strip():
            raw_list.append(val.strip())
    for cand in raw_list:
        norm = _normalize_proxy_url(cand)
        if not norm or "agorameet." in norm.lower():
            continue
        if norm not in out:
            out.append(norm)
    return out


def _provider_family(url: str) -> str:
    """Classifies proxy URL by underlying cloud/ASN provider."""
    host = _extract_host(url)
    if host.endswith("workers.dev") or "workers.dev" in host:
        return "cloudflare"
    if host.endswith("deno.net") or host.endswith("deno.dev"):
        return "deno"
    if host.endswith("supabase.co"):
        return "supabase"
    if host.endswith("vercel.app") or "vercel.app" in host:
        return "vercel"
    return "other"


def _provider_daily_budget(url: str) -> int:
    """Returns conservative daily soft request budget to avoid exhausting any single free tier."""
    fam = _provider_family(url)
    if fam == "cloudflare":
        return max(100, int(os.getenv("CF_DAILY_SOFT_BUDGET", "65000") or 65000))
    if fam == "deno":
        return max(100, int(os.getenv("DENO_DAILY_SOFT_BUDGET", "22000") or 22000))
    if fam == "supabase":
        return max(100, int(os.getenv("SUPABASE_DAILY_SOFT_BUDGET", "11000") or 11000))
    if fam == "vercel":
        return max(100, int(os.getenv("VERCEL_DAILY_SOFT_BUDGET", "2400") or 2400))
    return max(100, int(os.getenv("OTHER_EDGE_DAILY_SOFT_BUDGET", "20000") or 20000))


def _utc_day_str() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")


def _sync_edge_quota_turso(force: bool = False) -> None:
    """Batched 60s read/flush of per-node daily quota counts and 429 cooldowns to Turso LibSQL."""
    if os.getenv("EDGE_QUOTA_TURSO_SYNC", "1").strip() in ("0", "false", "no"):
        return
    now_ts = time.time()
    day = _utc_day_str()
    with _EDGE_QUOTA_LOCK:
        if _EDGE_QUOTA_STATE["day"] != day:
            _EDGE_QUOTA_STATE["day"] = day
            _EDGE_QUOTA_STATE["counts"] = {}
            _EDGE_QUOTA_STATE["pending"] = {}
            _EDGE_QUOTA_STATE["host_counts"] = {}
            _EDGE_QUOTA_STATE["host_pending"] = {}
            _EDGE_QUOTA_STATE["last_sync_ts"] = 0.0
        if _EDGE_QUOTA_STATE["syncing"]:
            return
        dirty = bool(_EDGE_QUOTA_STATE["pending"]) or bool(_EDGE_QUOTA_STATE["host_pending"]) or bool(_EDGE_QUOTA_STATE["cooldown_dirty"])
        if not force and (now_ts - float(_EDGE_QUOTA_STATE["last_sync_ts"] or 0.0)) < 60.0:
            return
        if not force and not dirty and float(_EDGE_QUOTA_STATE["last_sync_ts"] or 0.0) > 0.0 and (now_ts - float(_EDGE_QUOTA_STATE["last_sync_ts"])) < 60.0:
            return
        _EDGE_QUOTA_STATE["syncing"] = True
        pending_snap = dict(_EDGE_QUOTA_STATE["pending"])
        host_pending_snap = dict(_EDGE_QUOTA_STATE["host_pending"])
        cd_dirty = bool(_EDGE_QUOTA_STATE["cooldown_dirty"])
        local_cd = dict(_EDGE_COOLDOWN_UNTIL)

    try:
        from turso_mesh import turso_get, turso_set
        q_key = f"fleet:edge_quota:{day}"
        remote_counts: Dict[str, int] = {}
        try:
            raw_q = turso_get(q_key)
            if raw_q:
                parsed_q = json.loads(raw_q) if isinstance(raw_q, str) else raw_q
                if isinstance(parsed_q, dict):
                    remote_counts = {str(k): int(v or 0) for k, v in parsed_q.items() if isinstance(k, str)}
        except Exception:
            pass

        merged_counts = dict(remote_counts)
        for u, delta in pending_snap.items():
            merged_counts[u] = int(merged_counts.get(u, 0) or 0) + int(delta or 0)
        if pending_snap:
            try:
                turso_set(q_key, merged_counts)
            except Exception:
                pass

        remote_cd: Dict[str, float] = {}
        raw_cd_len = 0
        try:
            raw_cd = turso_get("fleet:edge_cooldowns")
            if raw_cd:
                parsed_cd = json.loads(raw_cd) if isinstance(raw_cd, str) else raw_cd
                if isinstance(parsed_cd, dict):
                    raw_cd_len = len(parsed_cd)
                    remote_cd = {str(k): float(v or 0.0) for k, v in parsed_cd.items() if float(v or 0.0) > now_ts}
        except Exception:
            pass
        for u, exp in local_cd.items():
            if float(exp or 0.0) > now_ts:
                remote_cd[u] = max(float(remote_cd.get(u, 0.0) or 0.0), float(exp))
        if cd_dirty or len(remote_cd) != raw_cd_len:
            try:
                turso_set("fleet:edge_cooldowns", remote_cd)
            except Exception:
                pass

        h_key = f"fleet:edge_hosts:{day}"
        merged_hosts: Dict[str, int] = {}
        if host_pending_snap:
            try:
                raw_h = turso_get(h_key)
                if raw_h:
                    parsed_h = json.loads(raw_h) if isinstance(raw_h, str) else raw_h
                    if isinstance(parsed_h, dict):
                        merged_hosts = {str(k): int(v or 0) for k, v in parsed_h.items() if isinstance(k, str)}
            except Exception:
                pass
            for h, delta in host_pending_snap.items():
                merged_hosts[h] = int(merged_hosts.get(h, 0) or 0) + int(delta or 0)
            try:
                turso_set(h_key, merged_hosts)
            except Exception:
                pass

        with _EDGE_QUOTA_LOCK:
            if _EDGE_QUOTA_STATE["day"] == day:
                for u, synced_d in pending_snap.items():
                    cur_p = int(_EDGE_QUOTA_STATE["pending"].get(u, 0) or 0)
                    rem = max(0, cur_p - int(synced_d or 0))
                    if rem:
                        _EDGE_QUOTA_STATE["pending"][u] = rem
                    else:
                        _EDGE_QUOTA_STATE["pending"].pop(u, None)
                for u, mc in merged_counts.items():
                    unflushed = int(_EDGE_QUOTA_STATE["pending"].get(u, 0) or 0)
                    _EDGE_QUOTA_STATE["counts"][u] = max(int(_EDGE_QUOTA_STATE["counts"].get(u, 0) or 0), mc + unflushed)
                for h, synced_hd in host_pending_snap.items():
                    cur_hp = int(_EDGE_QUOTA_STATE["host_pending"].get(h, 0) or 0)
                    rem_h = max(0, cur_hp - int(synced_hd or 0))
                    if rem_h:
                        _EDGE_QUOTA_STATE["host_pending"][h] = rem_h
                    else:
                        _EDGE_QUOTA_STATE["host_pending"].pop(h, None)
                for h, mhc in merged_hosts.items():
                    unflushed_h = int(_EDGE_QUOTA_STATE["host_pending"].get(h, 0) or 0)
                    _EDGE_QUOTA_STATE["host_counts"][h] = max(int(_EDGE_QUOTA_STATE["host_counts"].get(h, 0) or 0), mhc + unflushed_h)
            for u, exp in remote_cd.items():
                if exp > float(_EDGE_COOLDOWN_UNTIL.get(u) or 0.0):
                    _EDGE_COOLDOWN_UNTIL[u] = exp
            _EDGE_QUOTA_STATE["cooldown_dirty"] = False
            _EDGE_QUOTA_STATE["last_sync_ts"] = time.time()
    except Exception:
        with _EDGE_QUOTA_LOCK:
            _EDGE_QUOTA_STATE["last_sync_ts"] = time.time()
    finally:
        with _EDGE_QUOTA_LOCK:
            _EDGE_QUOTA_STATE["syncing"] = False


def _maybe_schedule_turso_sync() -> None:
    """Triggers non-blocking background Turso sync when >= 60s elapsed."""
    now_ts = time.time()
    day = _utc_day_str()
    with _EDGE_QUOTA_LOCK:
        if _EDGE_QUOTA_STATE["day"] != day:
            _EDGE_QUOTA_STATE["day"] = day
            _EDGE_QUOTA_STATE["counts"] = {}
            _EDGE_QUOTA_STATE["pending"] = {}
            _EDGE_QUOTA_STATE["host_counts"] = {}
            _EDGE_QUOTA_STATE["host_pending"] = {}
            _EDGE_QUOTA_STATE["last_sync_ts"] = 0.0
        if _EDGE_QUOTA_STATE["syncing"] or (now_ts - float(_EDGE_QUOTA_STATE["last_sync_ts"] or 0.0)) < 60.0:
            return
    try:
        t = threading.Thread(target=_sync_edge_quota_turso, kwargs={"force": False}, daemon=True)
        t.start()
    except Exception:
        pass


def _record_edge_request(url: str, weight: int = 1, target_host: str = "") -> None:
    """Records dispatched proxy requests & target hosts locally and batches flushes to Turso every 60s."""
    u = str(url or "").strip()
    if not u:
        return
    h = str(target_host or "").strip().lower()
    day = _utc_day_str()
    inc = max(1, int(weight or 1))
    with _EDGE_QUOTA_LOCK:
        if _EDGE_QUOTA_STATE["day"] != day:
            _EDGE_QUOTA_STATE["day"] = day
            _EDGE_QUOTA_STATE["counts"] = {}
            _EDGE_QUOTA_STATE["pending"] = {}
            _EDGE_QUOTA_STATE["host_counts"] = {}
            _EDGE_QUOTA_STATE["host_pending"] = {}
            _EDGE_QUOTA_STATE["last_sync_ts"] = 0.0
        _EDGE_QUOTA_STATE["counts"][u] = int(_EDGE_QUOTA_STATE["counts"].get(u, 0) or 0) + inc
        _EDGE_QUOTA_STATE["pending"][u] = int(_EDGE_QUOTA_STATE["pending"].get(u, 0) or 0) + inc
        if h:
            _EDGE_QUOTA_STATE["host_counts"][h] = int(_EDGE_QUOTA_STATE["host_counts"].get(h, 0) or 0) + inc
            _EDGE_QUOTA_STATE["host_pending"][h] = int(_EDGE_QUOTA_STATE["host_pending"].get(h, 0) or 0) + inc
    _maybe_schedule_turso_sync()


def _get_edge_utilization(url: str) -> float:
    """Returns today's utilization ratio (used / daily_soft_budget) for a proxy URL."""
    day = _utc_day_str()
    with _EDGE_QUOTA_LOCK:
        if _EDGE_QUOTA_STATE["day"] != day:
            used = 0
        else:
            used = int(_EDGE_QUOTA_STATE["counts"].get(url, 0) or 0)
    return float(used) / float(_provider_daily_budget(url))


def _discover_deno_overflow_proxies() -> list[str]:
    """Discovers Deno Deploy endpoints only when `/api/fleet-proxy` is actually live on them."""
    now_ts = time.time()
    if (now_ts - float(_DENO_OVERFLOW_CACHE.get("ts") or 0.0)) < 300.0:
        return list(_DENO_OVERFLOW_CACHE.get("urls") or [])
    discovered: list[str] = []
    probe_pairs = [
        ("DENO_DEPLOY_URL_1", "https://my-agy-fleet-deno.aaa222.deno.net"),
        ("DENO_DEPLOY_URL_2", "https://my-agy-fleet-deno2.aaasupporta.deno.net"),
    ]
    for i in range(3, 11):
        val = (os.getenv(f"DENO_DEPLOY_URL_{i}") or "").strip()
        if val:
            probe_pairs.append((f"DENO_DEPLOY_URL_{i}", val))
    for env_k, default_u in probe_pairs:
        base = (os.getenv(env_k) or default_u).strip().rstrip("/")
        if not base.startswith("https://"):
            continue
        try:
            r = requests.get(base, timeout=3.0)
            if r.status_code == 200:
                body = r.json()
                eps = (body.get("endpoints") or {}) if isinstance(body, dict) else {}
                if "fleet_proxy" in eps or "fleet_proxy_sequence" in eps:
                    ep = f"{base}/api/fleet-proxy"
                    if ep not in discovered:
                        discovered.append(ep)
        except Exception:
            pass
    _DENO_OVERFLOW_CACHE["ts"] = now_ts
    _DENO_OVERFLOW_CACHE["urls"] = discovered
    return list(discovered)


def _is_edge_cooled_down(url: str, now_ts: Optional[float] = None) -> bool:
    t = now_ts if now_ts is not None else time.time()
    return float(_EDGE_COOLDOWN_UNTIL.get(url) or 0.0) > t


def _mark_edge_cooled_down(url: str, duration_sec: float = _EDGE_COOLDOWN_SEC) -> None:
    _EDGE_COOLDOWN_UNTIL[url] = time.time() + max(30.0, float(duration_sec or _EDGE_COOLDOWN_SEC))
    with _EDGE_QUOTA_LOCK:
        _EDGE_QUOTA_STATE["cooldown_dirty"] = True


def _is_edge_host_cooled_down(url: str, target_host: Optional[str], now_ts: Optional[float] = None) -> bool:
    if not target_host:
        return False
    t = now_ts if now_ts is not None else time.time()
    return float(_EDGE_HOST_COOLDOWN_UNTIL.get((url, target_host.lower())) or 0.0) > t


def _mark_edge_host_cooled_down(url: str, target_host: str, duration_sec: float = _EDGE_HOST_COOLDOWN_SEC) -> None:
    if not url or not target_host:
        return
    _EDGE_HOST_COOLDOWN_UNTIL[(url, target_host.lower())] = time.time() + max(30.0, float(duration_sec or _EDGE_HOST_COOLDOWN_SEC))


def get_overflow_edge_proxies():
    """Returns configured non-CF overflow edge proxies (Supabase Edge + Vercel + live Deno Deploy + EXTRA_EDGE_PROXIES)."""
    extra = [u.strip() for u in os.getenv("EXTRA_EDGE_PROXIES", "").split(",") if u.strip().startswith("https://")]
    out = list(OVERFLOW_EDGE_PROXIES)
    if os.getenv("VERCEL_PROXY_DISABLED", "0").strip() != "1":
        vercel_u = _normalize_proxy_url(
            os.getenv("VERCEL_PROXY_URL") or "https://aaa-fleet-proxy.vercel.app/api/fleet-proxy"
        )
        if vercel_u and vercel_u not in out:
            out.append(vercel_u)
    for du in _discover_deno_overflow_proxies():
        if du not in out:
            out.append(du)
    for u in extra:
        norm = _normalize_proxy_url(u) if not u.endswith("/fleet-proxy") else u
        if norm and "agorameet." not in norm.lower() and norm not in out:
            out.append(norm)
    return out


def _build_weighted_proxy_ring(cf_nodes: List[str], overflow_nodes: List[str]) -> List[str]:
    """Builds a deterministic multi-ASN Smooth Weighted Round-Robin ring (CF:8, Deno:2, Supabase:1, Vercel:1, Other:2)."""
    unique: List[str] = []
    for u in list(cf_nodes or []) + list(overflow_nodes or []):
        if u and u not in unique and "agorameet." not in u.lower():
            unique.append(u)
    if not unique:
        return list(CF_EDGE_PROXIES)

    weights: Dict[str, int] = {}
    for u in unique:
        fam = _provider_family(u)
        if fam == "cloudflare":
            weights[u] = 8
        elif fam == "deno":
            weights[u] = 2
        elif fam == "supabase":
            weights[u] = 1
        elif fam == "vercel":
            # Keep Vercel strictly in overflow/failover pool (`weight=0`) to preserve 100k/mo Hobby allowance
            weights[u] = 0
        else:
            weights[u] = 2

    total_w = sum(weights.values())
    if total_w <= 0:
        return list(unique)
    cur: Dict[str, int] = {u: 0 for u in unique}
    ring: List[str] = []
    for _ in range(total_w):
        for u in unique:
            cur[u] += weights[u]
        best = max(unique, key=lambda n: (cur[n], -unique.index(n)))
        cur[best] -= total_w
        ring.append(best)
    return ring


def get_edge_candidates(account_index: int = 1, max_cf: int = 1, target_host: Optional[str] = None) -> list[str]:
    """Returns sticky multi-ASN proxy followed by least-utilized cross-ASN failover and graceful overflow."""
    _maybe_schedule_turso_sync()
    now_ts = time.time()
    cf_nodes = get_cf_data_plane_proxies()
    overflow_nodes = get_overflow_edge_proxies()
    ring = _build_weighted_proxy_ring(cf_nodes, overflow_nodes)

    unique_nodes: List[str] = []
    for u in cf_nodes + overflow_nodes:
        if u and u not in unique_nodes:
            unique_nodes.append(u)
    if not unique_nodes:
        unique_nodes = list(CF_EDGE_PROXIES)

    primary = ring[(max(1, int(account_index or 1)) - 1) % len(ring)]
    primary_fam = _provider_family(primary)
    node_pos = {u: idx for idx, u in enumerate(unique_nodes)}
    primary_util = _get_edge_utilization(primary)
    primary_hot = (
        primary_util >= EDGE_SOFT_SPILLOVER_RATIO
        and any(
            (_get_edge_utilization(u) < primary_util - 0.15)
            and not _is_edge_cooled_down(u, now_ts)
            and not _is_edge_host_cooled_down(u, target_host, now_ts)
            for u in unique_nodes
            if u != primary
        )
    )

    candidates: List[str] = []
    if (
        not primary_hot
        and not _is_edge_cooled_down(primary, now_ts)
        and not _is_edge_host_cooled_down(primary, target_host, now_ts)
        and primary_util < 1.0
    ):
        candidates.append(primary)

    healthy_under = [
        u for u in unique_nodes
        if u not in candidates
        and not _is_edge_cooled_down(u, now_ts)
        and not _is_edge_host_cooled_down(u, target_host, now_ts)
        and _get_edge_utilization(u) < 1.0
    ]
    if primary_hot:
        healthy_under.sort(key=lambda u: (_get_edge_utilization(u), 0 if _provider_family(u) != primary_fam else 1, node_pos[u]))
    else:
        healthy_under.sort(key=lambda u: (0 if _provider_family(u) != primary_fam else 1, _get_edge_utilization(u), node_pos[u]))
    candidates.extend(healthy_under)

    over_budget_warm = [
        u for u in unique_nodes
        if u not in candidates
        and not _is_edge_cooled_down(u, now_ts)
        and not _is_edge_host_cooled_down(u, target_host, now_ts)
    ]
    over_budget_warm.sort(key=lambda u: (_get_edge_utilization(u), 0 if _provider_family(u) != primary_fam else 1, node_pos[u]))
    candidates.extend(over_budget_warm)

    cooled_tail = [u for u in unique_nodes if u not in candidates]
    candidates.extend(cooled_tail)
    return candidates or [primary]


def get_node_for_account(account_index: int = 1) -> str:
    """Returns the sticky multi-ASN edge proxy node URL for the given account index."""
    return get_edge_candidates(account_index)[0]


def get_edge_quota_report() -> Dict[str, Any]:
    """Returns per-node today's usage, soft daily budget, utilization percentage, and cooldown status."""
    now_ts = time.time()
    day = _utc_day_str()
    cf_nodes = get_cf_data_plane_proxies()
    overflow_nodes = get_overflow_edge_proxies()
    all_nodes: List[str] = []
    for u in cf_nodes + overflow_nodes:
        if u not in all_nodes:
            all_nodes.append(u)
    with _EDGE_QUOTA_LOCK:
        counts_snap = dict(_EDGE_QUOTA_STATE["counts"]) if _EDGE_QUOTA_STATE["day"] == day else {}
        host_counts_snap = dict(_EDGE_QUOTA_STATE["host_counts"]) if _EDGE_QUOTA_STATE["day"] == day else {}
    nodes_out: Dict[str, Any] = {}
    total_used = 0
    for u in all_nodes:
        used = int(counts_snap.get(u, 0) or 0)
        budget = _provider_daily_budget(u)
        total_used += used
        cd_rem = max(0.0, float(_EDGE_COOLDOWN_UNTIL.get(u) or 0.0) - now_ts)
        nodes_out[u] = {
            "family": _provider_family(u),
            "used": used,
            "budget": budget,
            "utilization_pct": round((used / float(budget)) * 100.0, 2),
            "cooled_down_sec": round(cd_rem, 1),
        }
    return {"day": day, "total_requests": total_used, "node_count": len(all_nodes), "nodes": nodes_out, "hosts": host_counts_snap}

def edge_request(
    url: str,
    method: str = "GET",
    headers: Optional[Dict[str, str]] = None,
    data: Optional[Any] = None,
    account_index: int = 1,
    timeout: int = 20,
    fallback_direct: bool = True
) -> requests.Response:
    """
    Executes an HTTP request via the Cloudflare Edge Mesh Proxy.
    If the edge proxy fails or times out, optionally falls back to direct request.
    """
    payload = {
        "url": url,
        "method": method.upper(),
        "headers": headers or {},
        "data": data,
    }
    sec = os.getenv("SECRET_KEY", "").strip() or os.getenv("CF_SECRET_KEY", "").strip()
    proxy_headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
    }
    if sec:
        proxy_headers["Authorization"] = f"Bearer {sec}"

    target_host = _extract_host(url)
    candidates = get_edge_candidates(account_index, target_host=target_host)

    for c_url in candidates:
        try:
            _record_edge_request(c_url, target_host=target_host)
            resp = requests.post(c_url, json=payload, headers=proxy_headers, timeout=timeout)
            if resp.status_code in (402, 429):
                _mark_edge_cooled_down(c_url, duration_sec=86400.0 if resp.status_code == 402 else _EDGE_COOLDOWN_SEC)
                continue
            if resp.status_code == 403 and "allowlist" in (resp.text or "").lower():
                _mark_edge_host_cooled_down(c_url, target_host)
                continue
            if resp.status_code == 200:
                res_data = resp.json()
                if res_data.get("ok"):
                    synthetic = requests.Response()
                    synthetic.status_code = res_data.get("status", 200)
                    synthetic.headers.update(res_data.get("headers", {}))
                    raw_content = res_data.get("data", "")
                    if isinstance(raw_content, (dict, list)):
                        synthetic._content = json.dumps(raw_content).encode("utf-8")
                    else:
                        synthetic._content = str(raw_content).encode("utf-8")
                    synthetic.encoding = "utf-8"
                    return synthetic
        except Exception:
            pass

    if fallback_direct:
        return requests.request(
            method=method.upper(),
            url=url,
            headers=headers,
            json=data if isinstance(data, (dict, list)) else None,
            data=data if isinstance(data, str) else None,
            timeout=timeout
        )
    raise RuntimeError(f"Edge proxy request failed for {url}")

def stagger_delay(min_sec: float = 2.0, max_sec: float = 4.5):
    """Inserts a humanized jitter delay to prevent concurrent IP burst bans."""
    time.sleep(random.uniform(min_sec, max_sec))


async def edge_fetch(
    session: Any,
    method: str,
    url: str,
    headers: Optional[Dict[str, str]] = None,
    data: Any = None,
    account_index: int = 1,
    timeout: float = 15.0,
    resp_headers_out: Optional[Dict[str, Any]] = None,
) -> Tuple[int, str]:
    """Async CF Edge mesh HTTP proxy fetch with Master IP Shield (zero direct VM fallback)."""
    import aiohttp

    sec_key = os.getenv("SECRET_KEY", "").strip() or os.getenv("CF_SECRET_KEY", "").strip()
    proxy_headers = {
        "Content-Type": "application/json",
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
    }
    if sec_key:
        proxy_headers["Authorization"] = f"Bearer {sec_key}"

    payload = {
        "method": (method or "GET").upper(),
        "url": url,
        "headers": dict(headers or {}),
        "data": data,
    }

    target_host = _extract_host(url)
    candidates = get_edge_candidates(account_index, target_host=target_host)
    if not candidates:
        return 0, "no_edge_proxies"

    max_tries = len(candidates)
    last_err = "proxy_unreachable"

    for attempt, node_url in enumerate(candidates):
        try:
            _record_edge_request(node_url, target_host=target_host)
            async with session.post(
                node_url,
                json=payload,
                headers=proxy_headers,
                timeout=aiohttp.ClientTimeout(total=float(timeout), sock_connect=min(4.5, float(timeout))),
            ) as resp:
                if resp.status in (402, 429):
                    _mark_edge_cooled_down(node_url, duration_sec=86400.0 if resp.status == 402 else _EDGE_COOLDOWN_SEC)
                    last_err = f"HTTP {resp.status}"
                    if attempt + 1 < max_tries:
                        continue
                if resp.status in (502, 503, 504, 520, 521, 522, 523, 524) and attempt + 1 < max_tries:
                    last_err = f"HTTP {resp.status}"
                    await asyncio.sleep(0.25)
                    continue
                try:
                    env_data = await resp.json(content_type=None)
                except Exception:
                    raw_txt = await resp.text()
                    last_err = f"non_json:{resp.status}:{raw_txt[:80]}"
                    if attempt + 1 < max_tries and resp.status >= 500:
                        await asyncio.sleep(0.35)
                        continue
                    return int(resp.status or 502), raw_txt

                if isinstance(env_data, dict) and ("status" in env_data or "ok" in env_data):
                    if resp.status == 403 and env_data.get("ok") is False and "allowlist" in str(env_data.get("error") or "").lower():
                        _mark_edge_host_cooled_down(node_url, target_host)
                        last_err = str(env_data.get("error") or "not_allowlisted")
                        if attempt + 1 < max_tries:
                            continue
                    up_status = int(env_data.get("status") or resp.status or 502)
                    if isinstance(resp_headers_out, dict):
                        if isinstance(env_data.get("headers"), dict):
                            resp_headers_out.update(env_data["headers"])
                        if isinstance(env_data.get("set_cookies"), list):
                            resp_headers_out["set_cookies"] = env_data["set_cookies"]
                    up_data = env_data.get("data")
                    if isinstance(up_data, (dict, list)):
                        return up_status, json.dumps(up_data)
                    if up_data is None:
                        return up_status, ""
                    return up_status, str(up_data)

                if resp.status >= 500 and attempt + 1 < max_tries:
                    last_err = f"proxy_bad_envelope:{resp.status}"
                    await asyncio.sleep(0.35)
                    continue
                return int(resp.status or 502), json.dumps(env_data) if isinstance(env_data, (dict, list)) else str(env_data)
        except (asyncio.TimeoutError, OSError, Exception) as exc:
            last_err = f"{type(exc).__name__}: {str(exc)[:100]}"
            _mark_edge_cooled_down(node_url, duration_sec=300.0)
            if attempt + 1 < max_tries:
                await asyncio.sleep(0.35)
                continue

    return 0, f"edge_fetch_failed:{last_err}"


async def edge_api_request(
    session: Any,
    method: str,
    url: str,
    headers: Optional[Dict[str, str]] = None,
    data: Any = None,
    *,
    use_edge_proxy: bool = True,
    proxy_url: Optional[str] = None,
    account_index: int = 1,
    timeout: float = 18.0,
    retries: int = 3,
    retry_statuses: Tuple[int, ...] = (0, 429, 500, 502, 503, 504),
    resp_headers_out: Optional[Dict[str, Any]] = None,
) -> Tuple[int, str]:
    """Unified async HTTP request (sticky proxy / edge_fetch / direct) with transient retries."""
    import aiohttp

    m_up = (method or "GET").upper()
    hdrs = dict(headers or {})
    max_attempts = 1 if ("/withdraw" in str(url).lower() and m_up != "GET") else max(1, int(retries or 1))
    last_st, last_raw = 0, "unknown"

    for attempt in range(max_attempts):
        if proxy_url:
            try:
                kw: Dict[str, Any] = {
                    "headers": hdrs,
                    "proxy": proxy_url,
                    "timeout": aiohttp.ClientTimeout(total=float(timeout)),
                }
                if m_up in ("POST", "PUT", "PATCH") and data is not None:
                    if isinstance(data, (str, bytes)):
                        kw["data"] = data
                    else:
                        kw["json"] = data
                async with session.request(m_up, url, **kw) as resp:
                    last_st, last_raw = int(resp.status), await resp.text()
                    if isinstance(resp_headers_out, dict):
                        resp_headers_out.update({k.lower(): v for k, v in resp.headers.items()})
                        sc = resp.headers.getall("Set-Cookie", [])
                        if sc:
                            resp_headers_out["set_cookies"] = list(sc)
            except Exception as exc:
                last_st, last_raw = 0, f"proxy_error:{type(exc).__name__}:{exc}"
        elif use_edge_proxy:
            last_st, last_raw = await edge_fetch(
                session,
                m_up,
                url,
                headers=hdrs,
                data=data if (m_up in ("POST", "PUT", "PATCH") and data is not None) else None,
                account_index=account_index,
                timeout=float(timeout),
                resp_headers_out=resp_headers_out,
            )
        else:
            try:
                kw = {
                    "headers": hdrs,
                    "timeout": aiohttp.ClientTimeout(total=float(timeout)),
                }
                if m_up in ("POST", "PUT", "PATCH") and data is not None:
                    if isinstance(data, (str, bytes)):
                        kw["data"] = data
                    else:
                        kw["json"] = data
                async with session.request(m_up, url, **kw) as resp:
                    last_st, last_raw = int(resp.status), await resp.text()
                    if isinstance(resp_headers_out, dict):
                        resp_headers_out.update({k.lower(): v for k, v in resp.headers.items()})
                        sc = resp.headers.getall("Set-Cookie", [])
                        if sc:
                            resp_headers_out["set_cookies"] = list(sc)
            except Exception as exc:
                last_st, last_raw = 0, f"{type(exc).__name__}:{exc}"

        if last_st not in retry_statuses or attempt >= max_attempts - 1:
            return last_st, last_raw
        await asyncio.sleep(random.uniform(0.45, 1.05) * (attempt + 1))

    return last_st, last_raw


async def edge_binary_post(
    session: Any,
    url: str,
    body_bytes: bytes,
    headers: Optional[Dict[str, str]] = None,
    *,
    use_edge_proxy: bool = True,
    proxy_url: Optional[str] = None,
    account_index: int = 1,
    timeout: float = 18.0,
    retries: int = 2,
) -> Tuple[int, bytes, str]:
    """Binary-safe POST via sticky Cloudflare Data-Plane Workers (`data_b64`/`resp_b64`), never falling back to direct IP when proxied."""
    import base64
    import aiohttp

    hdrs = dict(headers or {})
    if proxy_url:
        try:
            async with session.post(
                url,
                data=body_bytes,
                headers=hdrs,
                proxy=proxy_url,
                timeout=aiohttp.ClientTimeout(total=float(timeout)),
            ) as resp:
                return int(resp.status), await resp.read(), ""
        except Exception as exc:
            return 0, b"", f"proxy_error:{type(exc).__name__}:{exc}"

    if not use_edge_proxy:
        try:
            async with session.post(
                url,
                data=body_bytes,
                headers=hdrs,
                timeout=aiohttp.ClientTimeout(total=float(timeout)),
            ) as resp:
                return int(resp.status), await resp.read(), ""
        except Exception as exc:
            return 0, b"", f"{type(exc).__name__}:{exc}"

    cf_nodes = get_cf_data_plane_proxies()
    sec_key = (os.getenv("SECRET_KEY") or os.getenv("CF_SECRET_KEY") or "").strip()
    if not cf_nodes or not sec_key:
        return 0, b"", "edge_binary_missing_cf_or_secret"

    target_host = _extract_host(url)
    b64_in = base64.b64encode(bytes(body_bytes or b"")).decode("ascii")
    payload = {
        "method": "POST",
        "url": url,
        "headers": hdrs,
        "data_b64": b64_in,
        "resp_b64": True,
    }
    proxy_headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {sec_key}",
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
    }
    base_slot = max(0, int(account_index or 1) - 1)
    max_tries = max(1, int(retries or 1) + 1)
    last_err = "unknown"
    for attempt in range(max_tries):
        now_t = time.time()
        healthy = [u for u in cf_nodes if not _is_edge_cooled_down(u, now_t) and not _is_edge_host_cooled_down(u, target_host, now_t)]
        pool = healthy if healthy else cf_nodes
        node_url = pool[(base_slot + attempt) % len(pool)]
        try:
            _record_edge_request(node_url, weight=1, target_host=target_host)
            async with session.post(
                node_url,
                json=payload,
                headers=proxy_headers,
                timeout=aiohttp.ClientTimeout(total=float(timeout), sock_connect=min(4.5, float(timeout))),
            ) as resp:
                if resp.status in (402, 429):
                    _mark_edge_cooled_down(node_url, duration_sec=86400.0 if resp.status == 402 else _EDGE_COOLDOWN_SEC)
                    last_err = f"HTTP {resp.status}"
                    continue
                if resp.status >= 500:
                    last_err = f"HTTP {resp.status}"
                    await asyncio.sleep(0.35)
                    continue
                env_data = await resp.json(content_type=None)
                if isinstance(env_data, dict) and isinstance(env_data.get("data_b64"), str):
                    up_status = int(env_data.get("status") or resp.status or 502)
                    raw_out = base64.b64decode(env_data["data_b64"]) if env_data["data_b64"] else b""
                    return up_status, raw_out, ""
                if isinstance(env_data, dict) and env_data.get("ok") is False and "allowlist" in str(env_data.get("error") or "").lower():
                    _mark_edge_host_cooled_down(node_url, target_host)
                    last_err = str(env_data.get("error") or "not_allowlisted")
                    continue
                last_err = f"bad_binary_envelope:{str(env_data)[:120]}"
        except Exception as exc:
            last_err = f"{type(exc).__name__}:{str(exc)[:100]}"
            _mark_edge_cooled_down(node_url, duration_sec=300.0)
            await asyncio.sleep(0.35)
    return 0, b"", f"edge_binary_failed:{last_err}"
