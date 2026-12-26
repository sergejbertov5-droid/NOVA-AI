"""Isolated native media decoder. Only bytes from stdin, no paths or network."""
import base64,json,sys
MAX_BYTES=5*1024*1024
MAX_CHARS=16000

def pdf(data):
    import objc
    from Foundation import NSBundle,NSData
    bundle=NSBundle.bundleWithPath_('/System/Library/Frameworks/PDFKit.framework')
    if not bundle or not bundle.load():raise ValueError('PDFKit недоступен.')
    doc=objc.lookUpClass('PDFDocument').alloc().initWithData_(NSData.dataWithBytes_length_(data,len(data)))
    if not doc or doc.isLocked() or doc.isEncrypted():raise ValueError('PDF повреждён или защищён паролем.')
    pages=int(doc.pageCount())
    if not 0<pages<=20:raise ValueError('PDF должен содержать не более 20 страниц.')
    out=[];size=0;with_text=0
    for i in range(pages):
        page=doc.pageAtIndex_(i)
        text=str(page.string() or '').strip() if page else ''
        if not text:continue
        with_text+=1
        segment='[Страница '+str(i+1)+']\n'+text
        size+=len(segment)+2
        if size>MAX_CHARS:raise ValueError('Извлечённый текст PDF превышает 16 000 символов. Разделите документ.')
        out.append(segment)
    if not out:raise ValueError('В PDF нет извлекаемого текста. Сканы требуют OCR, который пока не подключён.')
    return {'kind':'pdf','text':'\n\n'.join(out),'pages':pages,'text_pages':with_text}

def image(data,expected):
    import Quartz as Q
    from Foundation import NSData,NSMutableData
    source=Q.CGImageSourceCreateWithData(NSData.dataWithBytes_length_(data,len(data)),None)
    kind=str(Q.CGImageSourceGetType(source)) if source else ''
    if kind!=expected or Q.CGImageSourceGetCount(source)!=1:raise ValueError('Формат изображения не совпадает или изображение повреждено.')
    props=Q.CGImageSourceCopyPropertiesAtIndex(source,0,None)
    width=int(props.get(Q.kCGImagePropertyPixelWidth,0));height=int(props.get(Q.kCGImagePropertyPixelHeight,0))
    if not 0<width<=4096 or not 0<height<=4096 or width*height>12_000_000:raise ValueError('Максимум 4096×4096 и 12 млн пикселей.')
    # Decode and re-encode, never pass EXIF/GPS or other source metadata.
    img=Q.CGImageSourceCreateThumbnailAtIndex(source,0,{Q.kCGImageSourceCreateThumbnailFromImageAlways:True,Q.kCGImageSourceThumbnailMaxPixelSize:2048,Q.kCGImageSourceCreateThumbnailWithTransform:True})
    if not img:raise ValueError('Не удалось декодировать изображение.')
    result=NSMutableData.data()
    destination=Q.CGImageDestinationCreateWithData(result,expected,1,None)
    if not destination:raise ValueError('Не удалось подготовить изображение.')
    Q.CGImageDestinationAddImage(destination,img,{Q.kCGImageDestinationLossyCompressionQuality:.88} if expected=='public.jpeg' else {})
    if not Q.CGImageDestinationFinalize(destination):raise ValueError('Не удалось подготовить изображение.')
    raw=bytes(result)
    if not raw or len(raw)>MAX_BYTES:raise ValueError('Подготовленное изображение превышает 5 МБ.')
    preview=Q.CGImageSourceCreateThumbnailAtIndex(source,0,{Q.kCGImageSourceCreateThumbnailFromImageAlways:True,Q.kCGImageSourceThumbnailMaxPixelSize:112,Q.kCGImageSourceCreateThumbnailWithTransform:True})
    preview_data=NSMutableData.data()
    thumb=Q.CGImageDestinationCreateWithData(preview_data,'public.png',1,None)
    preview_text=''
    if preview and thumb:
        Q.CGImageDestinationAddImage(thumb,preview,{})
        if Q.CGImageDestinationFinalize(thumb) and len(bytes(preview_data))<=65536:preview_text=base64.b64encode(bytes(preview_data)).decode('ascii')
    return {'kind':'image','mime':'image/jpeg' if expected=='public.jpeg' else 'image/png','width':int(Q.CGImageGetWidth(img)),'height':int(Q.CGImageGetHeight(img)),'encoded':base64.b64encode(raw).decode('ascii'),'preview':preview_text}

def main():
    data=sys.stdin.buffer.read(MAX_BYTES+1)
    if not data or len(data)>MAX_BYTES:return {'error':'Файл превышает 5 МБ.'}
    kind=sys.argv[1]
    if kind=='pdf':
        if not data.startswith(b'%PDF-'):raise ValueError('Файл не является PDF.')
        return pdf(data)
    if kind in ('public.jpeg','public.png'):return image(data,kind)
    raise ValueError('Формат не поддерживается.')
if __name__=='__main__':
    try:out=main()
    except ValueError as e:out={'error':str(e)}
    except Exception:out={'error':'Не удалось прочитать файл локальным декодером.'}
    print(json.dumps(out,ensure_ascii=True))
