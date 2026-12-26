"""Actual Chromium, isolated synthetic bridge. Never opens real file picker or microphone."""
import os
from pathlib import Path
from playwright.sync_api import sync_playwright
ROOT=Path(__file__).resolve().parents[1]
OUT=Path(os.environ['NOVA_TEST_ARTIFACTS']);OUT.mkdir(parents=True,exist_ok=True)
with sync_playwright() as p:
    browser=p.chromium.launch(executable_path=str(Path.home()/"Library/Caches/ms-playwright/chromium-1117/chrome-mac/Chromium.app/Contents/MacOS/Chromium"),headless=True,args=["--no-sandbox"])
    page=browser.new_page(viewport={"width":985,"height":690},device_scale_factor=1)
    page.route("http**/*",lambda route:route.abort())
    errors=[];page.on("pageerror",lambda e: errors.append(str(e)))
    page.add_init_script("window.messages=[];window.webkit={messageHandlers:{nova:{postMessage:m=>messages.push(m)}}}")
    page.goto((ROOT/"nova_studio.html").as_uri())
    def send(m):page.evaluate("(m)=>novaReceive(m)",m)
    def last():return page.evaluate("messages.at(-1)")
    send({'type':'state','ready':True,'phase':'idle','voice':True,'dictation_mode':'native'})
    send({'type':'playback','state':'synthesizing','id':'a'*32})
    assert page.locator('#stop-speech').is_visible()
    page.locator('#stop-speech').click();assert last()=={'type':'stop_speech','id':'a'*32}
    send({'type':'playback','state':'idle','id':'a'*32,'can_resume':True})
    page.locator('#voice-resume').click();assert last()=={'type':'voice_resume','id':'a'*32}
    send({'type':'playback','state':'speaking','id':'a'*32})
    page.locator('#wake').click();assert last()=={'type':'stop_speech','id':'a'*32}
    send({'type':'playback','state':'idle','id':'a'*32,'can_resume':True})
    assert last()['type']=='wake'
    send({'type':'speech_end','notice':'Изолированный тест'})
    page.locator('#attach').click();assert last()['type']=='attachment_choose'
    send({'type':'attachment_selected','name':'example.txt','size':520,'token':'b'*32})
    send({'type':'provider','confirmed':False,'choices':[{'id':'test','model':'Synthetic model','cooldown':0}]})
    page.locator('#input').fill('Кратко опиши этот файл.')
    assert page.locator('#send').is_disabled()
    page.locator('#dialogue-provider').select_option('test')
    assert page.locator('#send').is_enabled()
    page.screenshot(path=str(OUT/'NOVA-Text-Attachment.png'))
    page.locator('#send').click();request=last()
    assert request['type']=='attachment_submit' and request['token']=='b'*32 and request['provider']=='test'
    assert 'content' not in request and 'path' not in request
    send({'type':'attachment_cleared'})
    send({'type':'stream_end','id':request['id'],'ok':True,'text':'Изолированный ответ'})
    send({'type':'state','ready':True,'phase':'idle','busy':False})
    page.locator('#diagnostics').click();assert last()['type']=='diagnostics'
    send({'type':'diagnostics','providers':[{'id':'test','model':'Synthetic model','cooldown':0},{'id':'backup','model':'Synthetic fallback','cooldown':120}],'voice':{'state':'unavailable','reason':'provider_quota'},'recovery':True})
    assert 'Лимит провайдера' in page.locator('#workspace-list').inner_text()
    page.screenshot(path=str(OUT/'NOVA-Diagnostics.png'))
    page.locator('#workspace-tasks').click()
    send({'type':'tasks_snapshot','available':True,'pending':False,'active':[],'history':[],'recovery':{'available':True,'interrupted':[{'id':'c'*32,'kind':'assistant','at':1760000000}]}})
    assert 'Повторите запрос вручную' in page.locator('#workspace-list').inner_text()
    page.screenshot(path=str(OUT/'NOVA-Recovery.png'))
    assert not errors,errors
    browser.close()
    print('PASS session browser: scoped stop, explicit replay, interruption before microphone, file picker event, explicit provider, no path/content in JS request, diagnostics, recovery; no JS errors')
