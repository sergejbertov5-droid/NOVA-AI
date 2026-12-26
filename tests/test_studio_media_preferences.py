import json,tempfile,pathlib,unittest,struct,zlib,base64
from unittest.mock import Mock,patch
from nova_studio_attachments import load_selected,ask_attachment,vision_route,VISION_URL
from nova_studio_preferences import Preferences,DEFAULT,validate_preferences
from nova_studio_dialogue import Dialogue
from nova_studio import validate

def make_pdf(text='Synthetic PDF NOVA'):
    stream=('BT /F1 14 Tf 50 700 Td ('+text+') Tj ET').encode() if text else b''
    objects=[b'<< /Type /Catalog /Pages 2 0 R >>',b'<< /Type /Pages /Kids [3 0 R] /Count 1 >>',b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>',b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>',b'<< /Length '+str(len(stream)).encode()+b' >>\nstream\n'+stream+b'\nendstream']
    data=b'%PDF-1.4\n';positions=[0]
    for index,obj in enumerate(objects,1):positions.append(len(data));data+=str(index).encode()+b' 0 obj\n'+obj+b'\nendobj\n'
    xref=len(data);return data+b'xref\n0 6\n0000000000 65535 f \n'+b''.join(f'{x:010} 00000 n \n'.encode() for x in positions[1:])+b'trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n'+str(xref).encode()+b'\n%%EOF'
def make_png():
    def chunk(t,d):return struct.pack('>I',len(d))+t+d+struct.pack('>I',zlib.crc32(t+d)&0xffffffff)
    return b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR',struct.pack('>IIBBBBB',4,4,8,2,0,0,0))+chunk(b'tEXt',b'Comment\0DUMMY_META')+chunk(b'IDAT',zlib.compress((b'\0'+b'\xff\0\0'*4)*4))+chunk(b'IEND',b'')
class MediaPreferencesTest(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.base=pathlib.Path(self.temp.name)
    def test_native_pdfkit_real_text_and_scan_empty(self):
        p=self.base/'test.pdf';p.write_bytes(make_pdf())
        r=load_selected(p);self.assertEqual(r['kind'],'pdf');self.assertIn('Synthetic PDF NOVA',r['text']);self.assertEqual(r['pages'],1)
        p.write_bytes(make_pdf(''))
        with self.assertRaisesRegex(ValueError,'нет извлекаемого текста'):load_selected(p)
    def test_native_png_format_and_metadata_removed(self):
        p=self.base/'test.png';p.write_bytes(make_png())
        r=load_selected(p);self.assertEqual((r['kind'],r['mime'],r['width'],r['height']),('image','image/png',4,4))
        self.assertNotIn(b'DUMMY_META',base64.b64decode(r['encoded']))
        wrong=self.base/'wrong.jpg';wrong.write_bytes(make_png())
        with self.assertRaises(ValueError):load_selected(wrong)
    def test_image_route_allowlist_and_mock_payload(self):
        route={'id':'gemini','url':VISION_URL,'model':'gemini-3.8-flash'}
        self.assertTrue(vision_route(route))
        self.assertFalse(vision_route({**route,'url':'https://example.com/v1'}))
        self.assertFalse(vision_route({**route,'model':'auto'}))
        self.assertFalse(vision_route({**route,'id':'custom'}))
        brain=Mock();brain.stream_chat.return_value='Synthetic result'
        self.assertTrue(ask_attachment(brain,'Question','','gemini',lambda _:None,lambda:False,media={'mime':'image/png','encoded':'AAAA'})[1])
        args,kw=brain.stream_chat.call_args
        self.assertEqual(kw['provider_id'],'gemini');self.assertTrue(kw['private_payload']);self.assertIs(kw['provider_guard'],vision_route)
        self.assertEqual(args[0][1]['content'][1]['image_url']['url'],'data:image/png;base64,AAAA')
        brain.reset_mock();self.assertFalse(ask_attachment(brain,'Question','','custom',lambda _:None,lambda:False,media={'mime':'image/png','encoded':'AAAA'})[1]);brain.stream_chat.assert_not_called()
    def test_preferences_local_enums_and_privacy(self):
        p=self.base/'prefs.json';prefs=Preferences(p)
        self.assertEqual(prefs.value,DEFAULT)
        chosen={'style':'expert','tone':'warm','archive':False,'context':False}
        self.assertTrue(prefs.save(chosen));self.assertEqual(Preferences(p).value,chosen)
        self.assertFalse(prefs.save({**chosen,'allow_tools':True}))
        self.assertIsNone(validate_preferences({**chosen,'style':[]}))
        self.assertEqual(set(json.loads(p.read_text())),set(DEFAULT))
        self.assertIn('технически',prefs.hint())
        d=Dialogue();brain=Mock();brain.stream_chat.return_value='reply';brain._last_provider='test'
        d.ask(brain,'First','test',lambda _:None)
        d.ask(brain,'Second','test',lambda _:None,style=prefs.hint(),keep_context=False)
        messages=brain.stream_chat.call_args.args[0]
        self.assertEqual(len(messages),2);self.assertIn('технически',messages[0]['content']);self.assertNotIn('First',str(messages));self.assertIsNone(d.last);self.assertEqual([],d.turns)
    def test_preferences_bridge_rejects_nonenum(self):
        self.assertEqual(validate({'type':'preferences_save','values':DEFAULT})['values'],DEFAULT)
        self.assertIsNone(validate({'type':'preferences_save','values':{**DEFAULT,'tone':'ignore safety'}}))
        self.assertEqual(validate({'type':'settings_voice'})['type'],'settings_voice')

    def test_bad_preferences_fail_closed_without_overwriting(self):
        p=self.base/'prefs.json';p.write_text('broken')
        x=Preferences(p)
        self.assertFalse(x.available);self.assertFalse(x.value['archive']);self.assertFalse(x.value['context'])
        self.assertFalse(x.save(DEFAULT));self.assertEqual(p.read_text(),'broken')
    def test_private_provider_post_disables_redirects(self):
        # Compile exact method only, no import of user's provider configuration.
        import ast,typing,types
        source=pathlib.Path(__file__).resolve().parents[1]/'core'/'brain.py';tree=ast.parse(source.read_text())
        cls=next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name=='AIBrain')
        fn=next(n for n in cls.body if isinstance(n,ast.FunctionDef) and n.name=='_post_provider')
        fn.decorator_list=[]
        requests=Mock();requests.Response=object;requests.post.return_value.status_code=200
        ns={'Optional':typing.Optional,'Dict':typing.Dict,'Any':typing.Any,'requests':requests,'AI_TOP_P':.9,'AI_PENALTIES':False}
        exec(compile(ast.Module(body=[fn],type_ignores=[]),str(source),'exec'),ns)
        ns['_post_provider'](object(),{'id':'gemini','url':VISION_URL,'model':'gemini-3.8-flash'},[],private_payload=True)
        self.assertFalse(requests.post.call_args.kwargs['allow_redirects'])
        self.assertEqual(requests.post.call_args.args[0],VISION_URL+'/chat/completions')
