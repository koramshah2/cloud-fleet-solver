#!/usr/bin/env python3
"""
Probe several browser fingerprint configurations against the LIVE Chicken Land
Turnstile sitekey, in one job, and report which (if any) yields a token.

Tries (all on the real app origin, authenticated by hash-booting initData):
  1. browser default UA, desktop viewport
  2. mobile UA matching the browser's real major version
  3. mobile UA + MRG-style navigator/UA-CH override
  4. headless default UA

Prints one line per variant. Never posts /api/human (read-only).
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
INIT = (os.getenv("CHK_INIT_DATA") or "").strip()
IDX = int(os.getenv("CHK_INDEX") or 35)


def load_init_from_turso() -> str:
    """Fresh initData straight from Turso so no stale secret is ever used."""
    try:
        from turso_mesh import turso_get
        accs = turso_get("fleet:accounts") or []
        acc = next((a for a in accs if a.get("index") == IDX), None)
        if not acc:
            return ""
        uid = str(acc.get("user_id"))
        toks = turso_get(f"fleet:tokens:{uid}") or {}
        return (toks.get("chickenland_init_data") or toks.get("chicken_init_data") or "").strip()
    except Exception as exc:
        print(f"turso init load failed: {type(exc).__name__}: {exc}")
        return ""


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
      window.__w=window.turnstile.render('#aaats',{sitekey:%s,theme:'light',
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

# MRG-style override: align JS-visible platform with a mobile UA
MRG_JS = """
(function(){
  try{
    Object.defineProperty(navigator,'platform',{get:()=>'Linux armv8l'});
    Object.defineProperty(navigator,'maxTouchPoints',{get:()=>5});
    if(navigator.userAgentData){
      Object.defineProperty(navigator.userAgentData,'mobile',{get:()=>true});
      Object.defineProperty(navigator.userAgentData,'platform',{get:()=>'Android'});
    }
  }catch(e){}
})();
"""


async def run_variant(pw, label, headless, ua, mobile, extra_js=None):
    if not INIT:
        print(f"{label}: SKIP (no CHK_INIT_DATA secret)"); return
    kw = dict(viewport={"width": 412, "height": 915} if mobile else {"width": 1280, "height": 800})
    if mobile:
        kw.update(is_mobile=True, has_touch=True, locale="en-US")
    if ua:
        kw["user_agent"] = ua
    browser = await pw.chromium.launch(headless=headless,
                                      args=["--no-sandbox", "--disable-dev-shm-usage", "--window-size=1280,800"])
    ver = browser.version
    ctx = await browser.new_context(bypass_csp=True, **kw)
    if extra_js:
        await ctx.add_init_script(extra_js)
    await ctx.add_init_script(BOOT)
    page = await ctx.new_page()
    url = (f"{ORIGIN}/#tgWebAppData={urllib.parse.quote(INIT, safe='')}"
           f"&tgWebAppPlatform=android&tgWebAppVersion=8.0")
    tok = err = None
    try:
        await page.goto(url, wait_until="domcontentloaded", timeout=45000)
        for i in range(30):
            await page.wait_for_timeout(1000)
            st = await page.evaluate("()=>({t:sessionStorage.getItem('v_tok'),e:sessionStorage.getItem('v_err'),l:sessionStorage.getItem('v_len'),s:sessionStorage.getItem('v_stage')})")
            if st.get("t"):
                tok = st["t"]; break
            if st.get("e"):
                err = st["e"]; break
            if i % 8 == 7:
                for f in page.frames:
                    if "challenges.cloudflare.com" in f.url:
                        try:
                            await f.locator("body").first.click(force=True, timeout=1000)
                        except Exception:
                            pass
    except Exception as exc:
        err = f"{type(exc).__name__}:{str(exc)[:50]}"
    finally:
        await browser.close()
    res = f"TOKEN len={len(tok)}" if tok else f"err={err}"
    print(f"{label} [chromium {ver}]: {res}")
    if tok:
        print("VARIANT_TOKEN:", tok)
        with open("/tmp/variant_token.txt", "w") as fh:
            fh.write(tok)


async def main():
    global INIT
    if not INIT:
        INIT = load_init_from_turso()
        print(f"init from turso: len={len(INIT)} (index {IDX})")
    from patchright.async_api import async_playwright
    async with async_playwright() as pw:
        # figure out the real major version first
        b = await pw.chromium.launch(headless=True, args=["--no-sandbox"])
        ver = b.version
        await b.close()
        major = ver.split(".")[0]
        print(f"chromium version: {ver} (major {major})")
        mob_ua = (f"Mozilla/5.0 (Linux; Android 14; SM-S928B) AppleWebKit/537.36 (KHTML, like Gecko) "
                  f"Chrome/{major}.0.0.0 Mobile Safari/537.36")
        headless = not os.getenv("DISPLAY")
        await run_variant(pw, "1 default-ua desktop", headless, None, False)
        await run_variant(pw, "2 mobile-ua matching-major", headless, mob_ua, True)
        await run_variant(pw, "3 mobile-ua + navigator override", headless, mob_ua, True, MRG_JS)
        await run_variant(pw, "4 headless default-ua", True, None, False)
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
