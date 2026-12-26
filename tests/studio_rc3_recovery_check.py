"""Browser synthetic failure/draft recovery, no external traffic/mic."""
import os
from pathlib import Path
from playwright.sync_api import sync_playwright
ROOT=Path(__file__).resolve().parents[1]
with sync_playwright() as p:
 b=p.chromium.launch(executable_path=str(Path.home()/"Library/Caches/ms-playwright/chromium-1117/chrome-mac/Chromium.app/Contents/MacOS/Chromium"),headless=True,args=['--no-sandbox']);page=b.new_page(viewport={'width':1280,'height':800});page.route('http**/*',lambda r:r.abort());errors=[];page.on('pageerror',lambda e:errors.append(str(e)));page.add_init_script('window.__events=[];window.webkit={messageHandlers:{nova:{postMessage:m=>window.__events.push(m)}}}');page.goto((ROOT/'nova_studio.html').as_uri())
 def event(m):page.evaluate('m=>novaReceive(m)',m)
 def send(text):
  event({'type':'state','ready':True,'phase':'idle','busy':False});page.locator('#dialogue-mode').select_option('dialogue');page.locator('#input').fill(text);page.locator('#send').click();return page.evaluate('window.__events.at(-1).id')
 def finish(id,ok,text=''):event({'type':'stream_end','id':id,'ok':ok,'text':text,'notice':'Synthetic error' if not ok else ''});event({'type':'state','phase':'idle','busy':False})
 id=send('test no chunks');event({'type':'stream_start','id':id});finish(id,False);assert page.locator('#input').input_value()=='test no chunks';assert page.evaluate('window.__events.filter(e=>e.type==="dialogue_send").length')==1
 id=send('recover partial');event({'type':'stream_start','id':id});event({'type':'stream_delta','id':id,'text':'partial'});page.locator('#input').fill('new draft');finish(id,False);assert page.locator('#input').input_value()=='new draft';assert page.locator('#restore-question').is_disabled();page.locator('#input').fill('');page.locator('#restore-question').click();assert page.locator('#input').input_value()=='recover partial';assert page.locator('.stream-status').last.inner_text()=='Неполный ответ'
 id=send('restart recovery');event({'type':'stream_start','id':id});event({'type':'stream_delta','id':id,'text':'before interruption'});event({'type':'state','ready':False,'phase':'error','busy':False,'retry':True,'retry_visible':True,'notice':'Synthetic watchdog'});assert page.locator('.stream-status').last.inner_text()=='Ответ прерван';event({'type':'state','ready':True,'phase':'idle','busy':False});page.locator('#restore-question').click();assert page.locator('#input').input_value()=='restart recovery';assert page.evaluate('window.__events.filter(e=>e.type==="dialogue_send").length')==3
 id=send('normal success');event({'type':'stream_start','id':id});finish(id,True,'complete');assert page.locator('#input').input_value()=='' and page.locator('#restore-question').is_hidden();assert not errors;print('PASS RC3 synthetic no-chunk/partial/crash recovery; new draft not overwritten; no replay; success unchanged')
 b.close()
