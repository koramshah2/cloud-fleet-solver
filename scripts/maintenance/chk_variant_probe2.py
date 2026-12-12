#!/usr/bin/env python3
"""
Second fingerprint probe: plain Playwright vs patchright, warmed profiles, and
REAL Google Chrome. Each variant renders the live Chicken Land sitekey on the
real app origin and reports token / error code.

Modes: plain | warm | chrome
Read-only (never posts /api/human).
"""
import asyncio
import json
import os
import sys
import urllib.parse

BASE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, BASE)
try:
    from dotenv import load_dotenv
    load_dotenv(os.path.join(BASE, ".env"))
except Exception:
    pass

ORIGIN = "https://app8968434282.tgcloud.ai"
SK = os.getenv("CHK_SITEKEY", "0x4AAAAAAFb-Rq1EXQ-5IIoG")
IDX = int(os.getenv("CHK_INDEX") or 35)
INIT = (os.getenv("CHK_INIT_DATA") or "").strip()

BOOT = """
(function(){
  function tx(k,v){ try{ sessionStorage.setItem(k, typeof v==='string'?v:JSON.stringify(v)); }catch(e){} }
  function render(){
    if(!window.turnstile || typeof window.turnstile.render!=='function') return setTimeout(render,300);
    if(window.__r) return; window.__r=1;
    var d=document.getElementById('aaats');
    if(!d){ d=document.createElement('div'); d.id='aaats';
      d.style.cssText='position:fixed;bottom:8px;left:8px;z-index:2147483647;width:300px;height:66px;background:#fff';
      document.body.appendChild(d); }
    try{
      window.__w=window.turnstile.render('#aaats',{sitekey:%s,theme:'light',language:'en',
        callback:function(t){ tx('v_tok',t); },
        'error-callback':function(e){ tx('v_err',String(e)); },
        'timeout-callback':function(){ tx('v_to','1'); }});
      tx('v_stage','rendered');
    }catch(e){ tx('v_err','THROW:'+((e&&e.message)||e)); }
  }
  function inject(){ if(!document.body) return setTimeout(inject,200);
    if(!window.__s){ window.__s=1;
      var s=document.createElement('script');
      s.src='https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit';
      s.async=true; document.head.appendChild(s); }
    render(); }
  setInterval(function(){ try{
    var r=(window.turnstile&&window.turnstile.getResponse)?String(window.turnstile.getResponse()||''):'';
    tx('v_len',String(r.length)); if(r.length>20) tx('v_tok',r); }catch(e){}
  },900);
  if(document.readyState==='loading') document.addEventListener('DOMContentLoaded',inject); else inject();
})();
""" % json.dumps(SK)


def init_from_turso() -> str:
    try:
        from turso_mesh import turso_get
        acc = next((a for a in (turso_get("fleet:accounts") or []) if a.get("index") == IDX), None)
        if not acc:
            return ""
        uid = str(acc.get("user_id"))
        toks = turso_get(f"fleet:tokens:{uid}") or {}
        return (toks.get("chickenland_init_data") or toks.get("chicken_init_data") or "").strip()
    except Exception as exc:
        print(f"turso init failed: {type(exc).__name__}: {exc}")
        return ""


async def solve(engine, label, warm=False, channel=None, init=""):
    if engine == "plain":
        from playwright.async_api import async_playwright
    else:
        from patchright.async_api import async_playwright
    tok = err = None
    async with async_playwright() as pw:
        kw = {"headless": not os.getenv("DISPLAY"), "args": ["--no-sandbox", "--disable-dev-shm-usage", "--window-size=1280,800"]}
        if channel:
            kw["channel"] = channel
        try:
            browser = await pw.chromium.launch(**kw)
        except Exception as exc:
            print(f"{label}: LAUNCH_FAIL {type(exc).__name__}: {str(exc)[:90]}")
            return None
        ctx = await browser.new_context(bypass_csp=True, viewport={"width": 1280, "height": 800})
        await ctx.add_init_script(BOOT)
        page = await ctx.new_page()
        url = (f"{ORIGIN}/#tgWebAppData={urllib.parse.quote(init, safe='')}"
               f"&tgWebAppPlatform=android&tgWebAppVersion=8.0")
        try:
            if warm:
                await page.goto(ORIGIN + "/", wait_until="domcontentloaded", timeout=40000)
                await page.wait_for_timeout(6000)
                print(f"{label}: warmed (cookies={len(await ctx.cookies())})")
            await page.goto(url, wait_until="domcontentloaded", timeout=45000)
            for i in range(30):
                await page.wait_for_timeout(1000)
                st = await page.evaluate("()=>({t:sessionStorage.getItem('v_tok'),e:sessionStorage.getItem('v_err'),l:sessionStorage.getItem('v_len')})")
                if st.get("t"):
                    tok = st["t"]; break
                if st.get("e"):
                    err = st["e"]; break
                if i % 10 == 9:
                    for f in page.frames:
                        if "challenges.cloudflare.com" in f.url:
                            try:
                                await f.locator("body").first.click(force=True, timeout=900)
                            except Exception:
                                pass
        except Exception as exc:
            err = f"{type(exc).__name__}:{str(exc)[:60]}"
        finally:
            await browser.close()
    print(f"{label}: " + (f"TOKEN len={len(tok)}" if tok else f"err={err}"))
    if tok:
        print("VARIANT_TOKEN:", tok[:40])
        with open("/tmp/variant_token.txt", "w") as fh:
            fh.write(tok)
    return tok


async def main():
    init = INIT or init_from_turso()
    print(f"init len={len(init)} idx={IDX}")
    if not init:
        return 1
    mode = (sys.argv[1] if len(sys.argv) > 1 else "all").lower()
    any_tok = None
    if mode in ("all", "plain"):
        any_tok = any_tok or await solve("plain", "plain-playwright", init=init)
    if mode in ("all", "warm"):
        any_tok = any_tok or await solve("patchright", "patchright-warmed", warm=True, init=init)
    if mode in ("all", "chrome"):
        any_tok = any_tok or await solve("patchright", "patchright-real-chrome", channel="chrome", init=init)
    print("RESULT:", "TOKEN FOUND" if any_tok else "no token")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
