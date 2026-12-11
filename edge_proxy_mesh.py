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
import requests
from typing import Dict, Any, Optional, Tuple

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
_DENO_OVERFLOW_CACHE: Dict[str, Any] = {"ts": 0.0, "urls": []}


def _discover_deno_overflow_proxies() -> list[str]:
    """Discovers Deno Deploy endpoints only when `/api/fleet-proxy` is actually live on them."""
    now_ts = time.time()
    if (now_ts - float(_DENO_OVERFLOW_CACHE.get("ts") or 0.0)) < 300.0:
        return list(_DENO_OVERFLOW_CACHE.get("urls") or [])
    discovered: list[str] = []
    for env_k, default_u in (
        ("DENO_DEPLOY_URL_1", "https://my-agy-fleet-deno.aaa222.deno.net"),
        ("DENO_DEPLOY_URL_2", "https://my-agy-fleet-deno2.aaasupporta.deno.net"),
    ):
        base = (os.getenv(env_k) or default_u).strip().rstrip("/")
        if not base.startswith("https://"):
            continue
        try:
            r = requests.get(base, timeout=3.0)
            if r.status_code == 200:
                body = r.json()
                eps = (body.get("endpoints") or {}) if isinstance(body, dict) else {}
                if "fleet_proxy" in eps or "fleet_proxy_sequence" in eps:
                    discovered.append(f"{base}/api/fleet-proxy")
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


def get_overflow_edge_proxies():
    """Returns configured non-CF overflow edge proxies (Supabase Edge + live Deno Deploy + EXTRA_EDGE_PROXIES)."""
    extra = [u.strip() for u in os.getenv("EXTRA_EDGE_PROXIES", "").split(",") if u.strip().startswith("https://")]
    out = list(OVERFLOW_EDGE_PROXIES)
    for du in _discover_deno_overflow_proxies():
        if du not in out:
            out.append(du)
    for u in extra:
        if u not in out:
            out.append(u)
    return out


def get_edge_candidates(account_index: int = 1, max_cf: int = 1) -> list[str]:
    """Returns 1 rotated warm Data-Plane CF candidate + non-CF overflow proxies to conserve CF 100k/day quota."""
    now_ts = time.time()
    n_cf = max(1, len(CF_EDGE_PROXIES))
    start_idx = (max(1, int(account_index or 1)) - 1) % n_cf
    rotated = [CF_EDGE_PROXIES[(start_idx + off) % n_cf] for off in range(n_cf)]
    warm = [u for u in rotated if not _is_edge_cooled_down(u, now_ts)]
    candidates = list(warm[:max(1, int(max_cf or 1))])
    for ov in get_overflow_edge_proxies():
        if ov not in candidates:
            candidates.append(ov)
    if not warm:
        for u in rotated[:1]:
            if u not in candidates:
                candidates.append(u)
    return candidates

def get_node_for_account(account_index: int = 1) -> str:
    """Returns a deterministic edge proxy node URL for the given account index."""
    idx = max(0, int(account_index) - 1)
    return CF_EDGE_PROXIES[idx % len(CF_EDGE_PROXIES)]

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

    now_ts = time.time()
    start_idx = (max(1, int(account_index or 1)) - 1) % max(1, len(CF_EDGE_PROXIES))
    rotated_cf = [CF_EDGE_PROXIES[(start_idx + off) % len(CF_EDGE_PROXIES)] for off in range(len(CF_EDGE_PROXIES))]
    warm_cf = [u for u in rotated_cf if not _is_edge_cooled_down(u, now_ts)]
    candidates = warm_cf[:1] + [ov for ov in get_overflow_edge_proxies() if ov not in warm_cf[:1]]
    if not warm_cf:
        # All CF workers temporarily on 429 cooldown; still keep rotated CF fallback after overflow
        for u in rotated_cf[:1]:
            if u not in candidates:
                candidates.append(u)

    for c_url in candidates:
        try:
            resp = requests.post(c_url, json=payload, headers=proxy_headers, timeout=timeout)
            if resp.status_code == 429:
                _mark_edge_cooled_down(c_url)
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

    total_nodes = len(CF_EDGE_PROXIES)
    if total_nodes == 0:
        return 0, "no_edge_proxies"

    now_ts = time.time()
    start_idx = (max(1, int(account_index or 1)) - 1) % total_nodes
    rotated_cf = [CF_EDGE_PROXIES[(start_idx + offset) % total_nodes] for offset in range(total_nodes)]
    warm_cf = [u for u in rotated_cf if not _is_edge_cooled_down(u, now_ts)]
    candidates = warm_cf[:1]
    for ov in get_overflow_edge_proxies():
        if ov not in candidates:
            candidates.append(ov)
    if not warm_cf:
        for u in rotated_cf[:1]:
            if u not in candidates:
                candidates.append(u)
    max_tries = len(candidates)
    last_err = "proxy_unreachable"

    for attempt, node_url in enumerate(candidates):
        try:
            async with session.post(
                node_url,
                json=payload,
                headers=proxy_headers,
                timeout=aiohttp.ClientTimeout(total=float(timeout)),
            ) as resp:
                if resp.status == 429:
                    _mark_edge_cooled_down(node_url)
                    last_err = "HTTP 429"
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
                        _mark_edge_cooled_down(node_url)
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
