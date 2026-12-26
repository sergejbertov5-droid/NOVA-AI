"""Actual browser pixels: initial sphere, compact sphere, synthetic native visibility, pause/reduced motion."""
import os
from pathlib import Path
from playwright.sync_api import sync_playwright
ROOT=Path(__file__).resolve().parents[1]
OUT=Path(os.environ['NOVA_TEST_ARTIFACTS']);OUT.mkdir(parents=True,exist_ok=True)
with sync_playwright() as p:
    browser=p.chromium.launch(executable_path=str(Path.home()/"Library/Caches/ms-playwright/chromium-1117/chrome-mac/Chromium.app/Contents/MacOS/Chromium"),headless=True,args=["--no-sandbox"])
    page=browser.new_page(viewport={"width":985,"height":690},device_scale_factor=1,reduced_motion="no-preference")
    page.route("http**/*",lambda route:route.abort())
    page.add_init_script("window.webkit={messageHandlers:{nova:{postMessage:()=>{}}}}")
    page.goto((ROOT/"nova_studio.html").as_uri())
    page.evaluate("novaReceive({type:'state',ready:true,phase:'idle'})")
    orb=page.locator('#orb')
    assert orb.is_visible()
    pixel=lambda:orb.evaluate("e=>e.toDataURL()")
    page.wait_for_timeout(200);a=pixel();page.wait_for_timeout(260);assert pixel()!=a
    page.screenshot(path=str(OUT/'NOVA-RC-Browser-Sphere.png'))
    # Browser hidden normally; native host indicates window visible, bounded timer draws.
    page.evaluate("Object.defineProperty(document,'hidden',{value:true,configurable:true});document.dispatchEvent(new Event('visibilitychange'));novaReceive({type:'host_visibility',visible:true});")
    page.wait_for_timeout(200);a=pixel();page.wait_for_timeout(260);assert pixel()!=a
    page.evaluate("novaReceive({type:'message',role:'nova_ai',text:'Synthetic RC response'})")
    page.wait_for_timeout(220);a=pixel();page.wait_for_timeout(260);assert pixel()!=a
    assert orb.is_visible() and 0<orb.bounding_box()['width']<=52
    page.screenshot(path=str(OUT/'NOVA-RC-Browser-Compact.png'))
    page.locator('#motion').click();page.wait_for_timeout(100);a=pixel();page.wait_for_timeout(260);assert pixel()==a
    page.locator('#motion').click();page.wait_for_timeout(180)
    page.evaluate("novaReceive({type:'host_visibility',visible:false})")
    page.wait_for_timeout(100);a=pixel();page.wait_for_timeout(260);assert pixel()==a
    page.evaluate("Object.defineProperty(document,'hidden',{value:false,configurable:true});novaReceive({type:'host_visibility',visible:true})")
    page.emulate_media(reduced_motion='reduce');page.wait_for_timeout(140);a=pixel();page.wait_for_timeout(260);assert pixel()==a
    assert orb.is_visible()
    browser.close();print('PASS RC browser: real canvas pixel changes before/after chat, compact sphere, hidden+host visible bounded fallback, pause, occlusion stop, reduced-motion static sphere')
