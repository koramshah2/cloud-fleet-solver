#!/usr/bin/env python3
"""
humanize.py
=============================================================================
AAA AUTO Fleet — Universal Humanization & Anti-Detection Engine
=============================================================================
Provides:
1. Deterministic, device-consistent mobile User-Agents per account.
2. Authentic Sec-CH-UA client hints matching real Android devices.
3. Natural jitter & micro-staggering to prevent robotic concurrency burst patterns.
=============================================================================
"""

import os
import time
import random
import asyncio
import hashlib
from typing import Dict, Any, Optional, Tuple

MASTER_UID_STR = "6727787768"
GOMXU_MIN_ACTIVE_INDEX = int(os.getenv("GOMXU_MIN_ACTIVE_INDEX", "52"))
UFOTROMBO_MIN_ACTIVE_INDEX = int(os.getenv("UFOTROMBO_MIN_ACTIVE_INDEX", "52"))
COHORT_ROUTED_BOTS = ("gomxu", "ufotrombo")
_ACCEPT_LANG_POOL = (
    "en-US,en;q=0.9",
    "en-GB,en;q=0.9",
    "en-US,en;q=0.9,vi;q=0.8",
    "en-US,en;q=0.9,bn;q=0.8",
    "en-IN,en;q=0.9",
    "en-US,en;q=0.9,id;q=0.8",
    "en-US,en;q=0.9,ru;q=0.8",
)

