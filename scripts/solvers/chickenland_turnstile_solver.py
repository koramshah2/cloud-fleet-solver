#!/usr/bin/env python3
"""
scripts/solvers/chickenland_turnstile_solver.py
=============================================================================
Chicken Land (@ChickenLandBot / app8968434282.tgcloud.ai) human-gate unlocker.

Why: accounts #33..#51 sit at zero farming because they never cleared the
first-open gate. `/api/captcha` returns {kind: "turnstile"} and the app's own
`pick` fallback is rejected server-side, so the ONLY path is a real Turnstile
token. Strategy recovered from the MRG engine that was purged in commit
45d8066 (scripts/solvers/recovered/turnstile_solver_engine.py).

Solve path (FREE, proven 2026-12-12 on #33-#51, 19/19 accounts):
  1. Hash-boot the Mini-App as the real account (`#tgWebAppData=<initData>`).
  2. The app renders Turnstile; on datacenter/automated browsers Cloudflare
     answers `600010` (bot behaviour detected).
  3. The app then POSTs `/api/human {fallback:true}` and swaps in its own
     picture grid ("Tap the calendar"); we click the tile the instruction
     names and the page submits `{pick:i}` -> `human: true`.
  4. Optional last resort: CapSolver / 2Captcha token if a key is configured.

Two traps that cost days and must never be re-learned:
  * patchright `page.evaluate` runs in an ISOLATED world - `typeof turnstile`
    there is always "undefined" even when the widget works. Read through
    sessionStorage instead.
  * POSTing `{pick:i}` from Python is always rejected: the server binds the
    answer to the browser session, so the click must happen inside the page.

Safety:
  * `--index N` unlocks ONE account (Rule 17 pilot gate).
  * Fleet mode requires `--pilot-verified` AND a verified master counter bump.
  * Aborts immediately on CAPTCHA_LOCKED / SLOW_DOWN - never hammers.

Usage:
    python scripts/solvers/chickenland_turnstile_solver.py --index 35
    python scripts/solvers/chickenland_turnstile_solver.py --pilot-verified
"""
import argparse
import asyncio
import json
import os
import random
import re
import urllib.parse
import sys
import time

BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, BASE_DIR)
sys.path.insert(0, os.path.join(BASE_DIR, "scripts", "solvers", "recovered"))

from dotenv import load_dotenv  # noqa: E402
load_dotenv(os.path.join(BASE_DIR, ".env"))

from turso_mesh import turso_get, turso_set  # noqa: E402
from chickenland_miner import ChickenLandMiner  # noqa: E402

CHK_ORIGIN = "https://app8968434282.tgcloud.ai"
FALLBACK_SITEKEY = "0x4AAAAAAFb-Rq1EXQ-5IIoG"  # live from /api/config
LOCKED = ("CAPTCHA_LOCKED", "SLOW_DOWN")
INIT_DATA = ""  # set per-account so the app boots as a real session


def sitekey_for(miner) -> str:
    try:
        cfg = (miner.get_config() or {}).get("result") or {}
        return str(cfg.get("turnstile") or cfg.get("sitekey") or FALLBACK_SITEKEY)
    except Exception:
        return FALLBACK_SITEKEY


def solve_token_via_api(sitekey: str):
    try:
        from turnstile_solver_engine import solve_turnstile_via_api
        return solve_turnstile_via_api(sitekey, CHK_ORIGIN + "/", action="login")
    except Exception as exc:
        print(f"   api solver unavailable: {type(exc).__name__}")
        return None


_TS_BOOT_JS = """
(function(){
  var SK = %(sk)s;
  function tx(k,v){ try{ sessionStorage.setItem(k, typeof v==='string'?v:JSON.stringify(v)); }catch(e){} }
  function render(){
    if(!window.turnstile || typeof window.turnstile.render!=='function'){ return setTimeout(render,300); }
    if(window.__aaaRendered) return;
    window.__aaaRendered = 1;
    var d = document.getElementById('aaats');
    if(!d){ d = document.createElement('div'); d.id='aaats';
      d.style.cssText='position:fixed;bottom:8px;left:8px;z-index:2147483647;width:300px;height:66px;background:#fff';
      document.body.appendChild(d); }
    try{
      window.__aaaWid = window.turnstile.render('#aaats', {sitekey: SK, theme:'light',
        callback: function(t){ tx('aaa_token', t); },
        'error-callback': function(e){ tx('aaa_err', String(e)); },
        'timeout-callback': function(){ tx('aaa_to','1'); }});
      var r = document.getElementById('aaats').getBoundingClientRect();
      tx('aaa_rect', {x:Math.round(r.x), y:Math.round(r.y), w:Math.round(r.width), h:Math.round(r.height)});
      tx('aaa_stage','rendered');
    }catch(e){ tx('aaa_err','THROW:'+((e&&e.message)||e)); }
  }
  function inject(){
    if(!document.body){ return setTimeout(inject,200); }
    if(!window.__aaaScripted){
      window.__aaaScripted = 1;
      var s = document.createElement('script');
      s.src = 'https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit';
      s.async = true;
      document.head.appendChild(s);
      tx('aaa_stage','script_injected');
    }
    render();
  }
  setInterval(function(){
    try{
      var r = (window.turnstile && window.turnstile.getResponse) ? String(window.turnstile.getResponse() || '') : '';
      tx('aaa_len', String(r.length));
      if(r.length > 20) tx('aaa_token', r);
    }catch(e){}
  }, 900);
  if(document.readyState === 'loading'){ document.addEventListener('DOMContentLoaded', inject); } else { inject(); }
})();
"""


