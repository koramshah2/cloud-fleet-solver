#!/usr/bin/env python3
"""
chickenland_miner.py
=============================================================================
CHICKEN LAND AUTONOMOUS MINING & FARMING ENGINE FOR AAA AUTO FLEET
=============================================================================
Manages autonomous farming for Chicken Land (@ChickenLandBot / tgcloud.ai app 8968434282):
- TMA Authorization (Base64 encoded initData)
- Read-only human verification status check (no runtime CAPTCHA bypass)
- Daily checkin claiming & streak progression
- Task sweeping (channel, payments, news, promo, partner reactions)
- Egg collection & selling (/api/sell)
- Autonomous hen purchasing (flock expansion)
- Basket storage upgrades
- Referral commission claiming (/api/ref/claim)
=============================================================================
"""

import os
import sys
import json
import math
import random
import time
import base64
import urllib.parse
import urllib.request
import urllib.error

try:
    from humanize import get_humanized_headers
except ImportError:
    def get_humanized_headers(uid: str, auth_token: str = None, auth_prefix: str = "TMA") -> dict:
        h = {"User-Agent": "Mozilla/5.0 (Linux; Android 14; Mobile) AppleWebKit/537.36"}
        if auth_token:
            h["Authorization"] = f"{auth_prefix} {auth_token}"
        return h
from typing import Dict, Any, Optional, List


def eval_chickenland_withdrawal_gate(wi_d: Dict[str, Any]) -> Dict[str, Any]:
    """Evaluate Chicken Land /api/withdraw/info eligibility under strict Zero-Deposit policy.

    New accounts with freeLock.stage=='first' withdraw only the exact first-test eggs (15 eggs).
    Accounts with freeLock.stage=='min' wait passively until eggs >= $1.00 USD / freeLock.gram (0 deposits).
    """
    if not isinstance(wi_d, dict):
        return {"eligible": False, "cooldown": False, "stage": "unknown", "reason": "invalid_payload"}

    used_today = int(wi_d.get("usedToday", 0) or 0)
    next_at = int(wi_d.get("nextAt", 0) or 0)
    now_ms = int(wi_d.get("now", 0) or int(time.time() * 1000))
    cooldown = bool(used_today > 0 and next_at > 0 and now_ms < next_at)

    free_lock = wi_d.get("freeLock") if isinstance(wi_d.get("freeLock"), dict) else {}
    stage = str(free_lock.get("stage") or "unlocked")
    egg_usd = float(wi_d.get("eggUsd") or 0.00000694444444444)
    price = float(wi_d.get("price") or 1.0)
    first_cfg = wi_d.get("first") if isinstance(wi_d.get("first"), dict) else {}
    user = wi_d.get("user") if isinstance(wi_d.get("user"), dict) else {}
    egg_bal = int(user.get("eggBal", 0) or 0)
    nest_eggs = int(user.get("eggs", 0) or 0)

    if stage == "verify":
        req_gram = float(free_lock.get("gram") or 1.0)
        req_usd = max(1.0, req_gram * price)
        min_eggs = int(math.ceil(req_usd / egg_usd)) if egg_usd > 0 else 144000
        return {
            "eligible": False,
            "cooldown": cooldown,
            "stage": "verify",
            "egg_bal": egg_bal,
            "nest_eggs": nest_eggs,
            "min_eggs": min_eggs,
            "withdraw_eggs": 0,
            "need_sell": False,
            "bridge_min": 0,
            "egg_usd": egg_usd,
            "price": price,
            "threshold_gram": req_gram,
            "reason": "freeLock_verify_no_deposit",
        }

    # Upstream deposit lock gate (depLock: {"need": 3, "dep": 0, "missing": 3}) — strict Zero-Deposit policy
    dep_lock = wi_d.get("depLock") if isinstance(wi_d.get("depLock"), dict) else {}
    dep_missing = float(dep_lock.get("missing") or 0.0)
    if dep_missing > 0.0:
        min_usd = float(wi_d.get("minUsd") or 0.1053)
        threshold_gram = round(min_usd / price, 4) if price > 0 else round(min_usd, 4)
        min_eggs = int(math.ceil(min_usd / egg_usd)) if egg_usd > 0 else 15164
        return {
            "eligible": False,
            "cooldown": cooldown,
            "stage": "dep_lock",
            "egg_bal": egg_bal,
            "nest_eggs": nest_eggs,
            "min_eggs": min_eggs,
            "withdraw_eggs": 0,
            "need_sell": False,
            "bridge_min": 0,
            "egg_usd": egg_usd,
            "price": price,
            "threshold_gram": threshold_gram,
            "dep_missing": dep_missing,
            "reason": "deposit_locked",
        }

    if stage == "first" or first_cfg.get("on"):
        stage = "first"
        first_eggs = int(first_cfg.get("eggs") or 15)
        threshold_gram = float(first_cfg.get("gram") or free_lock.get("firstGram") or 0.0001)
        min_eggs = first_eggs
        withdraw_eggs = first_eggs
        bridge_min = first_eggs
    elif stage == "min":
        req_gram = float(free_lock.get("gram") or 1.0)
        req_usd = max(1.0, req_gram * price)
        threshold_gram = req_gram
        min_eggs = int(math.ceil(req_usd / egg_usd)) if egg_usd > 0 else 144000
        withdraw_eggs = egg_bal
        bridge_min = 250
    else:
        stage = "unlocked"
        min_usd = float(wi_d.get("minUsd") or 0.1053)
        threshold_gram = round(min_usd / price, 4) if price > 0 else round(min_usd, 4)
        min_eggs = int(math.ceil(min_usd / egg_usd)) if egg_usd > 0 else 15164
        withdraw_eggs = egg_bal
        bridge_min = 250

    if cooldown:
        return {
            "eligible": False,
            "cooldown": True,
            "stage": stage,
            "egg_bal": egg_bal,
            "nest_eggs": nest_eggs,
            "min_eggs": min_eggs,
            "withdraw_eggs": 0,
            "need_sell": False,
            "bridge_min": bridge_min,
            "egg_usd": egg_usd,
            "price": price,
            "threshold_gram": threshold_gram,
            "reason": "cooldown_active",
        }

    if (egg_bal + nest_eggs) < min_eggs:
        return {
            "eligible": False,
            "cooldown": False,
            "stage": stage,
            "egg_bal": egg_bal,
            "nest_eggs": nest_eggs,
            "min_eggs": min_eggs,
            "withdraw_eggs": 0,
            "need_sell": False,
            "bridge_min": bridge_min,
            "egg_usd": egg_usd,
            "price": price,
            "threshold_gram": threshold_gram,
            "reason": f"accumulating_{stage}",
        }

    need_sell = bool(nest_eggs > 0)
    return {
        "eligible": True,
        "cooldown": False,
        "stage": stage,
        "egg_bal": egg_bal,
        "nest_eggs": nest_eggs,
        "min_eggs": min_eggs,
        "withdraw_eggs": withdraw_eggs,
        "need_sell": need_sell,
        "bridge_min": bridge_min,
        "egg_usd": egg_usd,
        "price": price,
        "threshold_gram": threshold_gram,
        "reason": f"ready_{stage}",
    }