AUTHENTIC_DEVICES = [
    {"model": "SM-A305F", "ua": "Mozilla/5.0 (Linux; Android 13; SM-A305F) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/127.0.6533.103 Mobile Safari/537.36", "sec_ch_ua": '"Chromium";v="127", "Not)A;Brand";v="99", "Google Chrome";v="127"', "platform": '"Android"', "platform_version": '"13.0.0"', "screen": "1080x2340", "dpr": 2.625, "cores": 8, "mem": 4},
    {"model": "SM-S918B", "ua": "Mozilla/5.0 (Linux; Android 14; SM-S918B) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.6613.127 Mobile Safari/537.36", "sec_ch_ua": '"Chromium";v="128", "Not;A=Brand";v="24", "Google Chrome";v="128"', "platform": '"Android"', "platform_version": '"14.0.0"', "screen": "1440x3088", "dpr": 3.75, "cores": 8, "mem": 12},
    {"model": "Pixel 8 Pro", "ua": "Mozilla/5.0 (Linux; Android 14; Pixel 8 Pro) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.6613.88 Mobile Safari/537.36", "sec_ch_ua": '"Chromium";v="128", "Not;A=Brand";v="24", "Google Chrome";v="128"', "platform": '"Android"', "platform_version": '"14.0.0"', "screen": "1344x2992", "dpr": 3.0, "cores": 9, "mem": 12},
    {"model": "22101316G", "ua": "Mozilla/5.0 (Linux; Android 14; 22101316G) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.6613.127 Mobile Safari/537.36", "sec_ch_ua": '"Chromium";v="128", "Not;A=Brand";v="24", "Google Chrome";v="128"', "platform": '"Android"', "platform_version": '"14.0.0"', "screen": "1080x2400", "dpr": 2.75, "cores": 8, "mem": 8},
    {"model": "Redmi Note 12", "ua": "Mozilla/5.0 (Linux; Android 13; Redmi Note 12) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.6478.134 Mobile Safari/537.36", "sec_ch_ua": '"Chromium";v="126", "Not;A=Brand";v="24", "Google Chrome";v="126"', "platform": '"Android"', "platform_version": '"13.0.0"', "screen": "1080x2400", "dpr": 2.75, "cores": 8, "mem": 6},
    {"model": "CPH2551", "ua": "Mozilla/5.0 (Linux; Android 14; CPH2551) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.6613.88 Mobile Safari/537.36", "sec_ch_ua": '"Chromium";v="128", "Not;A=Brand";v="24", "Google Chrome";v="128"', "platform": '"Android"', "platform_version": '"14.0.0"', "screen": "1080x2412", "dpr": 3.0, "cores": 8, "mem": 8},
    {"model": "SM-A546B", "ua": "Mozilla/5.0 (Linux; Android 14; SM-A546B) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.6613.127 Mobile Safari/537.36", "sec_ch_ua": '"Chromium";v="128", "Not;A=Brand";v="24", "Google Chrome";v="128"', "platform": '"Android"', "platform_version": '"14.0.0"', "screen": "1080x2340", "dpr": 2.8125, "cores": 8, "mem": 8},
    {"model": "Pixel 7a", "ua": "Mozilla/5.0 (Linux; Android 14; Pixel 7a) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.6613.88 Mobile Safari/537.36", "sec_ch_ua": '"Chromium";v="128", "Not;A=Brand";v="24", "Google Chrome";v="128"', "platform": '"Android"', "platform_version": '"14.0.0"', "screen": "1080x2400", "dpr": 2.625, "cores": 8, "mem": 8},
    {"model": "SM-A556E", "ua": "Mozilla/5.0 (Linux; Android 14; SM-A556E) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/129.0.6668.100 Mobile Safari/537.36", "sec_ch_ua": '"Chromium";v="129", "Not=A?Brand";v="8", "Google Chrome";v="129"', "platform": '"Android"', "platform_version": '"14.0.0"', "screen": "1080x2340", "dpr": 2.75, "cores": 8, "mem": 8},
    {"model": "SM-S928B", "ua": "Mozilla/5.0 (Linux; Android 15; SM-S928B) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.6778.104 Mobile Safari/537.36", "sec_ch_ua": '"Chromium";v="131", "Not_A Brand";v="24", "Google Chrome";v="131"', "platform": '"Android"', "platform_version": '"15.0.0"', "screen": "1440x3120", "dpr": 3.5, "cores": 8, "mem": 12},
    {"model": "SM-A346E", "ua": "Mozilla/5.0 (Linux; Android 14; SM-A346E) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/127.0.6533.103 Mobile Safari/537.36", "sec_ch_ua": '"Chromium";v="127", "Not)A;Brand";v="99", "Google Chrome";v="127"', "platform": '"Android"', "platform_version": '"14.0.0"', "screen": "1080x2340", "dpr": 2.75, "cores": 8, "mem": 6},
    {"model": "SM-M346B", "ua": "Mozilla/5.0 (Linux; Android 14; SM-M346B) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.6613.146 Mobile Safari/537.36", "sec_ch_ua": '"Chromium";v="128", "Not;A=Brand";v="24", "Google Chrome";v="128"', "platform": '"Android"', "platform_version": '"14.0.0"', "screen": "1080x2340", "dpr": 2.625, "cores": 8, "mem": 6},
    {"model": "SM-A155F", "ua": "Mozilla/5.0 (Linux; Android 14; SM-A155F) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.6478.186 Mobile Safari/537.36", "sec_ch_ua": '"Chromium";v="126", "Not;A=Brand";v="24", "Google Chrome";v="126"', "platform": '"Android"', "platform_version": '"14.0.0"', "screen": "1080x2340", "dpr": 2.625, "cores": 8, "mem": 4},
    {"model": "23129RAA4G", "ua": "Mozilla/5.0 (Linux; Android 14; 23129RAA4G) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/129.0.6668.70 Mobile Safari/537.36", "sec_ch_ua": '"Chromium";v="129", "Not=A?Brand";v="8", "Google Chrome";v="129"', "platform": '"Android"', "platform_version": '"14.0.0"', "screen": "1080x2400", "dpr": 2.75, "cores": 8, "mem": 8},
    {"model": "23117RA68G", "ua": "Mozilla/5.0 (Linux; Android 14; 23117RA68G) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.6723.86 Mobile Safari/537.36", "sec_ch_ua": '"Chromium";v="130", "Not?A_Brand";v="99", "Google Chrome";v="130"', "platform": '"Android"', "platform_version": '"14.0.0"', "screen": "1080x2400", "dpr": 2.75, "cores": 8, "mem": 8},
    {"model": "2311DRK48G", "ua": "Mozilla/5.0 (Linux; Android 14; 2311DRK48G) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/129.0.6668.100 Mobile Safari/537.36", "sec_ch_ua": '"Chromium";v="129", "Not=A?Brand";v="8", "Google Chrome";v="129"', "platform": '"Android"', "platform_version": '"14.0.0"', "screen": "1220x2712", "dpr": 3.0, "cores": 8, "mem": 12},
    {"model": "24040RN64Y", "ua": "Mozilla/5.0 (Linux; Android 14; 24040RN64Y) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.6723.58 Mobile Safari/537.36", "sec_ch_ua": '"Chromium";v="130", "Not?A_Brand";v="99", "Google Chrome";v="130"', "platform": '"Android"', "platform_version": '"14.0.0"', "screen": "1080x2460", "dpr": 2.625, "cores": 8, "mem": 6},
    {"model": "Pixel 9", "ua": "Mozilla/5.0 (Linux; Android 15; Pixel 9) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.6778.81 Mobile Safari/537.36", "sec_ch_ua": '"Chromium";v="131", "Not_A Brand";v="24", "Google Chrome";v="131"', "platform": '"Android"', "platform_version": '"15.0.0"', "screen": "1080x2424", "dpr": 2.625, "cores": 8, "mem": 12},
    {"model": "Pixel 8a", "ua": "Mozilla/5.0 (Linux; Android 14; Pixel 8a) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.6723.102 Mobile Safari/537.36", "sec_ch_ua": '"Chromium";v="130", "Not?A_Brand";v="99", "Google Chrome";v="130"', "platform": '"Android"', "platform_version": '"14.0.0"', "screen": "1080x2400", "dpr": 2.625, "cores": 9, "mem": 8},
    {"model": "Pixel 6a", "ua": "Mozilla/5.0 (Linux; Android 14; Pixel 6a) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/127.0.6533.103 Mobile Safari/537.36", "sec_ch_ua": '"Chromium";v="127", "Not)A;Brand";v="99", "Google Chrome";v="127"', "platform": '"Android"', "platform_version": '"14.0.0"', "screen": "1080x2400", "dpr": 2.625, "cores": 8, "mem": 6},
    {"model": "CPH2581", "ua": "Mozilla/5.0 (Linux; Android 14; CPH2581) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/129.0.6668.81 Mobile Safari/537.36", "sec_ch_ua": '"Chromium";v="129", "Not=A?Brand";v="8", "Google Chrome";v="129"', "platform": '"Android"', "platform_version": '"14.0.0"', "screen": "1440x3168", "dpr": 3.5, "cores": 8, "mem": 16},
    {"model": "CPH2493", "ua": "Mozilla/5.0 (Linux; Android 14; CPH2493) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.6613.127 Mobile Safari/537.36", "sec_ch_ua": '"Chromium";v="128", "Not;A=Brand";v="24", "Google Chrome";v="128"', "platform": '"Android"', "platform_version": '"14.0.0"', "screen": "1240x2772", "dpr": 3.0, "cores": 8, "mem": 12},
    {"model": "CPH2611", "ua": "Mozilla/5.0 (Linux; Android 14; CPH2611) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.6723.73 Mobile Safari/537.36", "sec_ch_ua": '"Chromium";v="130", "Not?A_Brand";v="99", "Google Chrome";v="130"', "platform": '"Android"', "platform_version": '"14.0.0"', "screen": "1080x2412", "dpr": 3.0, "cores": 8, "mem": 8},
    {"model": "RMX3710", "ua": "Mozilla/5.0 (Linux; Android 14; RMX3710) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/127.0.6533.84 Mobile Safari/537.36", "sec_ch_ua": '"Chromium";v="127", "Not)A;Brand";v="99", "Google Chrome";v="127"', "platform": '"Android"', "platform_version": '"14.0.0"', "screen": "1080x2400", "dpr": 2.625, "cores": 8, "mem": 6},
    {"model": "RMX3851", "ua": "Mozilla/5.0 (Linux; Android 14; RMX3851) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/129.0.6668.100 Mobile Safari/537.36", "sec_ch_ua": '"Chromium";v="129", "Not=A?Brand";v="8", "Google Chrome";v="129"', "platform": '"Android"', "platform_version": '"14.0.0"', "screen": "1264x2780", "dpr": 3.0, "cores": 8, "mem": 12},
    {"model": "RMX3840", "ua": "Mozilla/5.0 (Linux; Android 14; RMX3840) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.6613.99 Mobile Safari/537.36", "sec_ch_ua": '"Chromium";v="128", "Not;A=Brand";v="24", "Google Chrome";v="128"', "platform": '"Android"', "platform_version": '"14.0.0"', "screen": "1080x2412", "dpr": 2.75, "cores": 8, "mem": 8},
    {"model": "V2310", "ua": "Mozilla/5.0 (Linux; Android 14; V2310) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.6613.127 Mobile Safari/537.36", "sec_ch_ua": '"Chromium";v="128", "Not;A=Brand";v="24", "Google Chrome";v="128"', "platform": '"Android"', "platform_version": '"14.0.0"', "screen": "1260x2800", "dpr": 3.0, "cores": 8, "mem": 8},
    {"model": "V2322", "ua": "Mozilla/5.0 (Linux; Android 14; V2322) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/129.0.6668.70 Mobile Safari/537.36", "sec_ch_ua": '"Chromium";v="129", "Not=A?Brand";v="8", "Google Chrome";v="129"', "platform": '"Android"', "platform_version": '"14.0.0"', "screen": "1080x2400", "dpr": 2.75, "cores": 8, "mem": 8},
    {"model": "V2207", "ua": "Mozilla/5.0 (Linux; Android 13; V2207) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.6478.134 Mobile Safari/537.36", "sec_ch_ua": '"Chromium";v="126", "Not;A=Brand";v="24", "Google Chrome";v="126"', "platform": '"Android"', "platform_version": '"13.0.0"', "screen": "720x1612", "dpr": 2.0, "cores": 8, "mem": 4},
    {"model": "A065", "ua": "Mozilla/5.0 (Linux; Android 14; A065) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/129.0.6668.81 Mobile Safari/537.36", "sec_ch_ua": '"Chromium";v="129", "Not=A?Brand";v="8", "Google Chrome";v="129"', "platform": '"Android"', "platform_version": '"14.0.0"', "screen": "1080x2412", "dpr": 2.75, "cores": 8, "mem": 12},
    {"model": "A142", "ua": "Mozilla/5.0 (Linux; Android 14; A142) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.6723.86 Mobile Safari/537.36", "sec_ch_ua": '"Chromium";v="130", "Not?A_Brand";v="99", "Google Chrome";v="130"', "platform": '"Android"', "platform_version": '"14.0.0"', "screen": "1080x2412", "dpr": 2.75, "cores": 8, "mem": 8},
    {"model": "moto g84 5G", "ua": "Mozilla/5.0 (Linux; Android 14; moto g84 5G) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.6613.127 Mobile Safari/537.36", "sec_ch_ua": '"Chromium";v="128", "Not;A=Brand";v="24", "Google Chrome";v="128"', "platform": '"Android"', "platform_version": '"14.0.0"', "screen": "1080x2400", "dpr": 2.625, "cores": 8, "mem": 12},
    {"model": "motorola edge 50 fusion", "ua": "Mozilla/5.0 (Linux; Android 14; motorola edge 50 fusion) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.6723.58 Mobile Safari/537.36", "sec_ch_ua": '"Chromium";v="130", "Not?A_Brand";v="99", "Google Chrome";v="130"', "platform": '"Android"', "platform_version": '"14.0.0"', "screen": "1080x2400", "dpr": 2.75, "cores": 8, "mem": 8},
    {"model": "XQ-DQ72", "ua": "Mozilla/5.0 (Linux; Android 14; XQ-DQ72) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.6613.88 Mobile Safari/537.36", "sec_ch_ua": '"Chromium";v="128", "Not;A=Brand";v="24", "Google Chrome";v="128"', "platform": '"Android"', "platform_version": '"14.0.0"', "screen": "1644x3840", "dpr": 4.0, "cores": 8, "mem": 12},
    {"model": "ASUS_AI2401", "ua": "Mozilla/5.0 (Linux; Android 14; ASUS_AI2401) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/129.0.6668.100 Mobile Safari/537.36", "sec_ch_ua": '"Chromium";v="129", "Not=A?Brand";v="8", "Google Chrome";v="129"', "platform": '"Android"', "platform_version": '"14.0.0"', "screen": "1080x2400", "dpr": 2.75, "cores": 8, "mem": 16},
    {"model": "Infinix X6850", "ua": "Mozilla/5.0 (Linux; Android 14; Infinix X6850) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/127.0.6533.103 Mobile Safari/537.36", "sec_ch_ua": '"Chromium";v="127", "Not)A;Brand";v="99", "Google Chrome";v="127"', "platform": '"Android"', "platform_version": '"14.0.0"', "screen": "1080x2436", "dpr": 2.625, "cores": 8, "mem": 8},
    {"model": "TECNO CL7k", "ua": "Mozilla/5.0 (Linux; Android 14; TECNO CL7k) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.6613.146 Mobile Safari/537.36", "sec_ch_ua": '"Chromium";v="128", "Not;A=Brand";v="24", "Google Chrome";v="128"', "platform": '"Android"', "platform_version": '"14.0.0"', "screen": "1080x2436", "dpr": 2.625, "cores": 8, "mem": 8},
    {"model": "M2102J20SG", "ua": "Mozilla/5.0 (Linux; Android 13; M2102J20SG) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.6422.165 Mobile Safari/537.36", "sec_ch_ua": '"Chromium";v="125", "Not.A/Brand";v="24", "Google Chrome";v="125"', "platform": '"Android"', "platform_version": '"13.0.0"', "screen": "1080x2400", "dpr": 2.75, "cores": 8, "mem": 8},
    {"model": "SM-G998B", "ua": "Mozilla/5.0 (Linux; Android 14; SM-G998B) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/127.0.6533.103 Mobile Safari/537.36", "sec_ch_ua": '"Chromium";v="127", "Not)A;Brand";v="99", "Google Chrome";v="127"', "platform": '"Android"', "platform_version": '"14.0.0"', "screen": "1440x3200", "dpr": 3.5, "cores": 8, "mem": 12},
    {"model": "CPH2449", "ua": "Mozilla/5.0 (Linux; Android 14; CPH2449) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/129.0.6668.70 Mobile Safari/537.36", "sec_ch_ua": '"Chromium";v="129", "Not=A?Brand";v="8", "Google Chrome";v="129"', "platform": '"Android"', "platform_version": '"14.0.0"', "screen": "1440x3216", "dpr": 3.5, "cores": 8, "mem": 16},
    {"model": "2201116SG", "ua": "Mozilla/5.0 (Linux; Android 13; 2201116SG) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.6478.186 Mobile Safari/537.36", "sec_ch_ua": '"Chromium";v="126", "Not;A=Brand";v="24", "Google Chrome";v="126"', "platform": '"Android"', "platform_version": '"13.0.0"', "screen": "1080x2400", "dpr": 2.75, "cores": 8, "mem": 6},
]

