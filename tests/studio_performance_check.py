"""Measure paint workload on this Mac in isolated Chromium, not GPU/display FPS."""
import json,sys,statistics
from pathlib import Path
from playwright.sync_api import sync_playwright
CHROME=str(Path.home()/"Library/Caches/ms-playwright/chromium-1117/chrome-mac/Chromium.app/Contents/MacOS/Chromium")
def measure(path):
    with sync_playwright() as p:
        browser=p.chromium.launch(executable_path=CHROME,headless=True,args=["--no-sandbox"])
        page=browser.new_page(viewport={"width":985,"height":690},reduced_motion="no-preference")
        page.route("http**/*",lambda route:route.abort())
        page.add_init_script("""window.webkit={messageHandlers:{nova:{postMessage:()=>{}}}};let p=CanvasRenderingContext2D.prototype,clear=p.clearRect,stroke=p.stroke;window.stats={frames:0,strokes:0,times:[],raf:0};let start=0,count=0;let raf=window.requestAnimationFrame;window.requestAnimationFrame=function(f){stats.raf++;return raf.call(window,f)};p.clearRect=function(...a){if(start){stats.times.push(performance.now()-start);stats.strokes+=count;}stats.frames++;count=0;start=performance.now();return clear.apply(this,a)};p.stroke=function(...a){count++;return stroke.apply(this,a)};""")
        page.goto(Path(path).resolve().as_uri())
        page.evaluate("novaReceive({type:'state',ready:true,phase:'idle'})")
        page.wait_for_timeout(3500)
        obs=page.evaluate("stats")
        # Times between clearRect include frame intervals; canvas strokes/frame and RAF callbacks are workload counters.
        result={'frames':obs['frames'],'raf_requests':obs['raf'],'strokes':obs['strokes'],'ms_between_paints_median':round(statistics.median(obs['times']),2) if obs['times'] else None}
        page.locator('#motion').click();page.wait_for_timeout(700);before=page.evaluate("stats.frames");page.wait_for_timeout(1000);result['paused_extra_paints']=page.evaluate("stats.frames")-before
        browser.close();return result
for path in sys.argv[1:]:print(json.dumps({'file':Path(path).name,**measure(path)}),flush=True)
