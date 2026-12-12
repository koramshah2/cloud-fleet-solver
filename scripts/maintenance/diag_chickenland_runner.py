#!/usr/bin/env python3
"""
Runner-environment diagnostic for the Chicken Land Turnstile gate.

Answers, in ONE run, on the GitHub Actions runner (not the local sandbox):
  A. does `ctx.add_init_script` bind window.Telegram at all?
  B. does Cloudflare's api.js expose window.turnstile on this runner?
  C. if it does, can we render + receive a token for the live sitekey?
  D. does the real Mini-App page get turnstile once we give it the SDK?

Read-only: never posts /api/human.
"""
import asyncio
import json
import os
import sys
import urllib.parse

BASE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, BASE)
sys.path.insert(0, os.path.join(BASE, "scripts", "solvers"))
try:
    from dotenv import load_dotenv
    load_dotenv(os.path.join(BASE, ".env"))
except Exception:
    pass

ORIGIN = "https://app8968434282.tgcloud.ai"
SITEKEY = os.getenv("CHK_SITEKEY", "0x4AAAAAAFb-Rq1EXQ-5IIoG")
API = "https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit"
TS = "()=>typeof window.turnstile"


async def probe(label, page, seconds=12):
    for i in range(seconds):
        ty = await page.evaluate(TS)
        if ty != "undefined":
            print(f"  [{label}] t={i}s typeof turnstile={ty}")
            return ty
        await page.wait_for_timeout(1000)
    print(f"  [{label}] t={seconds}s typeof turnstile=undefined")
    return "undefined"


async def main():
    from patchright.async_api import async_playwright

    async with async_playwright() as pw:
        br = await pw.chromium.launch(
            headless=(not os.getenv("DISPLAY")),
            args=["--no-sandbox", "--disable-blink-features=AutomationControlled"])
        ua = await (await br.new_context()).new_page()
        print("UA:", await ua.evaluate("()=>navigator.userAgent"))
        print("headless_flag:", not os.getenv("DISPLAY"), "| DISPLAY=", os.getenv("DISPLAY"))

        # ---------- A: does add_init_script bind? ----------
        ctx = await br.new_context(bypass_csp=True, viewport={"width": 1280, "height": 800})
        await ctx.add_init_script("window.__stub_marker=1;window.Telegram={WebApp:{initData:'x',ready:function(){}}};")
        p = await ctx.new_page()
        await p.goto(ORIGIN + "/", wait_until="domcontentloaded", timeout=45000)
        marker = await p.evaluate("()=>[window.__stub_marker||0, typeof window.Telegram, (window.Telegram&&window.Telegram.WebApp&&window.Telegram.WebApp.initData)||'']")
        print(f"A add_init_script -> marker={marker[0]} typeofTg={marker[1]} init={marker[2]!r}")

        # ---------- B: api.js on this runner, plain page ----------
        p2 = await ctx.new_page()
        await p2.goto(ORIGIN + "/", wait_until="domcontentloaded", timeout=45000)
        res = {}
        p2.on("console", lambda m: res.setdefault("console", []).append(m.text[:120]))
        p2.on("pageerror", lambda e: res.setdefault("pageerror", []).append(str(e)[:160]))
        loaded = await p2.evaluate(
            """(src)=>new Promise(r=>{const s=document.createElement('script');s.src=src;s.async=true;
                s.onload=()=>r('onload');s.onerror=()=>r('onerror');document.head.appendChild(s);setTimeout(()=>r('timeout'),15000);})""",
            API)
        print(f"B api.js injected -> {loaded}")
        ty = await probe("B", p2, 12)
        print("   console:", (res.get("console") or [])[:4])
        print("   pageerror:", (res.get("pageerror") or [])[:3])

        # ---------- C: render + token ----------
        if ty != "undefined":
            r = await p2.evaluate(
                """(sk)=>new Promise(res=>{
                    const d=document.createElement('div');d.id='tsx';
                    d.style.cssText='position:fixed;top:0;left:0;z-index:2147483647;width:320px;height:80px';
                    document.body.appendChild(d);
                    try{
                      const wid=window.turnstile.render('#tsx',{sitekey:sk,theme:'light',
                        callback:t=>res('TOKEN:'+t.slice(0,40)),
                        'error-callback':e=>res('ERRCB:'+String(e)),
                        'timeout-callback':()=>res('TIMEOUT')});
                      window.__wid=wid;
                    }catch(e){res('THROW:'+e.message)}
                    setTimeout(()=>res('WAIT45'),45000);
                })""", SITEKEY)
            print("C render ->", r)
            wid = await p2.evaluate("()=>window.__wid||null")
            print("C widget id:", wid)
        else:
            print("C skipped (no window.turnstile)")

        # ---------- D: give the real app the SDK, watch for its own turnstile ----------
        ctx2 = await br.new_context(bypass_csp=True, viewport={"width": 1280, "height": 800})
        init = os.getenv("CHK_INIT_DATA", "")
        if init:
            await ctx2.add_init_script(f"window.Telegram={{WebApp:{{initData:{json.dumps(init)},ready:function(){{}},expand:function(){{}}}}}};")
        p3 = await ctx2.new_page()
        hits = []
        p3.on("request", lambda rq: hits.append(rq.url[:70]) if "turnstile" in rq.url else None)
        await p3.goto(ORIGIN + "/", wait_until="domcontentloaded", timeout=45000)
        await p3.wait_for_timeout(6000)
        tg = await p3.evaluate("()=>[typeof window.Telegram, (window.Telegram&&window.Telegram.WebApp&&window.Telegram.WebApp.initData||'').length]")
        print(f"D app page -> typeofTg={tg[0]} initLen={tg[1]} turnstile_requests={hits[:3]}")
        body = (await p3.inner_text("body"))[:200].replace("\n", " ")
        print("D body:", body)

        await br.close()
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