def get_account_device(uid: str) -> Dict[str, Any]:
    """Returns a deterministic, permanent device profile for the account based on SHA-256 of UID."""
    uid_s = str(uid or "0").strip()
    digest = int(hashlib.sha256(f"aaa_dev_v314:{uid_s}".encode("utf-8")).hexdigest()[:8], 16)
    return AUTHENTIC_DEVICES[digest % len(AUTHENTIC_DEVICES)]

def get_account_device_id(uid: str, salt: str = "default") -> str:
    """Returns a permanent 32-hex FingerprintJS-compatible device ID uniquely pinned 1-to-1 per UID."""
    uid_s = str(uid or "0").strip()
    dev = get_account_device(uid_s)
    seed = f"aaa_fp_v1:{salt}:{uid_s}:{dev['model']}:{dev['screen']}"
    return hashlib.sha256(seed.encode("utf-8")).hexdigest()[:32]

def get_humanized_user_agent(uid: str) -> str:
    """Returns a stable, authentic mobile user agent for the specific account."""
    return get_account_device(uid)["ua"]

def get_account_accept_language(uid: str) -> str:
    """Returns a deterministic natural Accept-Language header for the account."""
    uid_s = str(uid or "0").strip()
    idx = int(hashlib.sha256(f"aaa_lang_v1:{uid_s}".encode("utf-8")).hexdigest()[:8], 16)
    return _ACCEPT_LANG_POOL[idx % len(_ACCEPT_LANG_POOL)]


