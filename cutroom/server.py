"""Loopback-only Cutroom server."""
import os, sys, socket, mimetypes, webbrowser
from concurrent.futures import ThreadPoolExecutor
from http.server import ThreadingHTTPServer,BaseHTTPRequestHandler
from urllib.parse import urlsplit,parse_qsl
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
from pipeline import (BASE,WORK,OUTPUT,SKILL,LOCK,ID,Problem,Cancelled,PRESETS,ingest,export,finish,clean_media,
                      edit,get,uid,clip_by_id,checked_link,logging,threading,shutil,time,json,re)
HOST='127.0.0.1'
PORT=48764
ORIGIN=f'http://{HOST}:{PORT}'
POOL=ThreadPoolExecutor(max_workers=1)
JOB={}
CANCEL=threading.Event()
FORMATS={'.mp4','.m4v','.webm','.mkv','.avi','.flv','.mov','.ts','.mts'}
WEB=BASE/'web'

def job(folder,fn,*args):
    with LOCK:
        if JOB.get('busy'):raise Problem('Another task is running. Wait for it to finish.')
        JOB.clear()
        CANCEL.clear()
        JOB.update(busy=True,folder=folder.name,step='Starting',percent=1,token=uid(),kind=fn.__name__)
    def progress(label,n):
        with LOCK:
            if not CANCEL.is_set():JOB.update(step=label,percent=max(n,JOB['percent']))
    def run():
        try:
            if fn==export:key=export(folder,args[0],progress,args[1],CANCEL)
            else:key=fn(folder,*args,progress)
            with LOCK:JOB.update(busy=False,done=key,percent=100)
        except Cancelled:
            with LOCK:JOB.update(busy=False,cancelled=True,done=folder.name,step='Export cancelled')
        except Exception as ex:
            logging.exception('Job failed')
            reason=str(ex) if isinstance(ex,Problem) else ('Could not process the source. Check the file, available disk space and local tools.' if fn==ingest else 'Render failed. Check your disk space and try again. Unfinished drafts are retained.')
            with LOCK:JOB.update(busy=False,error=reason)
    POOL.submit(run)
    return JOB.copy()

def projects():
    result=[]
    for f in WORK.glob('*/project.json'):
        if not ID.fullmatch(f.parent.name):continue
        try:
            p=get(f.parent)
            clips=[c for c in p['clips'] if c['state']!='discarded']
            if not clips:continue
            result.append(dict(id=p['id'],name=p['name'],created=p['created'],count=len(clips),
                drafts=sum(c['state']=='draft' for c in clips),poster=clips[0]['id'],modified=f.stat().st_mtime))
        except (OSError,KeyError,ValueError):continue
    return sorted(result,key=lambda p:-p['modified'])

