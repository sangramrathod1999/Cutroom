"""Non-destructive render checks. Run with the application's Python."""
import sys, tempfile, threading, time
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
import pipeline as p
import server

def sample(d):
    d.mkdir(parents=True, exist_ok=True)
    folder=d/p.uid()
    folder.mkdir()
    src=folder/'src.mp4'
    p.ff('-f','lavfi','-i','testsrc2=size=640x360:rate=30:duration=3','-c:v','libx264',src)
    info=p.common.probe(str(src))
    an=dict(video=str(src),probe=info,words=[],segments=[],candidates=[])
    c=p.prepare(folder,src,0,3,dict(start=0),'Test','',an)
    c['captions']=[dict(t=0,end=2.4,text='CUTROOM',color='yellow')]
    c['flashes']=[dict(t=.5,color='red',dur=.3)]
    p.save(d/'project.json',dict(id=d.name,clips=[c],name='Export QA',created=time.time(),skipped=[]))
    return c

def check():
    with tempfile.TemporaryDirectory() as tmp:
        p.WORK=Path(tmp)
        p.OUTPUT=p.WORK/'results'
        d=p.WORK/p.uid()
        c=sample(d)
        for quality,expected in p.PRESETS.items():
            if quality!='fast':
                d=p.WORK/p.uid()
                c=sample(d)
            started=time.monotonic()
            if quality=='fast':
                stop=threading.Event()
                try:
                    p.export(d,[c['id']],lambda msg,n: stop.set() if 'shot' in msg else None,quality,stop)
                    raise AssertionError('cancellation failed')
                except p.Cancelled:
                    assert (d/c['id']/'src.mp4').exists() and p.get(d)['clips'][0]['state']=='draft'
                    assert not list(p.OUTPUT.glob('*')) and not list(p.WORK.glob('render-*'))
                    print('Cancelled. Draft kept and no partial files.',flush=True)
            p.export(d,[c['id']],lambda msg,n: None,quality)
            result=p.get(d)['clips'][0]
            f=p.OUTPUT/(result['stem']+'.mp4')
            probe=p.common.probe(str(f))
            assert (probe['width'],probe['height'],round(probe['fps']))==expected
            assert result['state']=='exported' and result['quality']==quality and f.with_suffix('.cues.txt').exists()
            assert not (d/c['id']/'src.mp4').exists()
            print(quality,probe,'elapsed',round(time.monotonic()-started,1),flush=True)

if __name__=='__main__':check()
