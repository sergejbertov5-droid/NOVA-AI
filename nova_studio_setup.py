"""First-launch state contains only a completion flag; no keys or test responses."""
from pathlib import Path
import json
from core.secure_write import secure_write_json

class SetupState:
    def __init__(self,path):
        self.path=Path(path);self.completed=False;self.available=True
        try:
            raw=json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(raw,dict) or set(raw)!={"completed"} or not isinstance(raw["completed"],bool):raise ValueError()
            self.completed=raw["completed"]
        except FileNotFoundError:pass
        except (OSError,ValueError,TypeError):self.available=False
    def complete(self):
        if not self.available:return False
        try:secure_write_json(self.path,{"completed":True})
        except OSError:return False
        self.completed=True;return True

def model_test(brain,provider):
    """Explicit synthetic test, one selected provider, no real data or tools."""
    if brain is None or not provider:return False
    result=brain.stream_chat([{"role":"system","content":"Reply with a short plain-text greeting. No tools."},{"role":"user","content":"NOVA readiness test."}],max_tokens=32,provider_id=provider,private_payload=True)
    return bool(isinstance(result,str) and result.strip() and getattr(brain,"_last_provider",None)==provider)
