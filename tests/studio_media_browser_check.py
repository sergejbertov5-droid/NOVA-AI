"""Media and preferences actual Chromium smoke using only synthetic bridge data."""
import os,base64,struct,zlib
from pathlib import Path
from playwright.sync_api import sync_playwright
ROOT=Path(__file__).resolve().parents[1]
OUT=Path(os.environ['NOVA_TEST_ARTIFACTS']);OUT.mkdir(parents=True,exist_ok=True)
def png():
    def chunk(t,d):return struct.pack('>I',len(d))+t+d+struct.pack('>I',zlib.crc32(t+d)&0xffffffff)
    rows=b''.join(b'\0'+b''.join(bytes((50+x*6,110+y*5,180)) for x in range(24)) for y in range(24))
    raw=b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR',struct.pack('>IIBBBBB',24,24,8,2,0,0,0))+chunk(b'IDAT',zlib.compress(rows))+chunk(b'IEND',b'')
    return base64.b64encode(raw).decode()
with sync_playwright() as p:
    browser=p.chromium.launch(executable_path=str(Path.home()/"Library/Caches/ms-playwright/chromium-1117/chrome-mac/Chromium.app/Contents/MacOS/Chromium"),headless=True,args=["--no-sandbox"])
    page=browser.new_page(viewport={"width":985,"height":690},device_scale_factor=1)
    page.route("http**/*",lambda route:route.abort())
    errors=[];page.on("pageerror",lambda e: errors.append(str(e)))
    page.add_init_script("window.messages=[];window.webkit={messageHandlers:{nova:{postMessage:m=>messages.push(m)}}}")
    page.goto((ROOT/"nova_studio.html").as_uri())
    def send(m):page.evaluate("(m)=>novaReceive(m)",m)
    def last():return page.evaluate("messages.at(-1)")
    send({'type':'state','ready':True,'phase':'idle'})
    send({'type':'provider','confirmed':False,'choices':[{'id':'text-only','model':'Synthetic','cooldown':0,'vision':False},{'id':'gemini','model':'gemini-3.8-flash','cooldown':0,'vision':True}]})
    page.locator('#attach').click();assert last()['type']=='attachment_choose'
    send({'type':'attachment_selected','name':'example.pdf','size':2048,'token':'a'*32,'kind':'pdf','pages':2,'text_pages':1})
    assert '1/2' in page.locator('#attachment-name').inner_text() and 'извлечённый текст' in page.locator('#attachment-help').inner_text()
    page.screenshot(path=str(OUT/'NOVA-PDF.png'))
    send({'type':'attachment_cleared'})
    send({'type':'attachment_selected','name':'synthetic-screenshot.png','size':45000,'token':'b'*32,'kind':'image','width':1920,'height':1080,'preview':png()})
    assert page.locator('#attachment-preview').is_visible()
    assert page.locator('#dialogue-provider option').count()==2
    assert page.locator('#dialogue-provider option[value="text-only"]').count()==0
    page.locator('#input').fill('Что видно на изображении?')
    assert page.locator('#send').is_disabled()
    page.locator('#dialogue-provider').select_option('gemini')
    assert page.locator('#send').is_enabled()
    page.screenshot(path=str(OUT/'NOVA-Image.png'))
    page.locator('#send').click();request=last()
    assert request['type']=='attachment_submit' and request['provider']=='gemini'
    assert not {'content','preview','path','encoded'}.intersection(request)
    send({'type':'attachment_cleared'})
    assert page.locator('#attachment-preview').get_attribute('src') is None
    send({'type':'stream_end','id':request['id'],'ok':True,'text':'Изолированный ответ'})
    send({'type':'state','ready':True,'phase':'idle','busy':False})
    page.locator('#preferences').click();assert last()['type']=='preferences_get'
    send({'type':'preferences','available':True,'values':{'style':'expert','tone':'warm','archive':False,'context':False}})
    assert page.locator('#prefs-style').input_value()=='expert' and not page.locator('#prefs-archive').is_checked()
    page.screenshot(path=str(OUT/'NOVA-Preferences.png'))
    page.locator('#prefs-save').click()
    assert last()=={'type':'preferences_save','values':{'style':'expert','tone':'warm','archive':False,'context':False}}
    page.locator('#prefs-voice').click();assert last()['type']=='settings_voice'
    page.locator('#workspace-close').click()
    # Test hidden and reduced motion stop without system or privacy changes.
    page.evaluate("Object.defineProperty(document,'hidden',{value:true,configurable:true});document.dispatchEvent(new Event('visibilitychange'))")
    before=page.locator('#orb').evaluate("e=>e.toDataURL()")
    page.wait_for_timeout(300)
    assert page.locator('#orb').evaluate("e=>e.toDataURL()")==before
    assert not errors,errors
    browser.close()
    print('PASS media browser: PDF page count, image preview, exact vision options, explicit send no encoded bytes in JS request, preferences get/save, existing voice settings, hidden stops animation')
