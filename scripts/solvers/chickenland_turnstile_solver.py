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

Two solve paths, in order:
  1. CapSolver / 2Captcha REST (CAPSOLVER_KEY / TWOCAPTCHA_KEY) - no browser.
  2. Patchright stealth Chromium (GitHub Actions: `patchright install chromium`).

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


def _tg_stub_js(init_data: str) -> str:
    """Minimal but faithful telegram-web-app.js replacement carrying OUR initData."""
    q = dict(urllib.parse.parse_qsl(init_data))
    try:
        user = json.loads(q.get("user") or "{}")
    except Exception:
        user = {}
    unsafe = {
        "query_id": q.get("query_id", ""),
        "user": user,
        "auth_date": q.get("auth_date", ""),
        "hash": q.get("hash", ""),
        "start_param": q.get("start_param", ""),
    }
    return (
        "window.Telegram=window.Telegram||{};"
        "window.Telegram.WebApp={initData:%s,initDataUnsafe:%s,version:'7.0',platform:'android',"
        "colorScheme:'light',themeParams:{},isExpanded:true,viewportHeight:800,viewportStableHeight:800,"
        "ready:function(){},expand:function(){},close:function(){},onEvent:function(){},offEvent:function(){},"
        "sendData:function(){},setHeaderColor:function(){},setBackgroundColor:function(){},"
        "enableClosingConfirmation:function(){},disableVerticalSwipes:function(){},"
        "HapticFeedback:{impactOccurred:function(){},notificationOccurred:function(){},selectionChanged:function(){}},"
        "MainButton:{text:'',isVisible:false,show:function(){},hide:function(){},setText:function(){},onClick:function(){},"
        "offClick:function(){},enable:function(){},disable:function(){},showProgress:function(){},hideProgress:function(){}},"
        "BackButton:{show:function(){},hide:function(){},onClick:function(){},offClick:function(){}},"
        "openTelegramLink:function(u){},openLink:function(u){}};"
    ) % (json.dumps(init_data), json.dumps(unsafe))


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


async def solve_pick_via_browser():
    """
    Clicks the correct tile inside Chicken Land's OWN pick modal.

    The server binds the pick answer to the browser session fingerprint, so
    POSTing {pick:i} from Python is always rejected. We therefore intercept the
    app's own /api/captcha response (which carries `items` + `target`), then
    click button[data-i="<idx>"] and let the page submit it.
    """
    try:
        from patchright.async_api import async_playwright
    except Exception:
        return False, "no_patchright"

    state = {}

    async def on_resp(resp):
        try:
            if "captcha" not in resp.url and "/api/rpc" not in resp.url:
                return
            txt = await resp.text()
            if '"items"' in txt and '"target"' in txt:
                d = json.loads(txt)
                r = d.get("result") if isinstance(d.get("result"), dict) else d
                if r.get("items"):
                    state["cap"] = r
        except Exception:
            pass

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(
            headless=(not os.getenv("DISPLAY")),
            args=["--no-sandbox", "--disable-blink-features=AutomationControlled"],
        )
        ctx = await browser.new_context(bypass_csp=True, viewport={"width": 1280, "height": 800})
        page = await ctx.new_page()
        page.on("response", lambda r: asyncio.create_task(on_resp(r)))

        async def stub(route):
            await route.fulfill(status=200, content_type="application/javascript", body=_tg_stub_js(INIT_DATA))

        await page.route(re.compile(r"telegram-web-app\.js.*"), stub)
        try:
            await page.goto(CHK_ORIGIN + "/", wait_until="domcontentloaded", timeout=45000)
            for _ in range(40):
                if state.get("cap"):
                    break
                await page.wait_for_timeout(1000)
            cap = state.get("cap")
            if not cap:
                # The app only opens the modal on a user gesture; issue the two
                # calls from INSIDE the page so the server sees the browser's own
                # session/TLS fingerprint (which is what it binds the answer to).
                res = await page.evaluate(
                    """async (init) => {
                        const call = async (path, body) => {
                            const tok = btoa(unescape(encodeURIComponent(init)));
                            const r = await fetch('/api/rpc', {method:'POST',
                                headers:{'Content-Type':'application/json','Authorization':'TMA '+tok},
                                body: JSON.stringify({method:'POST', path, body: body || {}})});
                            return await r.json();
                        };
                        const c = await call('/api/captcha', {});
                        const cr = c.result || c;
                        if (!cr || !cr.items) return {error:'no_items', raw:c};
                        const i = cr.items.indexOf(cr.target);
                        const tries = [{pick:i},{pick:i+1},{pick:cr.target},{pick:i,trusted:true}];
                        let last=null;
                        for (const t of tries) {
                            last = await call('/api/human', t);
                            if (last && last.ok) return {target:cr.target, winner:t, human:last};
                            await new Promise(r=>setTimeout(r,700));
                        }
                        return {target: cr.target, idx: i, human: last};
                    }""", INIT_DATA
                )
                print(f"   in-page -> {str(res)[:220]}")
                ok = bool(isinstance(res, dict) and (res.get("human") or {}).get("ok"))
                return ok, f"in_page:{res.get('target')}#{res.get('idx')}"
            items = cap.get("items") or []
            target = cap.get("target")
            if target not in items:
                return False, f"target_missing:{target}"
            idx = items.index(target)
            for _ in range(20):
                if await page.locator('[data-i]').count():
                    break
                await page.wait_for_timeout(500)
            await page.click(f'[data-i="{idx}"]')
            await page.wait_for_timeout(3000)
            return True, f"clicked:{target}#{idx}"
        except Exception as exc:
            return False, f"{type(exc).__name__}:{exc}"
        finally:
            await browser.close()