def get_account_client_hints(uid: str, accept_language: Optional[str] = None) -> Dict[str, str]:
    """Returns deterministic User-Agent, Accept-Language, and Sec-CH-UA hints for an account."""
    dev = get_account_device(uid)
    lang = accept_language or get_account_accept_language(uid)
    return {
        "User-Agent": dev["ua"],
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": lang,
        "sec-ch-ua": dev["sec_ch_ua"],
        "sec-ch-ua-mobile": "?1",
        "sec-ch-ua-platform": dev["platform"],
    }


def get_humanized_headers(uid: str, auth_token: Optional[str] = None, auth_prefix: str = "tma") -> Dict[str, str]:
    """Builds complete realistic browser headers with matching Sec-CH-UA client hints."""
    headers = get_account_client_hints(uid)
    if auth_token:
        headers["Authorization"] = f"{auth_prefix} {auth_token}" if auth_prefix else auth_token
    return headers


def human_delay(min_s: float = 1.2, max_s: float = 3.5):
    """Synchronous natural pause between actions."""
    time.sleep(random.uniform(min_s, max_s))


async def async_human_delay(min_s: float = 0.05, max_s: float = 0.15):
    """Asynchronous micro-stagger between concurrent actions."""
    await asyncio.sleep(random.uniform(min_s, max_s))


