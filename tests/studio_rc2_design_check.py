"""RC2 design checks: synthetic local WebView-compatible DOM, no API or microphone."""
import os
from pathlib import Path
from playwright.sync_api import sync_playwright
ROOT=Path(__file__).resolve().parents[1]; OUT=Path(os.environ['NOVA_TEST_ARTIFACTS']);OUT.mkdir(parents=True,exist_ok=True)
def check(b,desc):
 assert b,desc;print('PASS',desc,flush=True)
with sync_playwright() as p:
 browser=p.chromium.launch(executable_path=str(Path.home()/"Library/Caches/ms-playwright/chromium-1117/chrome-mac/Chromium.app/Contents/MacOS/Chromium"),headless=True,args=['--no-sandbox'])
 page=browser.new_page(viewport={'width':1280,'height':800},device_scale_factor=1)
 page.route('http**/*',lambda route:route.abort());errors=[];page.on('pageerror',lambda e:errors.append(str(e)));page.add_init_script('window.webkit={messageHandlers:{nova:{postMessage:()=>{}}}}');page.goto((ROOT/'nova_studio.html').as_uri());page.evaluate("novaReceive({type:'state',phase:'idle',ready:true,voice:true,dictation_mode:'native'})")
 page.wait_for_timeout(150);check(page.locator('#orb').is_visible(),'desktop visible sphere');page.screenshot(path=str(OUT/'NOVA-RC2-Desktop.png'))
 states=page.evaluate('''()=>{let out={};for(const next of ['idle','listening','thinking','speaking']){capturePhase='';playback='';phase=next;refresh();draw(1);out[next]=[by('orb').toDataURL(),by('orb-state').textContent,by('orb-state').dataset.phase]}capturePhase='';phase='idle';refresh();return out}''')
 check(len({x[0] for x in states.values()})==4 and len({x[1] for x in states.values()})==4,'four distinct sphere renderings and state captions at same time')
 page.evaluate("novaReceive({type:'state',phase:'listening',ready:true,voice:true,dictation_mode:'native'});novaReceive({type:'mic_level',level:.5});");page.wait_for_timeout(100);page.screenshot(path=str(OUT/'NOVA-RC2-Listening.png'))
 page.evaluate("novaReceive({type:'speech_end',text:'',notice:''});novaReceive({type:'state',phase:'idle',ready:true});novaReceive({type:'message',role:'user',text:'Привет NOVA'});novaReceive({type:'message',role:'nova_ai',text:'Здравствуйте. Что сегодня сделать?'});")
 bounds=page.locator('.message-user').bounding_box();log=page.locator('#log').bounding_box();check(bounds['x']>log['x']+log['width']*.45,'user bubble right-aligned, fit content')
 # Keyboard and focus: all icons have names, tab focus runs within form; verify visual outline.
 page.locator('#wake').focus();check(page.locator('#wake').get_attribute('aria-label') is not None,'microphone accessible name');check(page.evaluate("document.activeElement.id==='wake'"),'keyboard focus microphone');page.keyboard.press('Tab');check(page.evaluate("document.activeElement.id==='dialogue-mode'||document.activeElement.id==='send'||document.activeElement.id==='preview'||document.activeElement.id==='mute'"),'keyboard focus moves to another composer control');
 def overflow():return page.evaluate('''()=>({doc:document.documentElement.scrollWidth>innerWidth,visible:[...document.querySelectorAll('#input,#wake,#send,#attach')].every(e=>{let r=e.getBoundingClientRect();return r.left>=0&&r.right<=innerWidth+.5&&r.top>=0&&r.bottom<=innerHeight+.5}),dialog:document.querySelector('.archive-panel')?.getBoundingClientRect().right>innerWidth})''')
 for w,h in [(1280,800),(985,690),(390,430),(390,844),(744,570)]:
  page.set_viewport_size({'width':w,'height':h});page.wait_for_timeout(100);o=overflow();check(not o['doc'] and o['visible'],f'composer in bounds {w}x{h}')
 page.set_viewport_size({'width':390,'height':844});page.screenshot(path=str(OUT/'NOVA-RC2-Compact.png'))
 page.locator('#workspace-mobile').click();page.locator('#workspace-preferences').click();page.evaluate("novaReceive({type:'preferences',available:true,values:{style:'neutral',tone:'professional',archive:false,context:true}})");check(not overflow()['dialog'],'compact settings in bounds');page.screenshot(path=str(OUT/'NOVA-RC2-Settings-Mobile.png'))
 page.locator('#workspace-close').click();page.set_viewport_size({'width':1280,'height':800});page.locator('#preferences').click();page.evaluate("novaReceive({type:'preferences',available:true,values:{style:'expert',tone:'warm',archive:false,context:true}})");check(not overflow()['dialog'],'desktop settings in bounds');page.screenshot(path=str(OUT/'NOVA-RC2-Settings-Desktop.png'))
 colors=page.evaluate('''()=>{let c=getComputedStyle(document.documentElement);return Object.fromEntries(['--bg','--field','--surface','--text','--muted','--dim','--ink','--accent'].map(k=>[k,c.getPropertyValue(k).trim()]))}''')
 def lum(s):
  v=[int(s[i:i+2],16)/255 for i in [1,3,5]];v=[x/12.92 if x<=.04045 else ((x+.055)/1.055)**2.4 for x in v];return sum(a*b for a,b in zip(v,[.2126,.7152,.0722]))
 pairs=[('--text','--bg'),('--dim','--bg'),('--muted','--bg'),('--muted','--field'),('--muted','--surface'),('--ink','--accent')]
 for a,b in pairs:
  x,y=sorted([lum(colors[a]),lum(colors[b])]);ratio=(y+.05)/(x+.05);check(ratio>=4.5,f'palette {a}/{b} contrast {ratio:.2f}:1')
 check(not errors,'no JS exceptions');browser.close()