def should_reinvest_chickenland_eggs(wi_d: Dict[str, Any]) -> bool:
    """
    Returns True ONLY when Chicken Land withdrawals are NOT unlocked (stage in ('dep_lock', 'min')).
    Preserves 100% of eggs on UNLOCKED accounts, 'first' micro-payout accounts, and near-unlocked accounts (dep_missing <= 0.05).
    """
    gate = eval_chickenland_withdrawal_gate(wi_d)
    stage = str(gate.get("stage") or "")
    if stage == "min":
        return True
    if stage == "dep_lock":
        return float(gate.get("dep_missing") or 0.0) > 0.05
    return False


class ChickenLandMiner:
    API_RPC = "https://app8968434282.tgcloud.ai/api/rpc"
    
    def __init__(self, init_data: str, user_id: Optional[str] = None):
        """
        Initializes miner with Telegram WebApp initData string or TMA base64 token.
        """
        self.user_id = str(user_id) if user_id else ""
        if init_data.startswith("TMA "):
            self.b64_token = init_data[4:].strip()
            self.raw_init_data = ""
        elif "%3D" in init_data or "query_id=" in init_data or "user=" in init_data:
            # Check if URL decoded or needs decoding
            if ("=" not in init_data) or ("user%3D" in init_data) or ("query_id%3D" in init_data) or ("auth_date%3D" in init_data):
                decoded = urllib.parse.unquote(init_data)
            else:
                decoded = init_data
            self.raw_init_data = decoded
            self.b64_token = base64.b64encode(decoded.encode("utf-8")).decode("utf-8")
        else:
            # Assume already base64 encoded
            self.b64_token = init_data.strip()
            self.raw_init_data = ""
            
    def rpc(self, path: str, body: Optional[Dict[str, Any]] = None, timeout: int = 15, retries: int = 3) -> Dict[str, Any]:
        """Executes a JSON-RPC request to the Chicken Land serverless cloud with transient 5xx/network backoff."""
        payload = {
            "method": "POST" if body is not None else "GET",
            "path": path,
            "body": body if body is not None else {}
        }
        data_bytes = json.dumps(payload).encode("utf-8")
        h = get_humanized_headers(self.user_id or "6727787768", auth_token=self.b64_token, auth_prefix="TMA")
        h["Content-Type"] = "application/json"
        h["Origin"] = "https://app8968434282.tgcloud.ai"
        h["Referer"] = "https://app8968434282.tgcloud.ai/"
        last_err: Dict[str, Any] = {"ok": False, "error_code": 0, "description": "Request failed"}
        for attempt in range(max(1, int(retries))):
            req = urllib.request.Request(
                self.API_RPC,
                data=data_bytes,
                headers=h,
                method="POST"
            )
            try:
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    return json.loads(resp.read().decode("utf-8"))
            except urllib.error.HTTPError as e:
                try:
                    err_body = json.loads(e.read().decode("utf-8"))
                except Exception:
                    err_body = {"ok": False, "error_code": e.code, "description": str(e)}
                last_err = err_body
                if e.code in (429, 500, 502, 503, 504) and attempt < retries - 1:
                    time.sleep(0.8 * (attempt + 1) + random.uniform(0.15, 0.45))
                    continue
                return err_body
            except Exception as e:
                last_err = {"ok": False, "error_code": 0, "description": str(e)}
                if attempt < retries - 1:
                    time.sleep(0.8 * (attempt + 1) + random.uniform(0.15, 0.45))
                    continue
                return last_err
        return last_err

    def get_config(self) -> Dict[str, Any]:
        """Fetches game configuration, prices, and limits."""
        return self.rpc("/api/config")

    def get_profile(self, ref: str = "12668") -> Dict[str, Any]:
        """Fetches user profile, inventory, and stats."""
        return self.rpc("/api/me", {"ref": ref, "lang": "en"})

    def get_withdraw_info(self) -> Dict[str, Any]:
        """Fetches live Chicken Land withdrawal eligibility, locks, and egg balance."""
        return self.rpc("/api/withdraw/info")

    def ensure_human(self) -> bool:
        """Read-only check of human verification status without automated CAPTCHA bypass."""
        prof = self.get_profile()
        user = (prof.get("result") or {}).get("user") or {}
        return bool(user.get("human"))

    def claim_welcome(self) -> Dict[str, Any]:
        """Claims initial 1,000 welcome coins if uncollected."""
        return self.rpc("/api/welcome", {})

    def collect_and_sell(self) -> Dict[str, Any]:
        """Collects produced eggs and sells them for coins/egg balance."""
        return self.rpc("/api/sell", {})

    def reinvest_eggs(self, eggs: Optional[int] = None, force: bool = False) -> Dict[str, Any]:
        """
        Converts eggs -> coins (+20% bonus) ONLY when withdrawals are NOT unlocked (stage in ('dep_lock', 'min')).
        Strictly preserves 100% of eggs on UNLOCKED accounts and 'first' payout-pending accounts.
        """
        wi_resp = self.get_withdraw_info()
        wi_d = (wi_resp.get("result") or {}) if isinstance(wi_resp, dict) and wi_resp.get("ok") else {}
        if not force and not should_reinvest_chickenland_eggs(wi_d):
            return {"ok": False, "description": "Egg reinvestment blocked: account unlocked or near-unlocked/first stage", "reinvested": 0}
        cur_eggs = int(eggs if eggs is not None else (((wi_d.get("user") or {}).get("eggBal")) or 0))
        if cur_eggs < 1000:
            return {"ok": False, "description": "Below 1000 egg reinvest minimum", "reinvested": 0}
        res = self.rpc("/api/reinvest", {"eggs": int(cur_eggs)})
        if isinstance(res, dict) and res.get("ok"):
            try:
                self.rpc("/api/task", {"id": "dreinvest"})
            except Exception:
                pass
        return res

    def claim_prizes(self) -> List[Dict[str, Any]]:
        """Claims any pending event, promotion or seasonal prizes."""
        claimed = []
        try:
            prof = self.get_profile()
            user = prof.get("result", {}).get("user", {})
            prizes = user.get("prizes", [])
            for p in prizes:
                pid = p.get("id")
                if pid:
                    r = self.rpc("/api/prize/claim", {"id": pid})
                    if r.get("ok"):
                        claimed.append(p)
        except Exception:
            pass
        return claimed

    def claim_daily(self) -> Dict[str, Any]:
        """Claims daily checkin coins."""
        return self.rpc("/api/task", {"id": "daily"})

    def claim_referrals(self) -> Dict[str, Any]:
        """Claims pending referral commission coins."""
        return self.rpc("/api/ref/claim", {})

    def check_promo(self, code: str) -> Dict[str, Any]:
        """Checks if a promo code is valid and available."""
        return self.rpc("/api/promo/check", {"code": code.strip()})

    def redeem_promo(self, code: str) -> Dict[str, Any]:
        """Redeems promo code for coins."""
        return self.rpc("/api/promo", {"code": code.strip()})

    def auto_redeem_channel_promos(self) -> List[str]:
        """Automatically scrapes https://t.me/ChickenLandCodes and redeems active codes for this account."""
        claimed = []
        try:
            from chickenland_promo_sniper import (
                fetch_channel_codes, redis_command,
                is_code_exhausted, mark_code_exhausted, is_code_claimed,
                EXHAUSTED_CODES
            )
            channel_codes = fetch_channel_codes()
            for it in channel_codes:
                code = it.get("code")
                if not code or it.get("is_exhausted") or code in EXHAUSTED_CODES or is_code_exhausted(code):
                    continue
                # Check if this specific account already claimed this code
                if self.user_id:
                    already = redis_command("SISMEMBER", f"chickenland:claimed:{self.user_id}", code)
                    if already == 1:
                        continue
                r = self.redeem_promo(code)
                desc = str(r.get("description", "")).lower()
                param_code = str((r.get("parameters") or {}).get("code", "")).upper()
                if r.get("ok"):
                    claimed.append(code)
                    if self.user_id:
                        redis_command("SADD", f"chickenland:claimed:{self.user_id}", code)
                elif "already" in desc or "claimed" in desc or param_code == "ALREADY_CLAIMED":
                    # User already claimed this code in previous run
                    if self.user_id:
                        redis_command("SADD", f"chickenland:claimed:{self.user_id}", code)
                elif param_code in ("PROMO_USED", "PROMO_FULL", "PROMO_EXPIRED", "PROMO_BAD") or "expired" in desc or "limit" in desc or "exhaust" in desc:
                    # Globally exhausted code - mark across fleet immediately
                    mark_code_exhausted(code)
                    EXHAUSTED_CODES.add(code)
        except Exception:
            pass
        return claimed

    def buy_hens(self, breed: str = "basic", max_count: int = 10) -> int:
        """Buys hens of specified breed if coins are available (Fleet-wide across all accounts)."""
        prof = self.get_profile()
        user = prof.get("result", {}).get("user", {})
        coins = user.get("coins", 0)
        hen_cost = 1000 # Basic hen cost
        if coins < hen_cost:
            return 0
        
        can_buy = min(int(coins // hen_cost), max_count)
        if can_buy <= 0:
            return 0
            
        res = self.rpc("/api/buy", {"breed": breed, "n": can_buy})
        if res.get("ok"):
            return can_buy
        return 0

    def upgrade_basket(self) -> bool:
        """Upgrades basket capacity if affordable (Fleet-wide across all accounts)."""
        prof = self.get_profile()
        user = prof.get("result", {}).get("user", {})
        coins = user.get("coins", 0)
        lvl = user.get("basketLevel", 0)
        cfg = self.get_config().get("result", {})
        basket_cfg = cfg.get("basket", [])
        if lvl + 1 < len(basket_cfg):
            next_cost = basket_cfg[lvl + 1].get("cost", 999999)
            if coins >= next_cost:
                res = self.rpc("/api/upgrade", {})
                return bool(res.get("ok"))
        return False

    def claim_tasks(self) -> Dict[str, Any]:
        """Sweeps and claims available one-time, daily, custom, and partner tasks dynamically."""
        cfg_resp = self.get_config()
        cfg = (cfg_resp.get("result") or {}) if cfg_resp.get("ok") else {}
        tasks_resp = self.rpc("/api/tasks")
        if not tasks_resp.get("ok"):
            return {"claimed": []}

        res = tasks_resp.get("result", {}) or {}
        prof = self.get_profile()
        user = (prof.get("result", {}) or {}).get("user", {}) or {}
        completed_tasks = set(user.get("tasks", []) or [])
        completed_day = set(user.get("dayTasks", []) or [])
        claimed = []

        # 1. Dynamic one-time tasks from /api/config (skip boost/boostpay requiring Telegram Premium boost)
        invites_cnt = int(res.get("invites") or 0)
        once_waits = {}
        once_ids = []
        for ot in cfg.get("tasks") or []:
            if isinstance(ot, dict) and ot.get("kind") == "once" and ot.get("id"):
                tid = str(ot["id"])
                if tid in ("boost", "boostpay"):
                    continue
                need = int(ot.get("need") or 0)
                if need > 0 and invites_cnt < need:
                    continue
                once_ids.append(tid)
                once_waits[tid] = int(ot.get("wait") or 0)
        if not once_ids:
            once_ids = ["channel", "payments", "chat", "x"]
            once_waits = {"x": 15, "chat": 8, "payments": 8}

        for tid in once_ids:
            if tid not in completed_tasks:
                self.rpc("/api/task/open", {"id": tid})
                w_s = int(once_waits.get(tid, 1) or 1)
                time.sleep(min(max(1.5, w_s + 1.5), 20.0))
                r = self.rpc("/api/task", {"id": tid}, timeout=20)
                if r.get("ok"):
                    claimed.append(tid)

        # 2. Daily tasks (skip dreinvest per Egg Preservation Directive and dname per Rule 15)
        day_info = res.get("day", {}) or {}
        day_coins = day_info.get("coins") or {
            "dnews": 20, "dpay": 20, "dpromo": 20, "dinvite": 50, "dbuy": 500
        }
        day_gates = {
            "dinvite": bool(day_info.get("invited")),
            "dbuy": bool(day_info.get("bought")),
        }
        day_waits = {"dpay": 8}
        for tid in day_coins:
            if tid in ("dreinvest", "dname") or tid in completed_day:
                continue
            if tid in day_gates and not day_gates[tid]:
                continue
            if tid != "dbuy":
                self.rpc("/api/task/open", {"id": tid})
                time.sleep(max(1.5, int(day_waits.get(tid, 1)) + 1.0))
            r = self.rpc("/api/task", {"id": tid})
            if r.get("ok"):
                claimed.append(tid)

        # 3. Custom tasks
        custom = res.get("custom", []) or []
        for c in custom:
            cid = str(c.get("id") or "")
            if cid and cid not in completed_tasks:
                wait_s = int(c.get("wait") or 5)
                if wait_s > 25:
                    continue
                self.rpc("/api/task/open", {"id": cid})
                time.sleep(min(max(1.5, wait_s + 1.5), 25.0))
                r = self.rpc("/api/task", {"id": cid}, timeout=20)
                if r.get("ok"):
                    claimed.append(cid)

        # 4. Sponsored Tasks (Zero verification: Tap open -> wait timer -> claim without joining channels/bots)
        partner = res.get("partner", {}) or {}
        if not partner.get("lock"):
            p_items = partner.get("items", []) or []
            if p_items:
                for pit in p_items:
                    if pit.get("id"):
                        self.rpc("/api/partner/open", {"id": pit.get("id")})
                max_w = max([int(pit.get("wait", 5) or 5) for pit in p_items] or [5])
                time.sleep(min(max_w + 2.0, 20.0))
                for pit in p_items:
                    if pit.get("id"):
                        r_p = self.rpc("/api/partner/claim", {"id": pit.get("id")})
                        if r_p.get("ok"):
                            rew = r_p.get("result", {}).get("coins", pit.get("coins", 0))
                            claimed.append(f"{pit.get('title', 'sponsored')} (+{rew} coins)")

        return {"claimed": claimed}

    def run_farming_cycle(self, ref: str = "12668") -> Dict[str, Any]:
        """
        Executes a complete autonomous farming cycle for this account:
        1. Auth & Profile
        2. Ensure Human / Captcha
        3. Claim Welcome if needed
        4. Claim Daily Checkin
        5. Collect and Sell Eggs
        6. Sweep Tasks
        7. Claim Referral Rewards
        8. Buy Hens if affordable
        9. Upgrade Basket if affordable
        """
        cycle_report = {
            "user_id": self.user_id,
            "status": "success",
            "eggs_collected": 0,
            "coins_earned": 0,
            "hens_bought": 0,
            "tasks_claimed": [],
            "daily_claimed": False,
            "ref_claimed": False,
            "basket_upgraded": False
        }
        
        # Step 1: Initial profile & ref bind
        prof = self.get_profile(ref=ref)
        if not prof.get("ok"):
            cycle_report["status"] = "failed"
            cycle_report["error"] = prof.get("description", "Auth failed")
            return cycle_report
            
        user = prof.get("result", {}).get("user", {})
        cycle_report["name"] = user.get("name")
        cycle_report["num"] = user.get("num")
        
        # Step 2: Ensure human
        if not user.get("human"):
            if self.ensure_human():
                time.sleep(1)
            
        # Step 3: Welcome bonus
        if not user.get("welcome"):
            w_res = self.claim_welcome()
            if not w_res.get("ok"):
                # If captcha needed, retry human then welcome
                self.ensure_human()
                time.sleep(1)
                self.claim_welcome()
            
        # Step 4: Daily checkin
        daily_res = self.claim_daily()
        if daily_res.get("ok"):
            cycle_report["daily_claimed"] = True
            
        # Step 5: Humanized Egg Harvesting & Selling (handles both 4-hen small baskets and large coops)
        basket_eggs = int(user.get("eggs", 0) or 0)
        rate = float(user.get("rate", 0) or 0)
        basket_lvl = int(user.get("basketLevel", 0) or 0)
        basket_hours = int(user.get("basketHours") or (8 + (basket_lvl * 4)))
        capacity = max(64, int(user.get("basket") or (rate * basket_hours)))

        last_sell_ts = 0
        try:
            from turso_mesh import turso_get
            ls_val = turso_get(f"chickenland:last_sell:{self.user_id}")
            if ls_val:
                last_sell_ts = int(ls_val)
        except Exception:
            pass

        now_ts = int(time.time())
        time_elapsed = now_ts - last_sell_ts
        half_cap = max(32, int(capacity * 0.50))
        quarter_cap = max(20, int(capacity * 0.25))

        should_harvest = False
        if (
            (basket_eggs >= half_cap)
            or (time_elapsed >= 10800 and basket_eggs >= quarter_cap)
            or (cycle_report.get("daily_claimed") and time_elapsed >= 7200 and basket_eggs >= quarter_cap)
        ):
            should_harvest = True

        if should_harvest:
            sell_res = self.collect_and_sell()
            if sell_res.get("ok"):
                cycle_report["eggs_collected"] = sell_res.get("result", {}).get("eggs", 0)
                cycle_report["coins_earned"] = sell_res.get("result", {}).get("coins", 0)
                try:
                    from turso_mesh import turso_set
                    turso_set(f"chickenland:last_sell:{self.user_id}", now_ts)
                except Exception:
                    pass
        else:
            cycle_report["eggs_collected"] = 0
            cycle_report["coins_earned"] = 0

        # Step 5.5: Claim any seasonal or promotion prizes (Zero balance conversion)
        prizes_claimed = self.claim_prizes()
        cycle_report["prizes_claimed"] = [p.get("id") for p in prizes_claimed]
            
        # Step 6: Sweep tasks (now automatically claims dreinvest +100 coins)
        tasks_res = self.claim_tasks()
        cycle_report["tasks_claimed"] = tasks_res.get("claimed", [])
        
        # Step 6.5: Auto-redeem active promo codes from @ChickenLandCodes
        promos_claimed = self.auto_redeem_channel_promos()
        cycle_report["promos_claimed"] = promos_claimed

        # Step 7: Claim referrals
        ref_res = self.claim_referrals()
        if ref_res.get("ok") and ref_res.get("result", {}).get("coins", 0) > 0:
            cycle_report["ref_claimed"] = True
            cycle_report["ref_coins"] = ref_res.get("result", {}).get("coins", 0)
            
        # Step 8: Upgrade basket if affordable
        upgraded = self.upgrade_basket()
        cycle_report["basket_upgraded"] = upgraded

        # Step 8.5: Reinvest eggs -> coins (+20%) ONLY on locked accounts (NEVER unlocked or first stage)
        try:
            wi_pre = self.get_withdraw_info()
            w_res = (wi_pre.get("result") or {}) if isinstance(wi_pre, dict) and wi_pre.get("ok") else {}
            if should_reinvest_chickenland_eggs(w_res):
                sell_re = self.collect_and_sell()
                eb_now = int((((sell_re.get("result") or {}).get("user") or {}).get("eggBal")) or (((w_res.get("user") or {}).get("eggBal")) or 0))
                if eb_now >= 1000:
                    ri_out = self.reinvest_eggs(eggs=eb_now, force=True)
                    cycle_report["reinvested_eggs"] = eb_now if (isinstance(ri_out, dict) and ri_out.get("ok")) else 0
        except Exception:
            pass

        # Step 9: Buy hens
        hens = self.buy_hens(max_count=100)
        cycle_report["hens_bought"] = hens
        
        # Final status
        final_prof = self.get_profile()
        final_user = final_prof.get("result", {}).get("user", {})
        cycle_report["final_coins"] = final_user.get("coins", 0)
        cycle_report["final_hens"] = final_user.get("hens", 0)
        cycle_report["final_rate"] = final_user.get("rate", 0)
        cycle_report["final_egg_bal"] = final_user.get("eggBal", 0)
        cycle_report["withdrawn_usd"] = final_user.get("withdrawnUsd", 0)
        
        return cycle_report

def load_fleet_chickenland_tokens() -> Dict[str, Dict[str, Any]]:
    """Loads Chicken Land tokens across all fleet accounts, prioritizing Upstash Redis."""
    base_dir = os.path.dirname(os.path.abspath(__file__))
    accs_file = os.path.join(base_dir, "accounts.json")
    names = {}
    if os.path.exists(accs_file):
        try:
            with open(accs_file, "r", encoding="utf-8") as f:
                for a in json.load(f):
                    uid = str(a.get("user_id", ""))
                    if uid:
                        names[uid] = a.get("name", f"Account {uid}")
        except Exception:
            pass

    tokens_map = {}
    try:
        from turso_mesh import turso_get
        res = turso_get("miniapp_tokens")
        if not res:
            res = turso_get("fleet:tokens_state")
        if res:
            raw_toks = json.loads(res) if isinstance(res, str) else res
            while isinstance(raw_toks, str):
                try:
                    raw_toks = json.loads(raw_toks)
                except Exception:
                    break
            if isinstance(raw_toks, dict):
                for uid, toks in raw_toks.items():
                    if str(uid) == "8881914294" or "nancy" in str(names.get(str(uid), "")).lower():
                        continue
                    c_tok = (toks.get("chickenland_init_data") or toks.get("chicken_init_data")) if isinstance(toks, dict) else None
                    if c_tok:
                        tokens_map[str(uid)] = {
                            "user_id": str(uid),
                            "name": names.get(str(uid), f"Account {uid}"),
                            "token": c_tok
                        }
    except Exception:
        pass

    # Fallback to local tokens files and accounts.json
    for fpath in ["fleet_miniapp_tokens.json", "miniapp_tokens.json"]:
        full_p = os.path.join(base_dir, fpath)
        if os.path.exists(full_p):
            try:
                with open(full_p, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    while isinstance(data, str):
                        try:
                            data = json.loads(data)
                        except Exception:
                            break
                    if isinstance(data, dict):
                        for uid, toks in data.items():
                            if str(uid) == "8881914294" or "nancy" in str(names.get(str(uid), "")).lower():
                                continue
                            c_tok = (toks.get("chickenland_init_data") or toks.get("chicken_init_data")) if isinstance(toks, dict) else None
                            if c_tok and str(uid) not in tokens_map:
                                tokens_map[str(uid)] = {
                                    "user_id": str(uid),
                                    "name": names.get(str(uid), f"Account {uid}"),
                                    "token": c_tok
                                }
            except Exception:
                pass

    if os.path.exists(accs_file):
        try:
            with open(accs_file, "r", encoding="utf-8") as f:
                for a in json.load(f):
                    uid = str(a.get("user_id", ""))
                    if uid == "8881914294" or "nancy" in str(names.get(str(uid), "")).lower():
                        continue
                    c_tok = a.get("chickenland_init_data") or a.get("chicken_init_data")
                    if uid and c_tok and uid not in tokens_map:
                        tokens_map[uid] = {
                            "user_id": uid,
                            "name": names.get(uid, f"Account {uid}"),
                            "token": c_tok
                        }
        except Exception:
            pass

    # Cloudflare Edge Mesh High-Reliability Fallback (Guarantees all 23 accounts in cloud)
    if len(tokens_map) < 20:
        cf_endpoints = [
            "https://restore-agy.agorameet.workers.dev/api/miniapp/tokens",
            "https://restore-agy.aaaai2.workers.dev/api/miniapp/tokens",
            "https://restore-agy.aaa-bot.workers.dev/api/miniapp/tokens"
        ]
        cf_sec = os.getenv("SECRET_KEY", "").strip() or os.getenv("CF_SECRET_KEY", "").strip()
        cf_hdrs = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
        if cf_sec:
            cf_hdrs["Authorization"] = f"Bearer {cf_sec}"
        for cf_url in cf_endpoints:
            try:
                cf_req = urllib.request.Request(cf_url, headers=cf_hdrs)
                with urllib.request.urlopen(cf_req, timeout=4) as cf_r:
                    if cf_r.status == 200:
                        cf_data = json.loads(cf_r.read().decode("utf-8"))
                        tok_dict = cf_data.get("tokens", cf_data)
                        if isinstance(tok_dict, dict):
                            for uid, toks in tok_dict.items():
                                if not toks or not isinstance(toks, dict):
                                    continue
                                c_tok = toks.get("chickenland_init_data") or toks.get("chicken_init_data")
                                if c_tok and str(uid) not in tokens_map:
                                    tokens_map[str(uid)] = {
                                        "user_id": str(uid),
                                        "name": names.get(str(uid), f"Account {uid}"),
                                        "token": c_tok
                                    }
                            if len(tokens_map) >= 20:
                                break
            except Exception:
                pass

    return tokens_map


def update_accounts_json_chickenland(uid: str, hens: int, rate: int, coins: int):
    """Updates Chicken Land stats for an account in accounts.json."""
    base_dir = os.path.dirname(os.path.abspath(__file__))
    accs_file = os.path.join(base_dir, "accounts.json")
    if not os.path.exists(accs_file):
        return
    try:
        with open(accs_file, "r", encoding="utf-8") as f:
            accs = json.load(f)
        modified = False
        for a in accs:
            if str(a.get("user_id")) == str(uid):
                a["chickenland_hens"] = hens
                a["chickenland_rate"] = rate
                a["chickenland_coins"] = coins
                modified = True
                break
        if modified:
            with open(accs_file, "w", encoding="utf-8") as f:
                json.dump(accs, f, indent=2, ensure_ascii=False)
    except Exception:
        pass


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Chicken Land Autonomous Mining & Farming Engine")
    parser.add_argument("--all", action="store_true", help="Farm all available fleet accounts sequentially")
    parser.add_argument("--uid", type=str, default=None, help="Farm a specific account user ID")
    args = parser.parse_args()

    fleet_tokens = load_fleet_chickenland_tokens()
    if not fleet_tokens:
        print("❌ No Chicken Land tokens found in Redis or local token files.")
        sys.exit(1)

    print(f"🐔 Chicken Land Engine: Loaded {len(fleet_tokens)} fleet accounts.")

    if args.uid:
        item = fleet_tokens.get(str(args.uid))
        if not item:
            print(f"❌ User ID {args.uid} not found in available Chicken Land tokens.")
            sys.exit(1)
        print(f"▶️ Farming Account {item['name']} ({args.uid})...")
        miner = ChickenLandMiner(item["token"], user_id=args.uid)
        rep = miner.run_farming_cycle()
        update_accounts_json_chickenland(args.uid, rep.get("final_hens", 0), rep.get("final_rate", 0), rep.get("final_coins", 0))
        print(json.dumps(rep, indent=2))

    elif args.all:
        print(f"🚀 Running autonomous farming cycle across all {len(fleet_tokens)} fleet accounts...")
        totals = {"hens": 0, "eggs": 0, "coins": 0, "promos": 0}
        for idx, (uid, item) in enumerate(fleet_tokens.items(), 1):
            name = item["name"]
            print(f"[{idx}/{len(fleet_tokens)}] 🐣 Farming {name} ({uid})...", end=" ", flush=True)
            miner = ChickenLandMiner(item["token"], user_id=uid)
            rep = miner.run_farming_cycle()
            h = rep.get("final_hens", 0)
            c = rep.get("final_coins", 0)
            r = rep.get("final_rate", 0)
            p = len(rep.get("promos_claimed", []))
            totals["hens"] += h
            totals["coins"] += c
            totals["promos"] += p
            update_accounts_json_chickenland(uid, h, r, c)
            print(f"✅ Hens: {h} | Coins: {c} | Rate: {r}/h | Promos: {p}")
            time.sleep(1.2)
        print(f"\n🎉 Fleet Cycle Complete: Total Hens: {totals['hens']} | Total Coins: {totals['coins']:,} | Promos Claimed: {totals['promos']}")

    else:
        # Test on first account
        first_uid, first_item = next(iter(fleet_tokens.items()))
        print(f"▶️ Test run on Account {first_item['name']} ({first_uid})...")
        miner = ChickenLandMiner(first_item["token"], user_id=first_uid)
        rep = miner.run_farming_cycle()
        update_accounts_json_chickenland(first_uid, rep.get("final_hens", 0), rep.get("final_rate", 0), rep.get("final_coins", 0))
        print(json.dumps(rep, indent=2))
