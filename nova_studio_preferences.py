"""Small enum-only Studio preferences; no credentials, tool rights or prompts."""
from pathlib import Path
import json
from core.secure_write import secure_write_json

DEFAULT={'style':'neutral','tone':'professional','archive':True,'context':True}
STYLES={'neutral':'Отвечай сбалансированно и ясно.','concise':'Отвечай кратко, сначала главное.','expert':'Давай технически точные объяснения и существенные детали.'}
TONES={'professional':'Сохраняй профессиональный тон.','warm':'Говори спокойно и доброжелательно.','direct':'Говори прямо и без лишних вступлений.'}

def validate_preferences(value):
    if not isinstance(value,dict) or set(value)!=set(DEFAULT):return None
    if not isinstance(value.get('style'),str) or not isinstance(value.get('tone'),str) or value.get('style') not in STYLES or value.get('tone') not in TONES:return None
    if not isinstance(value.get('archive'),bool) or not isinstance(value.get('context'),bool):return None
    return dict(value)

class Preferences:
    def __init__(self,path):
        self.path=Path(path);self.value=dict(DEFAULT);self.available=True
        try:
            stored=validate_preferences(json.loads(self.path.read_text(encoding='utf-8')))
            if stored is None:raise ValueError()
            self.value=stored
        except FileNotFoundError:pass
        except (OSError,ValueError,TypeError):
            self.available=False
            self.value={**DEFAULT,'archive':False,'context':False}  # fail closed; preserve corrupt file
    def save(self,value):
        valid=validate_preferences(value)
        if not self.available or valid is None:return False
        try:secure_write_json(self.path,valid)
        except OSError:return False
        self.value=valid;return True
    def hint(self):
        return '\nСтиль ответа: '+STYLES[self.value['style']]+' '+TONES[self.value['tone']]
