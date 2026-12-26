"""Text-only dialogue. No tools, no action execution, no retry of agent commands."""

class Dialogue:
    def __init__(self):
        self.turns=[]
        self.last=None

    def clear(self):
        self.turns=[]; self.last=None

    def ask(self,brain,text,provider,on_chunk,repeat=False,cancelled=lambda:False,style="",keep_context=True):
        if brain is None or cancelled():return '', False
        if repeat:
            if not self.last or not provider or provider==self.last['provider']:
                return '',False
            text=self.last['text']; context=list(self.last['context'])
        else:
            context=list(self.turns[-8:]) if keep_context else []
        if not isinstance(text,str) or not text.strip() or len(text)>4000:return '',False
        # Only the current text-chat context, never tool traces or private notes.
        messages=[{'role':'system','content':'Ты NOVA AI, текстовый помощник. Отвечай ясно на языке пользователя. Инструменты и выполнение действий недоступны; не утверждай, что выполнил действие.'+style}]
        messages.extend(context); messages.append({'role':'user','content':text})
        answer=brain.stream_chat(messages,max_tokens=1024,on_chunk=on_chunk,provider_id=provider or None,cancelled=cancelled)
        if cancelled() or not isinstance(answer,str) or not answer.strip():return '',False
        actual=getattr(brain,'_last_provider',None)
        self.turns=(context+[{'role':'user','content':text},{'role':'assistant','content':answer[:8000]}])[-8:] if keep_context else []
        self.last={'text':text,'context':context,'provider':actual} if keep_context else None
        return answer,True