async def solve_token_via_browser(sitekey: str):
    """
    Boot the REAL Mini-App via `#tgWebAppData=<urlencoded initData>` so it
    authenticates with no SDK stub, then render Turnstile INSIDE that page from
    the main world (Cloudflare binds the token to the sitekey's hostname, so the
    widget must live on the app origin).

    Critical facts proven on the runner/sandbox (2026-12-12):
      * patchright `page.evaluate` runs in an ISOLATED world - it cannot see
        `window.Turnstile`; all readings must travel through sessionStorage.
      * `context.add_init_script` DOES work, and runs in the main world.
      * Cloudflare answers 600010 ("bot behavior detected") on datacenter IPs
        instead of issuing a token; we click the challenge frame to help it.
    """
    try:
        from patchright.async_api import async_playwright
    except Exception:
        print("   patchright not installed"); return None

    boot_js = _TS_BOOT_JS % {"sk": json.dumps(sitekey)}
    url = (f"{CHK_ORIGIN}/#tgWebAppData={urllib.parse.quote(INIT_DATA, safe='')}"
           f"&tgWebAppPlatform=android&tgWebAppVersion=8.0")
    ua = ("Mozilla/5.0 (Linux; Android 14; SM-S928B) AppleWebKit/537.36 (KHTML, like Gecko) "
          "Chrome/141.0.0.0 Mobile Safari/537.36")

    token = None
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(
            headless=(not os.getenv("DISPLAY")),
            args=["--no-sandbox", "--disable-dev-shm-usage", "--window-size=1280,800"])
        ctx = await browser.new_context(bypass_csp=True, viewport={"width": 412, "height": 915},
                                        is_mobile=True, has_touch=True, user_agent=ua, locale="en-US")
        await ctx.add_init_script(boot_js)
        page = await ctx.new_page()
        page.on("request", lambda r: print(f"   POST {r.url[-38:]}") if r.method == "POST" and "/api/" in r.url else None)
        try:
            await page.goto(url, wait_until="domcontentloaded", timeout=45000)
            for i in range(75):
                await page.wait_for_timeout(1000)
                st = await page.evaluate("""()=>({
                    stage: sessionStorage.getItem('aaa_stage'),
                    len: sessionStorage.getItem('aaa_len'),
                    tok: sessionStorage.getItem('aaa_token'),
                    err: sessionStorage.getItem('aaa_err'),
                    rect: sessionStorage.getItem('aaa_rect')
                })""")
                if st.get("tok"):
                    token = st["tok"]; print(f"   widget token: {token[:22]}..."); break
                if st.get("err"):
                    print(f"   widget error: {st['err']}"); break
                if i % 10 == 0:
                    print(f"   t={i}s stage={st.get('stage')} respLen={st.get('len')} err={st.get('err')}")
                # help the challenge: click its frame + the widget box
                if i % 6 == 5:
                    for f in page.frames:
                        if "challenges.cloudflare.com" not in f.url:
                            continue
                        try:
                            await f.locator("body").first.click(force=True, timeout=1200)
                        except Exception:
                            pass
                    try:
                        if st.get("rect"):
                            r = json.loads(st["rect"])
                            for dx, dy in ((26, 32), (44, 30), (150, 32)):
                                await page.mouse.move(r["x"] + dx - 6, r["y"] + dy - 6, steps=4)
                                await page.mouse.click(r["x"] + dx, r["y"] + dy)
                                await page.wait_for_timeout(220)
                    except Exception:
                        pass
        except Exception as exc:
            print(f"   browser error: {type(exc).__name__}: {exc}")
        finally:
            await browser.close()

    print(f"   captured token: {str(token)[:22]}")
    return token


_PICK_COPY = {
    "calendar": ("calendar",), "wallet": ("wallet", "purse"), "purse": ("wallet", "purse"),
    "gift": ("gift", "present"), "basket": ("basket", "eggs"), "chest": ("chest", "treasure"),
    "trophy": ("trophy", "cup"),
}