async def human_pause(min_s: float = 0.18, max_s: float = 0.55) -> None:
    """Randomized non-periodic inter-request human dwell pause for bot miners."""
    lo = max(0.02, float(min_s))
    hi = max(lo + 0.01, float(max_s))
    await asyncio.sleep(random.uniform(lo, hi))


def human_shuffle(items: Any) -> list:
    """Returns a shallow-shuffled copy so accounts avoid identical fixed-order action bursts."""
    seq = list(items or [])
    if len(seq) > 1:
        random.shuffle(seq)
    return seq


def build_pepegram_own_referral_link(task_url: str, uid: str, force_numeric: bool = False) -> str:
    """Derives an account-unique Telegram referral link matching a target bot URL without joining."""
    import hashlib
    import re
    import urllib.parse

    u = str(task_url or "").strip()
    if not u:
        return ""
    uid_s = str(uid or "").strip() or "6727787768"
    parsed = urllib.parse.urlsplit(u)
    qs = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
    param_key = next((k for k in ("startapp", "start") if k in qs), None)
    if not param_key:
        sep = "&" if parsed.query else "?"
        return f"{u}{sep}start={uid_s}"

    orig = qs[param_key][0]
    if force_numeric:
        new_val = uid_s if uid_s != orig else (str(int(uid_s) + 1) if uid_s.isdigit() else f"{uid_s}1")
    elif re.fullmatch(r"\d+", orig):
        new_val = uid_s if uid_s != orig else (str(int(uid_s) + 1) if uid_s.isdigit() else f"{uid_s}1")
    else:
        m_pref_num = re.match(r"^([a-zA-Z0-9_-]+[_-])(\d{4,})$", orig)
        m_pref_alpha = re.match(r"^([a-zA-Z]{1,6}[_-])([A-Za-z0-9]{4,})$", orig)
        if m_pref_num:
            new_val = f"{m_pref_num.group(1)}{uid_s}"
            if new_val == orig and uid_s.isdigit():
                new_val = f"{m_pref_num.group(1)}{int(uid_s) + 1}"
        elif m_pref_alpha:
            pref, rest = m_pref_alpha.group(1), m_pref_alpha.group(2)
            h = hashlib.sha256(f"{uid_s}:{u}".encode("utf-8")).hexdigest()
            chars = []
            for idx, ch in enumerate(rest):
                n = int(h[idx % len(h)], 16)
                if ch.isdigit():
                    chars.append(str(n % 10))
                elif ch.isupper():
                    chars.append(chr(ord("A") + (n % 26)))
                elif ch.islower():
                    chars.append(chr(ord("a") + (n % 26)))
                else:
                    chars.append(ch)
            sub = "".join(chars)
            if sub == rest:
                sub = ("1" if sub[0].isdigit() else ("B" if sub[0].isupper() else "b")) + sub[1:]
            new_val = f"{pref}{sub}"
        else:
            h = hashlib.sha256(f"{uid_s}:{u}".encode("utf-8")).hexdigest()
            chars = []
            for idx, ch in enumerate(orig):
                n = int(h[idx % len(h)], 16)
                if ch.isdigit():
                    chars.append(str(n % 10))
                elif ch.isupper():
                    chars.append(chr(ord("A") + (n % 26)))
                elif ch.islower():
                    chars.append(chr(ord("a") + (n % 26)))
                else:
                    chars.append(ch)
            new_val = "".join(chars)
            if new_val == orig:
                new_val = ("1" if new_val[0].isdigit() else "r") + new_val[1:]

    flat_qs = {k: v[0] for k, v in qs.items()}
    flat_qs[param_key] = new_val
    return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, parsed.path, urllib.parse.urlencode(flat_qs), parsed.fragment))