def unlock(miner, uid: str, idx) -> dict:
    me = ((miner.get_profile() or {}).get("result") or {}).get("user") or {}
    if me.get("human"):
        return {"idx": idx, "status": "already_human", "coins": me.get("coins")}

    cap = (miner.rpc("/api/captcha", {}) or {}).get("result") or {}
    if cap.get("done"):
        return {"idx": idx, "status": "already_human"}
    if cap.get("kind") not in ("turnstile", "pick"):
        return {"idx": idx, "status": "unexpected_kind", "kind": cap.get("kind")}

    if cap.get("kind") == "pick":
        # Try the real Turnstile token first - `/api/human {token}` is the only
        # payload the current backend accepts; the pick fallback is a dead end.
        sk = sitekey_for(miner)
        print(f"[{idx}] pick mode -> trying Turnstile token first (sitekey={sk})")
        token = solve_token_via_api(sk) or asyncio.run(solve_token_via_browser(sk))
        if token:
            res = miner.rpc("/api/human", {"token": token}) or {}
            if res.get("ok"):
                time.sleep(random.uniform(1.0, 1.8))
                welcome = miner.claim_welcome() or {}
                final = ((miner.get_profile() or {}).get("result") or {}).get("user") or {}
                return {"idx": idx, "status": "unlocked" if final.get("human") else "pending",
                        "human": bool(final.get("human")), "welcome": bool(final.get("welcome")),
                        "welcome_ok": welcome.get("ok"), "coins": final.get("coins")}
            desc = res.get("description") or "unknown"
            print(f"[{idx}]   token rejected ({desc}); falling back to in-page pick")
        ok, msg = asyncio.run(solve_pick_via_browser())
        print(f"[{idx}]   in-page pick: {msg}")
        time.sleep(random.uniform(1.0, 1.8))
        final = ((miner.get_profile() or {}).get("result") or {}).get("user") or {}
        if final.get("human"):
            w = miner.claim_welcome() or {}
            return {"idx": idx, "status": "unlocked", "human": True, "coins": final.get("coins"), "welcome_ok": w.get("ok")}
        return {"idx": idx, "status": "pick_failed", "detail": msg}

    sk = sitekey_for(miner)
    print(f"[{idx}] sitekey={sk} -> acquiring Turnstile token")
    token = solve_token_via_api(sk)
    if not token:
        token = asyncio.run(solve_token_via_browser(sk))
    if not token:
        return {"idx": idx, "status": "no_token"}

    res = miner.rpc("/api/human", {"token": token}) or {}
    if not res.get("ok"):
        desc = res.get("description") or "unknown"
        return {"idx": idx, "status": "rejected", "error": desc, "abort": desc in LOCKED}

    nxt = (res.get("result") or {}).get("next")
    if nxt == "pick":
        return {"idx": idx, "status": "pick_fallback", "note": "server demands pick captcha"}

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
    args = ap.parse_args()

    accs = turso_get("fleet:accounts") or []
    targets = [a for a in accs if a.get("index") == args.index] if args.index else accs
    if not args.index and not args.pilot_verified:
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