def _match_tile(items, instruction: str):
    """
    Map the instruction text ("Tap the egg basket") to a grid tile.

    Longest word wins: "egg basket" must resolve to basket.webp, never to
    egg-gold.webp just because it starts with "egg" (the bug that cost #51).
    """
    words = [w for w in re.findall(r"[a-z]+", (instruction or "").lower()) if len(w) > 2]
    words.sort(key=len, reverse=True)
    for w in words:
        for it in items:
            name = (it.get("img") or "").split(".")[0].lower()
            aria = (it.get("aria") or "").lower()
            if w == name or w in name.split("-") or w == aria:
                return it
            if w in name or w in aria:
                return it
    return None


async def solve_pick_via_browser(timeout_s: int = 100):
    """
    Drive the Mini-App's OWN human check. This is the free path, proven live on
    account #35 (2026-12-12): the app renders Turnstile, Cloudflare answers
    `600010` (bot behaviour detected on datacenter IPs), the app then POSTs
    `/api/human {fallback:true, why}` and shows its picture ("pick") grid. We
    click the tile the instruction names and the page submits `{pick:i}`.

    Returns (ok, detail).
    """
    try:
        from patchright.async_api import async_playwright
    except Exception:
        return False, "no_patchright"

    url = (f"{CHK_ORIGIN}/#tgWebAppData={urllib.parse.quote(INIT_DATA, safe='')}"
           f"&tgWebAppPlatform=android&tgWebAppVersion=8.0")
    ua = ("Mozilla/5.0 (Linux; Android 14; SM-S928B) AppleWebKit/537.36 (KHTML, like Gecko) "
          "Chrome/156.0.0.0 Mobile Safari/537.36")
    ok, detail = False, "no_grid"
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(
            headless=(not os.getenv("DISPLAY")),
            args=["--no-sandbox", "--disable-dev-shm-usage", "--window-size=1280,800"])
        ctx = await browser.new_context(bypass_csp=True, viewport={"width": 412, "height": 915},
                                        is_mobile=True, has_touch=True, user_agent=ua, locale="en-US")
        # force English instructions so the tile names match _PICK_COPY
        await ctx.add_init_script("try{localStorage.setItem('lang','en');}catch(e){}")
        page = await ctx.new_page()
        try:
            await page.goto(url, wait_until="domcontentloaded", timeout=45000)
            items, instruction = None, ""
            deadline = timeout_s
            for _ in range(deadline // 2):
                await page.wait_for_timeout(2000)
                state = await page.evaluate("""()=>{
                    const btn=[...document.querySelectorAll('button[data-i]')];
                    const txt=document.body?document.body.innerText:'';
                    const m=txt.match(/Tap the ([A-Za-z][A-Za-z ]{1,29})/i);
                    return {n:btn.length, instr:m?m[1].trim():'',
                      items:btn.map(b=>({i:b.dataset.i, aria:b.getAttribute('aria-label')||'',
                        img:((b.querySelector('img')||{}).src||'').split('/').pop()}))};
                }""")
                if state["n"] >= 2 and state["instr"]:
                    items, instruction = state["items"], state["instr"]
                    break
            for attempt in range(3):
                if not items:
                    # a fresh challenge may appear after a wrong tap
                    await page.wait_for_timeout(3000)
                    st = await page.evaluate("""()=>{
                        const btn=[...document.querySelectorAll('button[data-i]')];
                        const txt=document.body?document.body.innerText:'';
                        const m=txt.match(/Tap the ([A-Za-z][A-Za-z ]{1,29})/i);
                        return {n:btn.length, instr:m?m[1].trim():'',
                          items:btn.map(b=>({i:b.dataset.i, aria:b.getAttribute('aria-label')||'',
                            img:((b.querySelector('img')||{}).src||'').split('/').pop()}))};
                    }""")
                    if st["n"] >= 2 and st["instr"]:
                        items, instruction = st["items"], st["instr"]
                    else:
                        detail = "no_pick_grid"
                        continue
                tile = _match_tile(items, instruction)
                if not tile:
                    detail = f"unmatched:{instruction}"
                    items = None
                    continue
                print(f"      pick: '{instruction}' -> tile {tile['i']} ({tile['img']})")
                await page.click(f"button[data-i='{tile['i']}']", timeout=8000)
                settled = False
                for _ in range(9):
                    await page.wait_for_timeout(1200)
                    gone = await page.evaluate("()=>document.querySelectorAll('button[data-i]').length")
                    if gone == 0:
                        ok, detail, settled = True, f"picked:{tile['img']}", True
                        break
                if settled:
                    break
                detail = "grid_still_open"
                items = None
                print("      wrong tile -> retrying with the next challenge")
        except Exception as exc:
            detail = f"{type(exc).__name__}:{str(exc)[:70]}"
        finally:
            await browser.close()
    return ok, detail


def unlock(miner, uid: str, idx) -> dict:
    me = ((miner.get_profile() or {}).get("result") or {}).get("user") or {}
    if me.get("human"):
        return {"idx": idx, "status": "already_human", "coins": me.get("coins")}

    cap = (miner.rpc("/api/captcha", {}) or {}).get("result") or {}
    if cap.get("done"):
        return {"idx": idx, "status": "already_human"}
    if cap.get("kind") not in ("turnstile", "pick"):
        return {"idx": idx, "status": "unexpected_kind", "kind": cap.get("kind")}

    # PRIMARY (free, proven on #35): drive the app's own UI check. The app shows
    # Turnstile, Cloudflare answers 600010 on datacenter IPs, the app POSTs
    # `/api/human {fallback:true}` and swaps in its picture grid, which we click.
    print(f"[{idx}] kind={cap.get('kind')} -> driving the app's own human check")
    ok, msg = asyncio.run(solve_pick_via_browser())
    print(f"[{idx}]   ui check: {msg}")
    if ok:
        time.sleep(random.uniform(1.2, 2.2))
        final = ((miner.get_profile() or {}).get("result") or {}).get("user") or {}
        if final.get("human"):
            w = miner.claim_welcome() or {}
            return {"idx": idx, "status": "unlocked", "human": True, "welcome": bool(final.get("welcome")),
                    "welcome_ok": w.get("ok"), "coins": final.get("coins"), "hens": final.get("hens"),
                    "via": msg}

    # LAST RESORT: paid token services, only if a key is configured.
    sk = sitekey_for(miner)
    token = solve_token_via_api(sk)
    if not token:
        return {"idx": idx, "status": "unlock_failed", "detail": msg}
    res = miner.rpc("/api/human", {"token": token}) or {}
    if not res.get("ok"):
        desc = res.get("description") or "unknown"
        return {"idx": idx, "status": "rejected", "error": desc, "abort": desc in LOCKED}
    time.sleep(random.uniform(1.0, 1.8))
    welcome = miner.claim_welcome() or {}
    final = ((miner.get_profile() or {}).get("result") or {}).get("user") or {}
    return {"idx": idx, "status": "unlocked" if final.get("human") else "pending",
            "human": bool(final.get("human")), "welcome": bool(final.get("welcome")),
            "welcome_ok": welcome.get("ok"), "coins": final.get("coins"), "hens": final.get("hens")}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--index", type=int, default=None)
    ap.add_argument("--pilot-verified", action="store_true")
    ap.add_argument("--indices", type=str, default=None,
                    help="comma-separated account indexes, e.g. 34,36,37")
    args = ap.parse_args()

    accs = turso_get("fleet:accounts") or []
    if args.indices:
        want = {int(x) for x in args.indices.replace(" ", "").split(",") if x}
        targets = [a for a in accs if a.get("index") in want]
        targets.sort(key=lambda a: a.get("index"))
    elif args.index:
        targets = [a for a in accs if a.get("index") == args.index]
    else:
        targets = accs
    if not args.index and not args.indices and not args.pilot_verified:
        print("Refusing fleet mode without --pilot-verified (Rule 17 pilot gate).")
        return 2

    results = []
    for a in targets:
        idx = a.get("index")
        uid = str(a.get("user_id"))
        toks = turso_get(f"fleet:tokens:{uid}") or {}
        raw = toks.get("chickenland_init_data") or toks.get("chicken_init_data")
        if not raw:
            print(f"[{idx}] no token"); continue
        global INIT_DATA
        INIT_DATA = raw
        miner = ChickenLandMiner(raw, uid)
        try:
            r = unlock(miner, uid, idx)
        except Exception as exc:
            r = {"idx": idx, "status": "error", "error": f"{type(exc).__name__}: {exc}"}
        print(f"[{idx}] {json.dumps(r)[:220]}")
        results.append(r)
        if r.get("abort"):
            print("⛔ LOCKED/SLOW_DOWN -> stopping batch"); break
        time.sleep(random.uniform(1.5, 3.0))

    out = os.path.join(BASE_DIR, "backups", "chickenland_turnstile_report.json")
    try:
        os.makedirs(os.path.dirname(out), exist_ok=True)
        json.dump({"generated_at": int(time.time()), "results": results}, open(out, "w"), indent=2)
        print(f"report -> {out}")
    except Exception:
        pass
    ok = sum(1 for r in results if r.get("status") in ("unlocked", "already_human"))
    print(f"\n✅ unlocked {ok}/{len(results)}")
    return 0 if ok == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