def _seeded_fraction(salt: str) -> float:
    """Returns deterministic float in [0.0, 1.0) from SHA-256."""
    val = int(hashlib.sha256(salt.encode("utf-8")).hexdigest()[:8], 16)
    return float(val) / float(0x100000000)


def _norm_humanize_bot_key(bot_key: str) -> str:
    bk = str(bot_key or "").lower().strip()
    if bk.endswith("_init_data"):
        bk = bk[:-10]
    if bk.endswith("_bot"):
        bk = bk[:-4]
    elif bk.endswith("bot") and bk not in ("labradoradventuresbot",):
        pass
    aliases = {
        "gom_xu": "gomxu",
        "gomxu_bot": "gomxu",
        "ufotrombobot": "ufotrombo",
        "ufo": "ufotrombo",
        "heohongfarm": "heohong",
    }
    return aliases.get(bk, bk)


def get_account_adsgram_profile(uid: str) -> Dict[str, str]:
    """Returns diverse, device-consistent AdsGram SDK client telemetry for a UID."""
    uid_s = str(uid or "0").strip()
    dev = get_account_device(uid_s)
    lang = get_account_accept_language(uid_s)
    try:
        screen_h = int(str(dev.get("screen") or "1080x2400").split("x")[-1])
        dpr = max(1.0, float(dev.get("dpr") or 2.75))
    except Exception:
        screen_h, dpr = 2400, 2.75
    off = 80 + int(_seeded_fraction(f"ag_vp:{uid_s}") * 100)
    vp_h = max(620, min(880, int(screen_h / dpr) - off))
    color_scheme = "dark" if _seeded_fraction(f"ag_cs:{uid_s}") < 0.68 else "light"
    tma_versions = ("8.0", "8.1", "9.0", "9.1")
    tma_version = tma_versions[int(_seeded_fraction(f"ag_tma:{uid_s}") * len(tma_versions))]
    platforms = ("Linux armv81", "Linux aarch64", "Linux armv8l")
    platform = platforms[int(_seeded_fraction(f"ag_plat:{uid_s}") * len(platforms))]
    return {
        "ua": dev["ua"],
        "sec_ch_ua": dev["sec_ch_ua"],
        "sec_ch_ua_platform": dev["platform"],
        "accept_language": lang,
        "viewport_height": str(vp_h),
        "color_scheme": color_scheme,
        "tma_version": tma_version,
        "platform": platform,
    }