class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):pass
    def headers_for(self,status,mime,length):
        self.send_response(status)
        self.send_header('Content-Type',mime)
        self.send_header('Content-Length',str(length))
        self.send_header('Cache-Control','no-store')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Referrer-Policy','no-referrer')
        self.send_header('Content-Security-Policy',"default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' blob:; media-src 'self' blob:; frame-ancestors 'none'; base-uri 'none'; object-src 'none'")
    def reply(self,obj,status=200):
        data=json.dumps(obj,ensure_ascii=False).encode()
        self.headers_for(status,'application/json; charset=utf-8',len(data))
        self.end_headers()
        self.wfile.write(data)
    def file(self,path,download=False):
        with path.open('rb') as f:
            size=os.fstat(f.fileno()).st_size
            end=size-1
            a=0
            match=re.fullmatch(r'bytes=(\d+)-(\d*)',self.headers.get('Range',''))
            if match:
                a=int(match[1])
                if match[2]:end=min(end,int(match[2]))
                if a>end:return self.send_error(416)
            mime={'.js':'text/javascript','.mp4':'video/mp4','.svg':'image/svg+xml','.txt':'text/plain; charset=utf-8'}.get(path.suffix) or mimetypes.guess_type(path.name)[0] or 'application/octet-stream'
            self.headers_for(206 if match else 200,mime,end-a+1)
            if match:self.send_header('Content-Range',f'bytes {a}-{end}/{size}')
            self.send_header('Accept-Ranges','bytes')
            if download:
                from urllib.parse import quote
                self.send_header('Content-Disposition',"attachment; filename*=UTF-8''"+quote(path.name))
            self.end_headers()
            f.seek(a)
            left=end-a+1
            while left:
                buf=f.read(min(256*1024,left))
                if not buf:break
                self.wfile.write(buf)
                left-=len(buf)
    def new(self,query,n):
        options=dict(parse_qsl(query))
        if n:
            ext=Path(options.pop('file','')).suffix.lower()
            if ext not in FORMATS:raise Problem('Choose an MP4, MOV, MKV, WebM or another supported video file.')
            if n+2*1024**3>shutil.disk_usage(WORK).free:raise Problem('Free some disk space before importing.')
            options.pop('url',None)
        else:checked_link(options.get('url',''))
        d=WORK/uid()
        cache=d/'incoming'
        cache.mkdir(parents=True)
        try:
            if n:
                with (cache/('upload'+ext)).open('xb') as stream:
                    while n:
                        buf=self.rfile.read(min(n,1024*1024))
                        if not buf:raise Problem('Upload interrupted.')
                        stream.write(buf)
                        n-=len(buf)
            result=job(d,ingest,options)
        except Exception:
            shutil.rmtree(d,ignore_errors=True)
            raise
        self.reply(result)
    def route(self,post):
        self.connection.settimeout(120)
        host=self.headers.get('Host','')
        if host not in (f'{HOST}:{PORT}',f'localhost:{PORT}'):return self.send_error(403)
        path=urlsplit(self.path)
        pieces=path.path.strip('/').split('/')
        op=pieces[0]
        if post:
            if self.headers.get('X-Cutroom')!='1' or self.headers.get('Origin','http://'+host)!='http://'+host:
                return self.send_error(403)
            n=int(self.headers.get('Content-Length','0'))
            if n<0:raise Problem('Invalid request.')
            if op=='import':return self.new(path.query,n)
            if n>3000000:raise Problem('This edit is too large.')
            obj=json.loads(self.rfile.read(n))
            if op=='cancel':
                with LOCK:
                    if JOB.get('kind')!='export' or JOB.get('token')!=obj.get('token'):
                        raise Problem('This export is no longer active.')
                    if JOB.get('busy'):
                        CANCEL.set()
                        JOB.update(step='Cancelling export…',cancelling=True)
                    return self.reply(JOB.copy())
        elif len(pieces)==1:
            if op in ('','index.html','style.css','app.js','logo.svg'):return self.file(WEB/(op or 'index.html'))
            if op=='font':return self.file(SKILL/'assets/fonts/Anton-Regular.ttf')
            if op=='health':return self.reply({'app':'Cutroom'})
            if op=='status':
                with LOCK:status=JOB.copy()
                return self.reply(status)
            if op=='projects':return self.reply(projects())
        if len(pieces)<2 or not ID.fullmatch(pieces[1]):return self.send_error(404)
        folder=WORK/pieces[1]
        if post:
            with LOCK:
                if JOB.get('busy') and JOB.get('folder')==folder.name:raise Problem('This project is being processed.')
                if op=='save':return self.reply(edit(folder,obj))
                if op=='export':
                    quality=obj.get('quality','original')
                    if quality not in PRESETS:raise Problem('Unknown export quality.')
                    return self.reply(job(folder,export,obj['ids'],quality))
                if op=='discard':
                    c=clip_by_id(get(folder),obj['id'])
                    if c['state']!='draft':raise Problem('Already finished.')
                    finish(folder,c['id'],'discarded')
                    return self.reply({'ok':True})
        else:
            p=get(folder)
            if op=='project':return self.reply(p)
            if op=='media' and len(pieces)==4:
                c=clip_by_id(p,pieces[2])
                d=folder/c['id']
                kind=pieces[3]
                if kind in ('poster','strip','frames'):return self.file(d/(kind+'.jpg'))
                if c['state']=='draft' and kind=='video':
                    f=d/'preview.mp4'
                    return self.file(f if f.exists() else d/'src.mp4')
                if c['state']=='exported' and kind in ('video','mp4','cues.txt','post.txt'):
                    return self.file(OUTPUT/(c['stem']+'.'+('mp4' if kind=='video' else kind)),kind!='video')
        self.send_error(404)
    def handle_app(self,post):
        try:self.route(post)
        except (ConnectionError,TimeoutError):pass
        except Exception as ex:
            if not isinstance(ex,Problem):logging.exception('Request failed')
            self.reply(dict(error=str(ex) if isinstance(ex,Problem) else 'This file or project is unavailable. Reload and try again.'),400)
    def do_GET(self):self.handle_app(False)
    def do_POST(self):self.handle_app(True)

def recover():
    for d in WORK.iterdir():
        if not d.is_dir() or d.is_symlink() or d.resolve().parent!=WORK.resolve():continue
        if d.name.startswith('render-') or (ID.fullmatch(d.name) and not (d/'project.json').exists() and (d/'incoming').is_dir()):
            shutil.rmtree(d,ignore_errors=True)
        elif ID.fullmatch(d.name) and (d/'project.json').exists():
            try:
                for c in get(d)['clips']:
                    if c['state']!='draft':clean_media(d/c['id'])
            except Exception:logging.exception('Cleanup failed')

if __name__=='__main__':
    WORK.mkdir(exist_ok=True)
    logging.basicConfig(filename=WORK/'app.log',level=logging.WARNING,encoding='utf8')
    class Local(ThreadingHTTPServer):
        allow_reuse_address=False
    try:server=Local((HOST,PORT),Handler)
    except OSError:
        import urllib.request
        if json.load(urllib.request.urlopen(ORIGIN+'/health',timeout=3)).get('app')!='Cutroom':raise
        webbrowser.open(ORIGIN)
    else:
        recover()
        if '--no-open' not in sys.argv:threading.Timer(.5,webbrowser.open,[ORIGIN]).start()
        server.serve_forever()
