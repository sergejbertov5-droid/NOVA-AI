"""Actual browser via isolated bridge, no providers, filesystem memory or microphone."""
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
    send({'type':'state','ready':True,'phase':'idle'})
    page.locator('#tasks').click();assert last()['type']=='tasks_snapshot'
    send({'type':'tasks_snapshot','available':True,'pending':True,'active':[{'id':'t1','title':'Проверка проекта','state':'ждёт подтверждения','counts':{'total':5,'done':3,'percent':60,'failed':0},'step':'Ожидание решения','elapsed':12}],'history':[]})
    assert page.locator('progress').get_attribute('value')=='60'
    assert 'подтверждение' in page.locator('#workspace-notice').inner_text()
    page.screenshot(path=str(OUT/'NOVA-Tasks.png'))
    page.wait_for_timeout(1750);assert last()['type']=='tasks_snapshot'
    page.locator('#workspace-memory').click();assert last()['type']=='memory_list'
    send({'type':'memory_list','available':True,'items':[{'id':'a'*64,'fact':'Предпочитаю тёмную тему','category':'preference','important':True},{'id':'b'*64,'fact':'Проект: тестовый пример','category':'project','important':False}]})
    page.screenshot(path=str(OUT/'NOVA-Memory.png'))
    page.locator('.workspace-row').first.get_by_role('button',name='Удалить').click()
    assert last()['type']=='memory_prepare'
    send({'type':'memory_prepare','ok':True,'id':'a'*64,'token':'b'*32})
    assert page.locator('#memory-confirm').is_visible()
    page.locator('#memory-confirm-no').click()
    assert not page.locator('#memory-confirm').is_visible()
    assert not page.evaluate("messages.some(m=>m.type==='memory_delete')")
    page.locator('.workspace-row').first.get_by_role('button',name='Удалить').click()
    send({'type':'memory_prepare','ok':True,'id':'a'*64,'token':'c'*32})
    page.locator('#memory-confirm-yes').click()
    assert last()=={'type':'memory_delete','id':'a'*64,'token':'c'*32}
    page.locator('#workspace-close').click()
    page.set_viewport_size({'width':390,'height':430})
    page.locator('#workspace-mobile').click()
    assert page.locator('#workspace-shell').is_visible()
    page.screenshot(path=str(OUT/'NOVA-Tasks-mobile.png'))
    assert not errors,errors
    browser.close()
    print('PASS workspace browser: task progress, polling, pending, list, prepare, cancel, exact confirm, mobile, no JS errors')