def get_account_sleep_window(uid: str, now_ts: Optional[float] = None) -> Tuple[bool, float]:
    """Returns (is_sleeping, remaining_hours) for a deterministic 5.5–7.2h daily rest window."""
    uid_s = str(uid or "0").strip()
    if uid_s == MASTER_UID_STR and os.getenv("HUMANIZE_MASTER_SLEEP", "0") != "1":
        return (False, 0.0)
    if os.getenv("HUMANIZE_DISABLE_SLEEP", "0") == "1":
        return (False, 0.0)
    t_now = float(now_ts if now_ts is not None else time.time())
    utc_day = int(t_now // 86400)
    tz_h = 1.0 + float(int(_seeded_fraction(f"sleep_tz:{uid_s}") * 9))
    base_start = 23.5 + _seeded_fraction(f"sleep_st:{uid_s}") * 2.0
    duration = 5.5 + _seeded_fraction(f"sleep_dur:{uid_s}:{utc_day}") * 1.7
    daily_shift = (_seeded_fraction(f"sleep_jit:{uid_s}:{utc_day}") * 0.90) - 0.45
    start_h = (base_start + daily_shift) % 24.0
    local_h = ((t_now / 3600.0) + tz_h) % 24.0
    elapsed = (local_h - start_h) % 24.0
    if elapsed < duration:
        return (True, round(max(0.0, duration - elapsed), 2))
    return (False, 0.0)


def is_account_sleeping(uid: str, now_ts: Optional[float] = None) -> bool:
    """Convenience boolean check for daily account rest window."""
    sleeping, _ = get_account_sleep_window(uid, now_ts=now_ts)
    return sleeping


def get_humanized_daily_ad_budget(
    uid: str,
    bot_key: str,
    server_cap: int = 150,
    now_ts: Optional[float] = None,
) -> int:
    """Returns natural daily ad cap per (UID, bot, day) well below robotic 150/150 limits."""
    uid_s = str(uid or "0").strip()
    bk = _norm_humanize_bot_key(bot_key)
    cap_i = int(server_cap or 0)
    if cap_i <= 0:
        return 0
    is_m = uid_s == MASTER_UID_STR
    t_now = float(now_ts if now_ts is not None else time.time())
    utc_day = int(t_now // 86400)
    frac = _seeded_fraction(f"ad_budget:{uid_s}:{bk}:{utc_day}")
    if bk in ("ufotrombo", "oldmanfishing", "voxelracer", "harvestrally", "layrun", "vomomtaydoi"):
        lo, hi = (24, 48) if is_m else (16, 38)
    elif bk in ("heohong", "gomxu", "mexoearn"):
        lo, hi = (14, 30) if is_m else (10, 24)
    else:
        lo, hi = (22, 46) if is_m else (18, 40)
    budget = lo + int(round(frac * (hi - lo)))
    env_max = int(os.getenv("HUMANIZE_MAX_DAILY_ADS", "0") or 0)
    if env_max > 0:
        budget = min(budget, env_max)
    return max(1, min(cap_i, budget))


def get_humanized_withdraw_threshold(
    uid: str,
    bot_key: str,
    base_min: float,
    min_mult: float = 1.35,
    max_mult: float = 2.85,
    master_min_mult: float = 1.12,
    master_max_mult: float = 1.48,
    now_ts: Optional[float] = None,
) -> float:
    """Delays withdrawals above bare-minimum (e.g. 1,350-2,850 Gems instead of 1,000)."""
    base_f = float(base_min)
    if os.getenv("HUMANIZE_DISABLE_WD_DELAY", "0") == "1":
        return base_f
    uid_s = str(uid or "0").strip()
    bk = _norm_humanize_bot_key(bot_key)
    t_now = float(now_ts if now_ts is not None else time.time())
    biweekly = int(t_now // (14 * 86400))
    frac = _seeded_fraction(f"wd_thresh:{uid_s}:{bk}:{biweekly}")
    if uid_s == MASTER_UID_STR:
        mult = master_min_mult + frac * max(0.0, master_max_mult - master_min_mult)
    else:
        mult = min_mult + frac * max(0.0, max_mult - min_mult)
    return max(base_f, round(base_f * mult, 2))


def compute_humanized_withdraw_amount(
    uid: str,
    bot_key: str,
    max_withdrawable: int,
    base_min: int,
    now_ts: Optional[float] = None,
) -> int:
    """Leaves 2%-8% natural pocket dust so withdrawals do not drain balances to exact 0."""
    max_i = int(max_withdrawable or 0)
    min_i = int(base_min or 0)
    if max_i <= min_i:
        return max_i
    uid_s = str(uid or "0").strip()
    bk = _norm_humanize_bot_key(bot_key)
    t_now = float(now_ts if now_ts is not None else time.time())
    utc_day = int(t_now // 86400)
    keep_frac = 0.02 + _seeded_fraction(f"wd_dust:{uid_s}:{bk}:{utc_day}") * 0.06
    raw_amt = int(round(max_i * (1.0 - keep_frac)))
    if raw_amt >= 1000:
        step = 10 if (utc_day % 2 == 0) else 5
        raw_amt = (raw_amt // step) * step
    return max(min_i, min(max_i, raw_amt))


def is_bot_account_retired(bot_key: str, acc: Optional[dict]) -> bool:
    """Retires #1..#51 on GomXu and genuinely banned accounts across active bots (non-banned UfoTromBo accounts remain active)."""
    bk = _norm_humanize_bot_key(bot_key)
    if not isinstance(acc, dict):
        return False
    if bk == "gomxu":
        min_idx = int(os.getenv("GOMXU_MIN_ACTIVE_INDEX", "52"))
        try:
            idx_v = int(acc.get("index") or 0)
        except Exception:
            idx_v = 0
        try:
            gold_v = int(acc.get("gomxu_gold") or 0)
        except Exception:
            gold_v = 0
        return bool(acc.get("gomxu_is_banned")) or idx_v < min_idx or gold_v < -100000
    if bk == "ufotrombo":
        min_idx = int(os.getenv("UFOTROMBO_MIN_ACTIVE_INDEX", "1"))
        try:
            idx_v = int(acc.get("index") or 0)
        except Exception:
            idx_v = 0
        return bool(acc.get("ufotrombo_is_banned")) or (min_idx > 1 and idx_v < min_idx)
    if bk == "heohong":
        return bool(acc.get("heohong_is_frozen"))
    return bool(acc.get(f"{bk}_is_banned"))


def resolve_cohort_referral_for_account(
    bot_key: str,
    acc: Optional[dict],
    all_accounts: Optional[list] = None,
    default_ref: Optional[str] = None,
    parent_override_uid: Optional[str] = None,
) -> Dict[str, Any]:
    """Resolves clean new-account cohort root/child referral attribution for GomXu & UfoTromBo."""
    bk = _norm_humanize_bot_key(bot_key)
    acc_d = acc if isinstance(acc, dict) else {}
    acc_uid = str(acc_d.get("user_id") or acc_d.get("id") or "").strip()

    if bk not in COHORT_ROUTED_BOTS:
        is_m = acc_uid == MASTER_UID_STR
        return {
            "retired": False,
            "role": "master" if is_m else "master_child",
            "parent_uid": None if is_m else MASTER_UID_STR,
            "start_param": None if is_m else default_ref,
        }

    if is_bot_account_retired(bk, acc_d):
        return {
            "retired": True,
            "role": "retired",
            "parent_uid": None,
            "start_param": None,
        }

    def _fmt(p_uid: str) -> str:
        return str(p_uid) if bk == "gomxu" else f"ref_{p_uid}"

    ov = str(
        parent_override_uid
        or os.getenv(f"{bk.upper()}_REFERRAL_PARENT_UID", "")
        or ""
    ).strip()
    if ov and ov != acc_uid and ov != MASTER_UID_STR:
        return {
            "retired": False,
            "role": "cohort_child",
            "parent_uid": ov,
            "start_param": _fmt(ov),
        }

    if acc_d.get(f"{bk}_ref_role") == "cohort_root":
        return {
            "retired": False,
            "role": "cohort_root",
            "parent_uid": None,
            "start_param": None,
        }

    pinned_parent = str(acc_d.get(f"{bk}_ref_parent_uid") or "").strip()
    all_accs_list = [a for a in (all_accounts or []) if isinstance(a, dict)]
    by_uid = {str(a.get("user_id") or a.get("id") or "").strip(): a for a in all_accs_list}
    if pinned_parent and pinned_parent != acc_uid and pinned_parent != MASTER_UID_STR:
        parent_obj = by_uid.get(pinned_parent)
        already_enrolled = bool(acc_d.get(f"{bk}_enrolled") or acc_d.get(f"{bk}_referral_bound"))
        parent_bad = bool(parent_obj and is_bot_account_retired(bk, parent_obj))
        if already_enrolled or not parent_bad:
            return {
                "retired": False,
                "role": "cohort_child",
                "parent_uid": pinned_parent,
                "start_param": _fmt(pinned_parent),
            }

    cohort_default_idx = os.getenv(f"{bk.upper()}_COHORT_START_INDEX", "52")
    min_idx = int(os.getenv(f"{bk.upper()}_MIN_ACTIVE_INDEX", cohort_default_idx) if bk == "gomxu" else cohort_default_idx)
    max_children = max(1, int(os.getenv(f"{bk.upper()}_COHORT_MAX_REFS", "10")))
    try:
        cur_idx = int(acc_d.get("index") or 999999)
    except Exception:
        cur_idx = 999999

    if bk == "ufotrombo" and cur_idx < min_idx and (acc_d.get("ufotrombo_enrolled") or acc_d.get("ufotrombo_referral_bound")):
        return {
            "retired": False,
            "role": "legacy_active",
            "parent_uid": (str(acc_d.get("ufotrombo_ref_parent_uid") or "").strip() or None),
            "start_param": None,
        }

    child_counts: Dict[str, int] = {}
    active_accs = []
    for a in all_accs_list:
        a_uid = str(a.get("user_id") or a.get("id") or "").strip()
        if not a_uid:
            continue
        p_u = str(a.get(f"{bk}_ref_parent_uid") or "").strip()
        if p_u:
            child_counts[p_u] = child_counts.get(p_u, 0) + 1
        try:
            a_idx = int(a.get("index") or 0)
        except Exception:
            a_idx = 0
        if a_idx >= min_idx and not is_bot_account_retired(bk, a):
            active_accs.append((a_idx, a_uid, a))

    active_accs.sort(key=lambda t: (t[0], t[1]))
    for a_idx, cand_uid, a_obj in active_accs:
        if cand_uid == acc_uid:
            continue
        is_explicit_root = a_obj.get(f"{bk}_ref_role") == "cohort_root"
        is_implicit_root = (not a_obj.get(f"{bk}_ref_parent_uid")) and (a_idx < cur_idx)
        if (is_explicit_root or is_implicit_root) and child_counts.get(cand_uid, 0) < max_children:
            return {
                "retired": False,
                "role": "cohort_child",
                "parent_uid": cand_uid,
                "start_param": _fmt(cand_uid),
            }

    return {
        "retired": False,
        "role": "cohort_root",
        "parent_uid": None,
        "start_param": None,
    }
