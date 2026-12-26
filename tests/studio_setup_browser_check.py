"""Actual Chromium using isolated synthetic bridge. No external API, microphone or app launch."""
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
    send({'type':'setup_status','available':True,'completed':False,'providers':[{'id':'test','model':'Synthetic model','cooldown':0}],'voice':{'state':'idle'}})
    assert page.locator('#setup-panel').is_visible()
    assert last()['type']=='setup_get'
    assert not page.evaluate("messages.some(m=>['setup_model_test','wake','preview'].includes(m.type))")
    assert page.locator('#setup-model-test').is_disabled()
    page.screenshot(path=str(OUT/'NOVA-Onboarding.png'))
    page.locator('#setup-voice').click();assert last()['type']=='setup_voice_test'
    send({'type':'setup_voice_scope','id':'voice-test'})
    send({'type':'playback','state':'speaking','id':'unrelated'})
    assert 'Воспроизведение началось' not in page.locator('#setup-voice-status').inner_text()
    send({'type':'playback','state':'speaking','id':'voice-test'})
    assert 'Воспроизведение началось' in page.locator('#setup-voice-status').inner_text()
    send({'type':'playback','state':'idle','id':'voice-test'})
    page.locator('#setup-provider').select_option('test')
    page.locator('#setup-model-test').click()
    assert last()['type']=='setup_model_test' and last()['provider']=='test' and last()['id']
    send({'type':'setup_model_result','ok':True,'notice':'Синтетический тест: ответ получен.'})
    assert 'Синтетический' in page.locator('#setup-model-status').inner_text()
    page.locator('#setup-complete').click();assert last()['type']=='setup_complete'
    page.locator('#local-actions').click();page.locator('#action-work').click()
    assert last()=={'type':'local_prepare','scenario':'work'}
    assert not page.evaluate("messages.some(m=>m.type==='local_confirm')")
    send({'type':'local_preview','token':'a'*32,'title':'Начать рабочий день','steps':['Открыть Finder','Открыть TextEdit','Открыть Калькулятор']})
    assert page.locator('#local-review').is_visible()
    page.screenshot(path=str(OUT/'NOVA-Local-Action.png'))
    page.locator('#local-cancel').click();assert last()['type']=='local_cancel'
    page.locator('#action-project').click();assert last()['scenario']=='project'
    send({'type':'local_preview','token':'b'*32,'title':'Подготовить проект','steps':['Открыть пример папки','Открыть TextEdit']})
    page.locator('#local-confirm').click();assert last()=={'type':'local_confirm','token':'b'*32}
    assert page.locator('#local-confirm').is_disabled()
    send({'type':'local_state','token':'b'*32,'state':'running','done':1,'total':2})
    assert '1 из 2' in page.locator('#local-result').inner_text()
    send({'type':'local_state','token':'b'*32,'state':'complete','notice':'macOS приняла запросы. Окна не проверены.'})
    assert 'Окна не проверены' in page.locator('#local-result').inner_text()
    page.locator('#workspace-close').click()
    page.set_viewport_size({'width':390,'height':430})
    page.locator('#workspace-mobile').click();page.locator('#workspace-setup').click()
    send({'type':'setup_status','available':True,'completed':True,'providers':[],'voice':{'state':'unavailable'}})
    assert page.locator('#setup-panel').is_visible()
    assert not errors,errors
    browser.close();print('PASS setup browser: no automatic tests, explicit provider, onboarding disposition, action preview/cancel/confirm, actual state, mobile, no JS exceptions')
