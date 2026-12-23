"""Local project management for the bundled clipping engine."""
from pathlib import Path
import os, sys, json, uuid, time, subprocess, shutil, tempfile, re, threading, logging
from urllib.parse import urlsplit

BASE=Path(__file__).resolve().parent
SKILL=BASE/'engine'
SCRIPTS=SKILL/'scripts'
WORK=BASE/'work'
OUTPUT=BASE.parent/'output'/'Cutroom'
PY=Path(sys.executable).with_name('python.exe')
os.environ['HF_HUB_OFFLINE']='1'
os.environ['PYTHONDONTWRITEBYTECODE']='1'
os.environ['PATH']=os.pathsep.join([str(PY.parent),str(PY.parent/'Scripts'),*[
    str(p.parent) for p in (Path.home()/'AppData/Local/Microsoft/WinGet/Packages').glob('Gyan.FFmpeg_*/ffmpeg*/bin/ffmpeg.exe')
],os.environ['PATH']])
sys.path.insert(0,str(SCRIPTS))
import common, render, dialogue, find_moments
import numpy as np
LOCK=threading.RLock()
ID=re.compile('[a-f0-9]{16}')
class Problem(ValueError): pass
class Cancelled(Exception): pass
PRESETS={'fast':(720,1280,30),'balanced':(1080,1920,30),'original':(1080,1920,60)}

def uid():
    return uuid.uuid4().hex[:16]

def save(path,data):
    path.parent.mkdir(parents=True,exist_ok=True)
    temp=path.with_suffix('.tmp')
    temp.write_text(json.dumps(data,ensure_ascii=False,allow_nan=False),encoding='utf8')
    temp.replace(path)

def get(folder):
    return common.load_json(folder/'project.json')

def run(*args,timeout=14400):
    p=subprocess.run(list(map(str,args)),capture_output=True,encoding='utf8',errors='replace',
                     timeout=timeout,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    if p.returncode:
        raise RuntimeError((p.stderr or p.stdout)[-1600:])
    return p.stdout

def skill(script,*args):
    return run(PY,'-I','-B','-u',SCRIPTS/(script+'.py'),*args)

def ff(*args):
    run('ffmpeg','-nostdin','-loglevel','error','-y',*args)

def checked_link(url):
    p=urlsplit(url)
    sites=('youtube.com','youtu.be','twitch.tv','kick.com','vimeo.com','streamable.com','tiktok.com','instagram.com','dailymotion.com','facebook.com','fb.watch')
    if (p.scheme!='https' or not p.hostname or p.username or p.password or p.port not in (None,443)
        or not any(p.hostname==h or p.hostname.endswith('.'+h) for h in sites)):
        raise Problem('Paste a public HTTPS video link from a supported site, or upload the recording.')
    return url

def fetch(link,d,section=None):
    try:
        skill('fetch','get',link,'--out',d,*(['--section',section] if section else []))
        return Path(common.load_json(d/'src.meta.json')['file'])
    except (RuntimeError,KeyError,OSError) as e:
        raise Problem('Could not fetch this public video. Check the link or upload your recording. Live and sign-in-only videos are unsupported.') from e

def analyze(path,d):
    probe=common.probe(str(path))
    if not probe['width'] or probe['duration']<.5:raise Problem('Choose a video at least half a second long.')
    if probe['has_audio']:
        skill('analyze',path,'--out',d)
        return common.load_json(d/'analysis.json')
    a=dict(video=str(path),probe=probe,words=[],segments=[],candidates=[])
    save(d/'analysis.json',a)
    return a

def candidates(an):
    dur=an['probe']['duration']
    if dur<=26 or not an['candidates']:
        return [dict(start=0,end=min(dur,25) if dur>30 else dur,score=0,text='')]
    return an['candidates']

def rank(moments):
    # Scores and candidate boundaries come directly from the skill. Discard
    # competing excerpts of one story, and surface the choices for review.
    kept,skipped=[],[]
    for m in sorted(moments,key=lambda item:-item['score']):
        reason=''
        if any(min(k['end'],m['end'])-max(k['start'],m['start'])>4 for k in kept):
            reason='Overlaps a higher-ranked moment'
        elif kept and m.get('tags')==['loud'] and not m.get('text','').strip():
            reason='Volume jump without dialogue'
        elif len(kept)>=8:reason='Outside the top eight'
        if reason:skipped.append(dict(start=m['start'],reason=reason))
        else:kept.append(m)
    return kept,skipped

def post(an,plan,name,creator):
    segs=plan['segments']
    words=[w for w in an['words'] if any(s['src_start']<=w['s']<s['src_end'] for s in segs)]
    lines=[l['text'] for l in dialogue.sentences(words)]
    def weight(t):
        return 7*bool(find_moments.MONEY.search(t))+4*bool(find_moments.SHOCK_PHRASE.search(t))+2*('?' in t or '!' in t)+min(len(t),50)/20-max(0,len(t)-70)/9
    quote=max(lines,key=weight,default='')
    quote=' '.join(quote.split()[:12]).strip(' .,')
    amount=re.search(r'\$\s?[\d,.]+[kK]?|\b[\d,]+ (?:bucks|dollars|grand)\b',' '.join(lines),re.I)
    who=creator.strip() or 'Streamer'
    detail=(quote[:70] or name[:60]).strip()
    ideas=[f'{who} Said “{detail}” 😭' if quote else f'{who} Reacted to {detail} 😭',
           f'{who} Reacted to “{detail}” 😭', f'{who} on {name[:56]} 😭']
    if amount:ideas[0]=f'{who} Reacted to {amount[0].rstrip(".")} 😭💸'
    if len(set(ideas))<3:ideas[1]=f'{name[:58]} | {who} Highlights'
    tags=[re.sub(r'\W','',creator)]+(['Money'] if amount else [])+['StreamHighlights','StreamerClips','Reaction','Shorts','Clips']
    return dict(title=ideas[0],ideas=ideas,description=' '.join(lines)[:480] or name,
                hashtags=' '.join('#'+t for t in dict.fromkeys(tags) if t))

def sheet(src,d,duration):
    try:
        skill('analyze',src,'--out',d,'--sheet',0,duration,'--every',.5)
        next(d.glob('sheet_*.jpg')).replace(d/'frames.jpg')
    except (OSError,StopIteration,RuntimeError):
        logging.exception('Frame sheet unavailable')

def prepare(d,src,start,end,m,name,creator,an=None):
    if an is None:an=analyze(src,d)
    else:save(d/'analysis.json',an)
    length=an['probe']['duration']
    start=min(start,max(0,length-.5))
    end=min(length,end)
    if end-start<.4:raise Problem('The selected video range was not available.')
    # The skill completes the first and last spoken sentence for every rough range.
    words=[w for w in an['words'] if start<=w['s']<end]
    ranges=[]
    a=start
    for before,after in zip(words,words[1:]):
        if after['s']-before['e']>1 and before['e']-a>1 and len(ranges)<10:
            ranges.append((a,before['e']+.14))
            a=after['s']-.08
    ranges.append((a,end))
    skill('draft_plan',d/'analysis.json','--ranges',','.join(f'{s:.3f}-{e:.3f}' for s,e in ranges),'--out',d/'plan.json')
    plan=common.load_json(d/'plan.json')
    for s in plan['segments']:
        s.setdefault('transition','cut')
        if s['layout']=='full':
            fc=render.face_center(str(src),s['src_start'],s['src_end'],an['probe']) or (.5,.45)
            s['cx_auto'],s['cy_auto']=[round(float(v),3) for v in fc]
    info=post(an,plan,name,creator)
    plan['title']=info['title']
    save(d/'plan.json',plan)
    thumb=min(max(.0,length-.15),max(start+.1,m.get('peak',m['start']+.8)-m['start']+start))
    ff('-ss',thumb,'-i',src,'-frames:v','1','-vf','scale=480:270:force_original_aspect_ratio=increase,crop=480:270','-q:v',3,d/'poster.jpg')
    ff('-i',src,'-an','-vf',f'fps=16/{length},scale=112:64:force_original_aspect_ratio=increase,crop=112:64,tile=16x1','-frames:v','1','-q:v',4,d/'strip.jpg')
    sheet(src,d,length)
    codec=run('ffprobe','-v','error','-show_entries','stream=codec_name','-of','csv=p=0',src).splitlines()
    if src.suffix.lower()!='.mp4' or 'h264' not in codec or (an['probe']['has_audio'] and 'aac' not in codec):
        ff('-i',src,'-vf','scale=trunc(iw/2)*2:trunc(ih/2)*2','-c:v','libx264','-crf','17','-pix_fmt','yuv420p','-preset','veryfast','-c:a','aac',d/'preview.mp4')
    return dict(id=d.name,start=m['start'],length=length,offset=round(m['start']-start,3),state='draft',
        labels=m.get('tags') or (['Dialogue'] if words else ['Review']),info=info,revision=0,
        **{k:plan[k] for k in ('segments','grade','captions','caption_style','flashes')})

def ingest(folder,options,notify):
    cache=folder/'incoming'
    link=options.get('url','').strip()
    creator=options.get('creator','').strip()[:55]
    name=options.get('name','').strip()[:130]
    try:
        if link:
            checked_link(link)
            notify('Reading video details',4)
            try:
                meta=json.loads(skill('fetch','meta',link))
            except (RuntimeError,ValueError) as e:raise Problem('Could not read the video link.') from e
            if meta.get('meta_error') or not meta.get('duration'):
                raise Problem('Use a public, finished video. If this site blocks downloads, upload the file directly.')
            duration=float(meta['duration'])
            name=name or meta.get('title','')
            creator=creator or meta.get('channel') or meta.get('uploader') or ''
            src=None
            if duration<1200:
                notify('Downloading the video',8)
                src=fetch(link,cache)
        else:
            src=next(cache.glob('upload.*'))
            duration=common.probe(str(src))['duration']
        name=(name or 'Untitled video')[:130]
        long=duration>=1200
        notify('Transcribing speech and finding moments',15)
        if long:
            try:skill('find_moments',link or src,'--out',cache,'--top',15)
            except RuntimeError as e:
                if link:raise Problem('Audio scan failed. Try the original recording.') from e
                raise
            items=common.load_json(cache/'moments.json')['moments']
            if not items:items=[dict(start=0,end=25,score=0,tags=['Review'])]
        else:
            an=analyze(src,cache)
            duration=an['probe']['duration']
            items=candidates(an)
        picked,skipped=rank(items)
        project=dict(id=folder.name,name=name,creator=creator,duration=duration,created=time.time(),clips=[],skipped=skipped)
        for i,m in enumerate(picked):
            notify(f'Preparing short {i+1} of {len(picked)}',40+int(56*i/len(picked)))
            d=folder/uid()
            d.mkdir()
            a,b=max(0,m['start']-5),min(duration,m['end']+5)
            section=f'{a:.3f}-{b:.3f}'
            analysis=None
            if long and link:
                path=fetch(link,d,section)
            elif a==0 and b==duration and len(picked)==1 and not long:
                path=d/('src'+src.suffix.lower())
                src.replace(path)
                an['video']=str(path)
                analysis=an
            else:
                skill('fetch','cut',src,'--section',section,'--out',d)
                path=d/'src.mp4'
            clip=prepare(d,path,m['start']-a,m['end']-a,m,name,creator,analysis)
            project['clips'].append(clip)
        shutil.rmtree(cache)
        save(folder/'project.json',project)
        return folder.name
    finally:
        if not (folder/'project.json').exists():shutil.rmtree(folder,ignore_errors=True)

def number(v,lo,hi):
    x=float(v)
    if not lo<=x<=hi:raise Problem(f'Enter a value between {lo:g} and {hi:g}.')
    return x

def choice(v,options):
    if v not in options:raise Problem('Invalid edit option.')
    return v

def clip_by_id(project,key):
    for clip in project['clips']:
        if clip['id']==key:return clip
    raise Problem('Short unavailable.')

def edit(folder,obj):
    project=get(folder)
    clip=clip_by_id(project,obj['id'])
    if clip['state']!='draft' or obj.get('revision')!=clip['revision']:
        raise Problem('This draft changed in another tab. Reopen it before editing.')
    clip['grade']=choice(obj['grade'],render.GRADES)
    clip['caption_style']['size']=int(number(obj['caption_style']['size'],50,160))
    if not 1<=len(obj['segments'])<=50:raise Problem('Keep between 1 and 50 shots.')
    shots=[]
    duration=0
    for item in obj['segments']:
        s=number(item['src_start'],0,clip['length'])
        e=number(item['src_end'],s+.039,clip['length']+.004)
        shot=dict(src_start=s,src_end=e,layout=choice(item['layout'],['fit_blur','full','split']),
                  transition=choice(item.get('transition','cut'),['cut','whip','zoom','flash']),
                  speed=1,zoom=number(item['zoom'],1,5),shake=bool(item['shake']))
        for k in ('cx','cy','cx_auto','cy_auto'):
            if item.get(k)!=None:shot[k]=number(item[k],0,1)
        if shot['layout']=='split':
            shot['top_h']=960
            rect=item.get('cam',[0,0,.3,.3])
            x,y,w,h=[number(v,0,1) for v in rect]
            if w<.05 or h<.05 or x+w>1.0001 or y+h>1.0001:raise Problem('Keep the camera box inside the picture.')
            shot['cam']=[x,y,w,h]
        shots.append(shot)
        duration+=e-s
    if not .25<=duration<=180:raise Problem('Keep the short between 0.25 and 180 seconds.')
    clip['segments']=shots
    clip['captions']=[]
    for cap in sorted(obj['captions'][:1800],key=lambda c:c['t']):
        start=number(cap['t'],0,duration+.01)
        # draft_plan may hold the last word for 0.4s past the cut.
        end=number(cap['end'],start,duration+.42)
        text=re.sub(r'[\\{}\r\n]',' ',str(cap['text'])).strip()[:100]
        if end<=start or not text:continue
        clip['captions'].append(dict(t=start,end=end,text=text,color=choice(cap['color'],render.ASS_COLORS),
                                    box=choice(cap.get('box'),[None,'black','yellow','green','teal','pink'])))
    clip['flashes']=[dict(t=number(v['t'],0,duration+.01),color=choice(v['color'],render.CUE_MEANING),dur=.3)
                     for v in obj['flashes'][:100]]
    for k,n in [('title',200),('description',2500),('hashtags',450)]:
        clip['info'][k]=str(obj['info'][k])[:n].strip()
    clip['revision']+=1
    save(folder/'project.json',project)
    return dict(revision=clip['revision'])

def plan_for(d,clip):
    plan=common.load_json(d/'plan.json')
    for key in ('captions','segments','grade','caption_style','flashes'):
        plan[key]=clip[key]
    plan.update(title=clip['info']['title'],sfx=[],transition_sfx=None,music=None,
                duration_estimate=sum(s['src_end']-s['src_start'] for s in plan['segments']))
    return plan

def clean_media(d):
    if not ID.fullmatch(d.name) or d.resolve().parent.parent!=WORK.resolve() or d.is_symlink():
        raise Problem('Unexpected project location.')
    for _ in range(5):
        try:
            for path in d.iterdir():
                if path.is_file() and path.name not in ('poster.jpg','strip.jpg','frames.jpg','analysis.json','plan.json'):
                    path.unlink()
            return
        except PermissionError:time.sleep(.4)
    raise Problem('A working video is still open. Close its player and retry cleanup.')

def finish(folder,cid,state,stem=None,quality='original'):
    with LOCK:
        p=get(folder)
        clip=clip_by_id(p,cid)
        clip.update(state=state,stem=stem,quality=quality)
        save(folder/'project.json',p)
    clean_media(folder/cid)

def check_cancel(event):
    if event.is_set(): raise Cancelled()

def supervised(cmd,tmp,cancel,tick):
    """Keep only this export's subprocess tree under cancellation control."""
    check_cancel(cancel)
    log=tmp/'worker.log'
    flags=getattr(subprocess,'CREATE_NO_WINDOW',0)
    with log.open('wb') as out, subprocess.Popen(list(map(str,cmd)),stdin=subprocess.DEVNULL,
            stdout=out,stderr=subprocess.STDOUT,creationflags=flags,start_new_session=os.name!='nt') as proc:
        while proc.poll() is None:
            if cancel.wait(.25):
                if proc.poll() is None:
                    if os.name=='nt':
                        exe=Path(os.environ['SystemRoot'])/'System32'/'taskkill.exe'
                        subprocess.run([str(exe),'/PID',str(proc.pid),'/T','/F'],capture_output=True,creationflags=flags)
                    else:
                        import signal
                        try:os.killpg(proc.pid,signal.SIGKILL)
                        except ProcessLookupError:pass
                raise Cancelled()
            tick()
        check_cancel(cancel)
        if proc.returncode:
            out.flush()
            raise RuntimeError(log.read_text('utf8',errors='replace')[-1600:])

def verify_video(path,tmp,info,cancel):
    # Decode once for both error checking and the half-second frame sheet.
    import cv2
    supervised(['ffmpeg','-nostdin','-v','error','-xerror','-i',path,'-map','0:v:0',
        '-vf','fps=2,scale=168:300','-q:v','3',tmp/'frame_%04d.jpg',
        '-map','0:a:0','-f','null','-'],tmp,cancel,lambda:None)
    files=sorted(tmp.glob('frame_*.jpg'))
    if not files:raise Problem('No video frames found. Your draft was kept.')
    cols=min(len(files),10)
    grid=np.zeros((((len(files)+cols-1)//cols)*300,cols*168,3),np.uint8)
    for n,file in enumerate(files):
        check_cancel(cancel)
        frame=cv2.imread(str(file))
        if frame is None:raise Problem('Frame verification failed. Your draft was kept.')
        cv2.putText(frame,f'{n/2:.1f}',(6,24),cv2.FONT_HERSHEY_SIMPLEX,.65,(0,255,255),2)
        y,x=n//cols*300,n%cols*168
        grid[y:y+300,x:x+168]=frame
    if not cv2.imwrite(str(tmp/'frames.jpg'),grid,[cv2.IMWRITE_JPEG_QUALITY,75]):
        raise Problem('Could not write frame sheet. Check free disk space.')

def export(folder,ids,notify,quality='original',cancel=None):
    cancel=cancel or threading.Event()
    width,height,fps=PRESETS[choice(quality,PRESETS)]
    project=get(folder)
    clips=[c for c in project['clips'] if c['state']=='draft' and c['id'] in ids]
    if not clips:raise Problem('Select at least one draft.')
    OUTPUT.mkdir(parents=True,exist_ok=True)
    for i,c in enumerate(clips):
        check_cancel(cancel)
        d=folder/c['id']
        plan=plan_for(d,c)
        save(d/'plan.json',plan)
        stem=(re.sub(r'[^\w-]+','_',plan['title']).strip('_')[:54] or 'Short')+'_'+c['id'][:10]
        def progress(step,fraction):
            notify(f'{i+1}/{len(clips)} · {step}',int(100*(i+fraction)/len(clips)))
        progress(f'Preparing {width} × {height} · {fps} fps',.01)
        with tempfile.TemporaryDirectory(dir=WORK,prefix='render-',ignore_cleanup_errors=True) as temp:
            tmp=Path(temp)
            save(tmp/'plan.json',plan)
            result=tmp/(stem+'.mp4')
            def tick():
                work=tmp/'_render'
                try:
                    text=(work/'encode.txt').read_text(errors='ignore')
                except OSError:
                    count=len(list(work.glob('seg_*.mkv')))
                    n=len(plan['segments'])
                    progress(f'Preparing shot {min(count+1,n)} of {n}',.02+.31*count/n)
                    return
                times=re.findall(r'out_time_us=(\d+)',text)
                seconds=int(times[-1])/1e6 if times else 0
                frac=min(1,seconds/plan['duration_estimate'])
                progress(f'Encoding {width}p · {int(frac*100)}%',.34+.58*frac)
            supervised([PY,'-I','-B','-u',SCRIPTS/'render.py',tmp/'plan.json','--quality',quality,
                        '--out',result],tmp,cancel,tick)
            progress('Checking frames and audio',.94)
            info=common.probe(str(result))
            if ((info['width'],info['height'])!=(width,height) or abs(info['fps']-fps)>.2 or not info['has_audio']
                    or abs(info['duration']-plan['duration_estimate'])>max(.35,.055*len(plan['segments']))):
                raise Problem('Export did not pass verification. Your draft is still available.')
            verify_video(result,tmp,info,cancel)
            cues=tmp/(stem+'.cues.txt')
            if not cues.exists():cues.write_text('No effects were cued for this short.\n',encoding='utf8')
            meta=c['info']
            postfile=tmp/(stem+'.post.txt')
            postfile.write_text('\n\n'.join([meta['title'],meta['description'],meta['hashtags'],'Title options\n'+'\n'.join(meta['ideas'])]),encoding='utf8')
            with LOCK:
                check_cancel(cancel)
                progress('Saving verified short',.99)
                for f in (cues,postfile,result):f.replace(OUTPUT/f.name)
                (tmp/'frames.jpg').replace(d/'frames.jpg')
                finish(folder,c['id'],'exported',stem,quality)
    return folder.name
