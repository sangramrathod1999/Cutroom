'use strict';
const $=id=>document.getElementById(id), all=s=>[...document.querySelectorAll(s)];
const paths={
home:'M3 10 12 3l9 7v11h-6v-7H9v7H3Z',film:'M3 4h18v16H3zM3 10h18M7 4l3 6m3-6 3 6',
link:'M10 14a5 5 0 0 0 7 0l4-4a5 5 0 0 0-7-7l-2 2M14 10a5 5 0 0 0-7 0l-4 4a5 5 0 0 0 7 7l2-2',
arrow:'M4 12h16m-7-7 7 7-7 7',sliders:'M3 7h5m4 0h9M3 17h11m4 0h3M8 5h4v4H8zM14 15h4v4h-4z',
shield:'M12 2 3 6v5q1 8 9 11 8-3 9-11V6zM8 12l3 3 5-6',grid:'M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z',
download:'M12 3v12m-5-5 5 5 5-5M4 16v5h16v-5',expand:'M4 9V4h5m6 0h5v5M4 15v5h5m6 0h5v-5',
sound:'M3 9h4l5-5v16l-5-5H3zM16 8q4 4 0 8m3-11q7 7 0 14',silent:'M3 9h4l5-5v16l-5-5H3zM16 9l6 6m0-6-6 6',
back:'M6 4v16m13-15L8 12l11 7Z',forward:'M18 4v16M5 5l11 7-11 7Z',play:'M7 4v16l13-8z',pause:'M8 5v14m8-14v14',
cut:'M8 8l12 12M8 16 20 4M9 6a3 3 0 1 1-6 0 3 3 0 1 1 6 0m0 12a3 3 0 1 1-6 0 3 3 0 1 1 6 0',
trash:'M3 6h18M9 6V3h6v3M6 6l1 15h10l1-15m-7 5v6m4-6v6',undo:'M4 4v7h7M4 11a8 8 0 1 1 2 7',
open:'M7 17 18 6M8 6h10v10',close:'M6 6l12 12M18 6 6 18',folder:'M3 5h7l3 3h8v12H3z'};
const icon=k=>`<svg aria-hidden="true" viewBox="0 0 24 24" stroke="currentColor" fill="${k==='play'?'currentColor':'none'}" stroke-linejoin="round" stroke-linecap="round" stroke-width="${k==='pause'?3:1.8}"><path d="${paths[k]}"/></svg>`;
all('[data-i]').forEach(el=>el.outerHTML=icon(el.dataset.i));
const esc=x=>String(x??'').replace(/[&<>"']/g,k=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[k]));
const round=n=>+n.toFixed(3),fmt=n=>[Math.floor(n/60),Math.floor(n%60)].map(x=>(''+x).padStart(2,'0')).join(':'),clamp=(x,a,b)=>Math.min(Math.max(a,x),b);
const video=$('video'),canvas=$('preview'),ctx=canvas.getContext('2d'),dialog=$('dialog');
let project,clip,tab='shot',idx=0,historyStack=[],dirty=false,version=0,chain=Promise.resolve(),saving,timer,chosenFile,projects=[],busy=false,showAll=false;
const final=()=>clip?.state==='exported',media=(type,c=clip)=>'/media/'+project.id+'/'+c.id+'/'+type;
const formats={fast:'720 × 1280 · 30 fps',balanced:'1080 × 1920 · 30 fps',original:'1080 × 1920 · 60 fps'};
function toast(msg){$('toast').hidden=false;$('toast').textContent=msg;clearTimeout(timer);timer=setTimeout(()=>$('toast').hidden=true,3400)}
async function api(path,body){
 const res=await fetch('/'+path,body===undefined?{}:{method:'POST',headers:{'X-Cutroom':'1','Content-Type':'application/json'},body:JSON.stringify(body)});
 if(!res.headers.get('content-type')?.includes('application/json'))throw Error('Could not reach Cutroom. Reopen the local app.');
 const data=await res.json();if(!res.ok||data.error)throw Error(data.error||'Request failed.');return data
}
window.onunhandledrejection=e=>toast(e.reason?.message||'Something went wrong. Try again.');
function modal(title,inner,lock=false){
 video.pause();dialog.className='';dialog.innerHTML='<div class="row"><h2>'+esc(title)+'</h2>'+(lock?'':'<button id="close" aria-label="Close">'+icon('close')+'</button>')+'</div>'+inner;
 if(!lock)$('close').onclick=()=>dialog.close();
 dialog.oncancel=e=>{if(lock)e.preventDefault()};
 if(!dialog.open)dialog.showModal();dialog.scrollTop=0
}
function waiting(title){
 busy=true;modal(title,'<p id="step">Preparing…</p><progress id="progress" max="100"></progress><p id="workNote">Work continues on this PC if you close the tab.</p><button class="soft wide danger" id="cancelExport" hidden>Cancel export</button>',true)
}
async function track(request,focus){
 try{
  const initial=await request,started=Date.now();let status=initial;
  if(initial.kind==='export'){
   const cancel=$('cancelExport');cancel.hidden=false;
   $('workNote').textContent='Cancelling keeps unfinished drafts and any completed videos.';
   cancel.onclick=async()=>{
    cancel.disabled=true;cancel.textContent='Cancelling…';
    try{await api('cancel',{token:initial.token})}
    catch(e){cancel.disabled=false;cancel.textContent='Cancel export';$('workNote').textContent=e.message}
   }
  }
  while(status.busy){
   if(status.cancelling){$('cancelExport').disabled=true;$('cancelExport').textContent='Cancelling…'}
   $('step').textContent=status.step+' · '+fmt((Date.now()-started)/1000);$('progress').value=status.percent;
   await new Promise(r=>setTimeout(r,1000));status=await api('status');
   if(status.token!==initial.token)throw Error('Job changed. Check Recent projects.')
  }
  if(status.error)throw Error(status.error);
  await openProject(status.done,focus);dialog.close()
  if(status.cancelled)toast('Export cancelled. Unfinished drafts are saved.')
 }catch(e){
  if(project&&!$('editor').hidden)await openProject(project.id,focus).catch(()=>{});
  modal('Could not finish','<p>'+esc(e.message)+'</p><button id="ok" class="primary wide">Got it</button>');$('ok').onclick=()=>dialog.close()
 }finally{busy=false}
}
const defaultTitle=$('fileTitle').innerHTML,defaultHint=$('fileInfo').textContent;
function fileChoice(file){
 chosenFile=file;
 $('fileTitle').innerHTML=file?esc(file.name):defaultTitle;$('fileInfo').textContent=file?(file.size/1048576).toFixed(1)+' MB · Click to replace':defaultHint;
 $('link').value='';$('link').disabled=!!file;$('link').placeholder=file?'File selected':'YouTube, Twitch, Kick or Vimeo link';$('clear').hidden=!file;
 $('issue').hidden=true;$('file').value=''
}
$('file').onchange=e=>{if(e.target.files[0])fileChoice(e.target.files[0])};
$('drop').onkeydown=e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();$('file').click()}};
$('drop').ondragover=e=>{e.preventDefault();$('drop').classList.add('over')};
$('drop').ondragleave=()=>$('drop').classList.remove('over');
$('drop').ondrop=e=>{e.preventDefault();$('drop').classList.remove('over');if(e.dataTransfer.files[0])fileChoice(e.dataTransfer.files[0])};
$('clear').onclick=()=>fileChoice(null);
function upload(path,body){
 return new Promise((resolve,reject)=>{
  const x=new XMLHttpRequest();x.open('POST',path);x.setRequestHeader('X-Cutroom','1');x.responseType='json';
  x.upload.onprogress=e=>{if(e.total){$('step').textContent='Copying the video to local storage';$('progress').value=e.loaded/e.total*100}};
  x.onload=()=>x.status===200&&x.response?resolve(x.response):reject(Error(x.response?.error||'Import failed.'));
  x.onerror=()=>reject(Error('Upload interrupted. Reopen Cutroom and try again.'));x.send(body||null)
 })
}
$('importBox').onsubmit=async e=>{
 e.preventDefault();if(busy)return;
 const url=$('link').value.trim();
 if(!chosenFile&&!url){$('issue').hidden=false;$('issue').textContent='Choose a video or paste a public video link.';return}
 const params=new URLSearchParams({file:chosenFile?.name||'',name:$('name').value.trim()||chosenFile?.name.replace(/\.[^.]+$/,'')||'',url,creator:$('creator').value});
 waiting('Finding your shorts');await track(upload('/import?'+params,chosenFile));
 if(!$('editor').hidden){fileChoice(null);$('name').value='';$('creator').value=''}
};
function showHome(show){
 video.pause();$('local').hidden=!show;$('actions').hidden=show;$('home').hidden=!show;$('editor').hidden=show;document.body.classList.toggle('edit',!show);
 $('editorTab').classList.toggle('active',!show);$('homeTab').classList.toggle('active',show);window.scrollTo(0,0)
}
function cards(){
 $('showAll').hidden=projects.length<=3;$('showAll').textContent=showAll?'Show less':'Show all';
 $('projects').innerHTML=projects.slice(0,showAll?Infinity:3).map(p=>`<button class="card" data-project="${p.id}"><img src="/media/${p.id}/${p.poster}/poster" alt=""><strong>${esc(p.name)}</strong><small>${p.count} short${p.count===1?'':'s'} · ${p.drafts?p.drafts+' to edit':'Exported'} · ${new Date(p.created*1000).toLocaleDateString()}</small></button>`).join('')||'<div class="empty">'+icon('folder')+'Your drafts and finished shorts will appear here.</div>';
 all('[data-project]').forEach(b=>b.onclick=()=>openProject(b.dataset.project))
}
$('showAll').onclick=()=>{showAll=!showAll;cards()};
async function home(){await flush();showHome(true);projects=await api('projects');cards()}
$('brand').onclick=$('homeTab').onclick=home;
$('editorTab').onclick=()=>{const id=project?.id||projects[0]?.id;if(id)return openProject(id,clip?.id);toast('Add a video on Home to start editing.');$('drop').focus()};
async function openProject(id,key){
 await flush();project=await api('project/'+id);project.clips=project.clips.filter(c=>c.state!=='discarded');
 if(!project.clips.length){project=null;clip=null;return home()}
 showHome(false);$('projectName').textContent=project.name;$('count').textContent=project.clips.length;
 select(project.clips.find(c=>c.id===key)||project.clips.find(c=>c.state==='draft')||project.clips[0])
}
const length=s=>s.src_end-s.src_start,total=(c=clip)=>c.segments.reduce((n,s)=>n+length(s),0),before=i=>clip.segments.slice(0,i).reduce((n,s)=>n+length(s),0);
function list(){
 $('clips').innerHTML=project.clips.map((c,i)=>`<button class="${c===clip?'active':''}" data-clip="${i}"><img src="${media('poster',c)}" alt=""><span><strong>Short ${String(i+1).padStart(2,'0')}</strong><small>${total(c).toFixed(1)}s · ${c.state==='draft'?esc(c.labels[0]):'Exported'}</small></span></button>`).join('');
 all('[data-clip]').forEach(b=>b.onclick=async()=>{await flush();select(project.clips[+b.dataset.clip])})
}
function select(c){
 video.pause();clip=c;idx=0;historyStack=[];dirty=false;tab='shot';list();
 $('tools').hidden=$('timeline').hidden=$('save').hidden=final();$('stage').classList.toggle('final',final());
 $('saved').textContent=final()?'Exported':'Saved locally';$('export').innerHTML=icon('download')+(final()?'Download':'Export');
 $('format').textContent=final()?formats[c.quality||'original']:'9:16 · Preview';
 ctx.clearRect(0,0,540,960);video.onloadedmetadata=()=>seek(0);video.src=media('video');video.controls=false;video.load();panel();timeline();fit()
}
function remember(){historyStack.push(structuredClone(clip));if(historyStack.length>40)historyStack.shift();$('undo').disabled=false}
function change(){
 if(final())return;
 dirty=true;version++;$('saved').textContent='Saving…';clearTimeout(saving);saving=setTimeout(flush,650);draw()
}
function flush(){
 clearTimeout(saving);if(!dirty)return chain;
 const c=clip,id=project.id,rev=version,data=structuredClone(c);dirty=false;
 chain=chain.catch(()=>{}).then(()=>api('save/'+id,{...data,revision:c.revision})).then(r=>{
  c.revision=r.revision;if(rev===version)$('saved').textContent='Saved locally'
 }).catch(e=>{if(version===rev){dirty=true;$('saved').textContent='Save failed'}throw e});
 return chain
}
$('save').onclick=async()=>{await flush();toast('Draft saved on this PC.')};
window.onbeforeunload=e=>{if(dirty||$('saved').textContent==='Saving…'){e.preventDefault();e.returnValue=''}};
$('undo').onclick=()=>{if(!historyStack.length)return;video.pause();const rev=clip.revision;Object.assign(clip,historyStack.pop(),{revision:rev});refresh(Math.min(before(idx),total()-.01))};
$('review').onclick=()=>modal('Review moments','<p>Check the hook, visible proof and reaction before exporting. Colors, speaker changes and suggested titles are editable.</p>'+project.clips.map((c,i)=>`<div class="review"><strong>Short ${i+1} · ${fmt(c.start)} · ${esc(c.labels.join(', '))}</strong><p>${esc(c.info.description)}</p></div>`).join('')+project.skipped.map(s=>'<p>Skipped '+fmt(s.start)+' · '+esc(s.reason)+'</p>').join(''));

const colors={white:'#fff',yellow:'#ffe81f',green:'#39ff5a',teal:'#4df5c2',pink:'#f08cff',purple:'#c39bff',red:'#ff2b2b',orange:'#ff9a1f',blue:'#5ab8ff'};
function fit(){
 const s=$('stage'),ratio=Math.max(.01,Math.min((s.clientWidth-24)/540,(s.clientHeight-28)/960));
 for(const el of [video,canvas]){el.style.width=540*ratio+'px';el.style.height=960*ratio+'px'}
}
new ResizeObserver(fit).observe($('stage'));
const shot=()=>clip.segments[idx];
function clock(){
 if(final())return video.currentTime;
 if(!shot())return 0;
 return before(idx)+clamp(video.currentTime-shot().src_start,0,length(shot()))
}
function draw(){
 if(!clip)return;
 const t=clock();
 $('time').textContent=fmt(t)+' / '+fmt(Math.round(total()));
 if(final()||!shot())return;
 if($('needle'))$('needle').style.left=clamp(t/total()*100,0,100)+'%';
 const cap=clip.captions.find(c=>t>=c.t&&t<c.end);
 if(tab==='captions'){
  const old=document.querySelector('.caption.active'),cur=$('cap'+clip.captions.indexOf(cap));
  if(old!==cur){old?.classList.remove('active');cur?.classList.add('active')}
 }
 if(video.readyState<2)return;
 const s=shot(),w=video.videoWidth,h=video.videoHeight,W=540,H=960;
 ctx.save();ctx.fillStyle='#111';ctx.fillRect(0,0,W,H);
 const crop=(x,y,bw,bh,top,height,z=1)=>{
  const scale=Math.max(W/(bw*w),height/(bh*h))*z,sw=W/scale,sh=height/scale;
  ctx.drawImage(video,clamp(x*w-sw/2,0,w-sw),clamp(y*h-sh/2,0,h-sh),sw,sh,0,top,W,height)
 };
 const grade={pop:'contrast(107%) saturate(122%)',night:'brightness(108%) saturate(112%)',warm:'sepia(16%) saturate(120%)',cool:'hue-rotate(6deg)',desat:'saturate(55%)'};
 ctx.filter=grade[clip.grade]||'none';
 if(s.layout==='fit_blur'){
  ctx.save();ctx.filter='blur(14px) brightness(.82)';crop(.5,.5,1,1,-28,H+56);ctx.restore();
  const ow=W*s.zoom,oh=ow*h/w;ctx.drawImage(video,(W-ow)/2,(H-oh)/2,ow,oh)
 }else if(s.layout==='split'){
  const [x,y,bw,bh]=s.cam||[0,0,.3,.3];crop(x+bw/2,y+bh/2,bw,bh,0,H/2);crop(.5,.5,1,1,H/2,H/2)
 }else{
  const dt=t-before(idx),j=s.shake?7*Math.exp(-dt*2.2):0;
  ctx.translate(j*Math.sin(dt*53),j*Math.cos(dt*47));
  crop(s.cx??s.cx_auto??.5,s.cy??s.cy_auto??.45,1,1,-j,H+2*j,s.zoom)
 }
 ctx.restore();
 if(cap){
  ctx.save();ctx.translate(W/2,H/2);ctx.font=clip.caption_style.size/2+'px Anton, sans-serif';ctx.textAlign='center';ctx.textBaseline='middle';ctx.lineJoin='round';
  let z=Math.min(1,490/Math.max(1,ctx.measureText(cap.text).width)),dt=t-cap.t;
  z*=dt<.07?.72+dt*5.14:dt<.13?1.08-(dt-.07)*1.33:1;ctx.scale(z,z);
  if(cap.box){let bw=ctx.measureText(cap.text).width+24;ctx.fillStyle=colors[cap.box]||'#111';ctx.fillRect(-bw/2,-clip.caption_style.size*.32,bw,clip.caption_style.size*.64)}
  else{ctx.lineWidth=7;ctx.strokeStyle='black';ctx.strokeText(cap.text,0,0)}
  ctx.fillStyle=colors[cap.color]||'white';ctx.fillText(cap.text,0,0);ctx.restore()
 }
}
document.fonts.load('48px Anton').then(draw);
function seek(t){
 if(!clip||video.readyState<1)return;
 t=clamp(t,0,total()-.001);
 if(final()){video.currentTime=t;return}
 let i=0;
 while(i<clip.segments.length-1&&before(i+1)<=t+.00001)i++;
 const diff=i!==idx;idx=i;
 video.currentTime=shot().src_start+t-before(idx);
 if(diff){if(tab==='shot')panel();timeline()}draw()
}
function toggle(){
 if(!clip)return;
 if(!video.paused)return video.pause();
 if(video.ended||clock()>=total()-.04)seek(0);video.play().catch(()=>toast('The video could not play. Try reopening the project.'))
}
function loop(){
 if(video.paused)return;
 if(!final()&&!video.seeking&&shot()&&video.currentTime>=shot().src_end){
  if(idx+1===clip.segments.length){video.pause();draw();return}
  const prior=shot().src_end;idx++;
  if(Math.abs(shot().src_start-prior)>.01)video.currentTime=shot().src_start;
  if(tab==='shot')panel();timeline()
 }
 draw();requestAnimationFrame(loop)
}
video.onloadeddata=video.onseeked=video.ontimeupdate=draw;
video.onplay=()=>{$('play').innerHTML=icon('pause');requestAnimationFrame(loop)};
video.onpause=()=>{$('play').innerHTML=icon('play');draw()};
video.onerror=()=>{if(video.hasAttribute('src'))toast('Preview unavailable. Reopen this project.')};
$('play').innerHTML=icon('play');$('play').onclick=canvas.onclick=video.onclick=toggle;
$('back').onclick=()=>seek(clock()-1);$('forward').onclick=()=>seek(clock()+1);
$('sound').onclick=()=>{video.muted=!video.muted;$('sound').innerHTML=icon(video.muted?'silent':'sound')};
$('full').onclick=()=>document.fullscreenElement?document.exitFullscreen():$('stage').requestFullscreen();
function timeline(){
 if(final())return;
 $('ruler').innerHTML=Array.from({length:5},(_,i)=>'<span>'+fmt(Math.round(total()*i/4))+'</span>').join('');
 $('track').innerHTML=clip.segments.map((s,i)=>`<button aria-label="Select shot ${i+1}" class="${idx===i?'active':''}" style="width:${100*length(s)/total()}%;background-image:url('${media('strip')}');background-size:${100*clip.length/length(s)}% 100%;background-position:${100*s.src_start/Math.max(.001,clip.length-length(s))}% center"><b>${i+1}</b></button>`).join('')+'<div id="needle"></div>';
 $('delete').disabled=clip.segments.length===1;$('undo').disabled=!historyStack.length;
 $('shotLabel').textContent='Shot '+(idx+1)+' of '+clip.segments.length;draw()
}
function scrub(e){const r=$('track').getBoundingClientRect();seek((e.clientX-r.left)/r.width*total())}
$('track').onpointerdown=e=>{video.pause();$('track').setPointerCapture(e.pointerId);scrub(e)};
$('track').onpointermove=e=>{if($('track').hasPointerCapture(e.pointerId))scrub(e)};
$('track').onclick=e=>{if(!e.detail){const i=all('#track button').indexOf(e.target.closest('button'));if(i>=0)seek(before(i))}};
function refresh(t){
 idx=0;seek(t);list();timeline();panel();change()
}
$('split').onclick=()=>{
 video.pause();const t=clock(),s=shot(),at=round(video.currentTime);
 if(clip.segments.length>=50||at-s.src_start<.08||s.src_end-at<.08)return toast('Move inside a shot to cut. Up to 50 shots per short.');
 remember();clip.segments.splice(idx,1,{...s,src_end:at},{...structuredClone(s),src_start:at,transition:'cut',shake:false});refresh(round(t))
};
function removeTime(a,b){
 if(b-a<.04||total()-(b-a)<.25)return toast('Keep at least a quarter second.');
 remember();video.pause();
 const shift=t=>round(t<=a?t:t<b?a:t-(b-a));
 clip.segments=clip.segments.flatMap((s,i)=>{
  const t=before(i),end=before(i+1);
  if(t>=a-.0001&&end<=b+.0001)return [];
  if(t<a&&end>b)return [{...s,src_end:round(s.src_start+a-t)},{...s,src_start:round(s.src_start+b-t),transition:'cut'}];
  if(t<a&&end>a)return [{...s,src_end:round(s.src_start+a-t)}];
  if(t<b&&end>b)return [{...s,src_start:round(s.src_start+b-t)}];return [s]
 });
 clip.captions=clip.captions.map(c=>({...c,t:shift(c.t),end:shift(c.end)})).filter(c=>c.end>c.t);
 clip.flashes=clip.flashes.filter(c=>c.t<a||c.t>=b).map(c=>({...c,t:shift(c.t)}));
 refresh(Math.min(a,total()-.04))
}
$('delete').onclick=()=>removeTime(before(idx),before(idx+1));
$('sheet').onclick=()=>{modal('Frame sheet','<p>Frames every half second. Times are relative to the source excerpt.</p><img alt="Frames from this short" src="'+media('frames')+'">');dialog.className='big'};
document.onkeydown=e=>{
 if($('editor').hidden||dialog.open||['INPUT','TEXTAREA','SELECT'].includes(e.target.tagName))return;
 if(e.code==='Space'){e.preventDefault();toggle()}
 if(e.key==='ArrowLeft'||e.key==='ArrowRight'){e.preventDefault();video.pause();seek(clock()+(e.key==='ArrowLeft'?-.1:.1))}
 if(!final()&&e.key.toLowerCase()==='s'&&!e.ctrlKey&&!e.metaKey)$('split').click();
 if(!final()&&e.ctrlKey&&e.key==='z')$('undo').click()
};

const opts=(values,v)=>values.map(k=>'<option '+(k===v?'selected':'')+'>'+k+'</option>').join('');
const field=(id,label,v,min,max,step=.01)=>`<label>${label}<input type="number" id="${id}" min="${min}" max="${max}" step="${step}" value="${round(v)}"></label>`;
function range(k,label,v,min,max,unit='%'){
 return `<div class="field"><div class="row"><label for="${k}">${label}</label><span id="${k}Value">${v}${unit}</span></div><input type="range" id="${k}" min="${min}" max="${max}" value="${v}" data-unit="${unit}"></div>`
}
function bindRange(k,fn){
 const el=$(k);if(!el)return;
 el.onpointerdown=()=>{video.pause();remember()};el.onkeydown=()=>{video.pause();remember()};
 el.oninput=()=>{fn(+el.value);$(k+'Value').textContent=el.value+el.dataset.unit;change()}
}
function panel(){
 const box=$('panel');
 if(final()){
  box.innerHTML='<h2>Finished short</h2><p>'+formats[clip.quality||'original']+' · MP4</p><h3>'+esc(clip.info.title)+'</h3><p>'+esc(clip.info.description)+'</p><p>'+esc(clip.info.hashtags)+'</p>'+
   [['mp4','Download MP4'],['cues.txt','Download cue sheet'],['post.txt','Download post text']].map(([key,label])=>`<a class="${key==='mp4'?'primary':'soft'} wide" href="${media(key)}" download>${icon('download')}${label}</a>`).join('')+
   '<button id="qa" class="plain wide">View rendered frames</button><p>The working video has been removed. Import the original again to start a new edit.</p>';
  $('qa').onclick=()=>{modal('Rendered frames','<img alt="Rendered frame sheet" src="'+media('frames')+'">');dialog.className='big'};return
 }
 all('[data-tab]').forEach(b=>b.classList.toggle('active',b.dataset.tab===tab));
 if(tab==='captions')return captions(box);
 if(tab==='post')return postPanel(box);
 if(tab==='cues')return cues(box);
 const s=shot(),full=s.layout==='full',split=s.layout==='split',cam=s.cam||[0,0,.3,.3];
 box.innerHTML=`<div class="row"><h2>Shot ${idx+1}</h2><select aria-label="Select shot" id="pick" style="width:auto;margin:0">${clip.segments.map((x,i)=>`<option value="${i}" ${idx===i?'selected':''}>Shot ${i+1} · ${length(x).toFixed(2)}s</option>`).join('')}</select></div>
 <div class="field"><span class="label">Framing</span><div class="pills">${[['full','Full'],['fit_blur','Wide'],['split','Split']].map(([k,v])=>`<button data-layout="${k}" class="${s.layout===k?'active':''}">${v}</button>`).join('')}</div></div>
 ${split?'<p>Facecam on top, gameplay below. Set the camera box as a percentage of the source.</p><div class="duo">'+cam.map((v,i)=>field('cam'+i,['Left','Top','Width','Height'][i]+' (%)',v*100,0,100,1)).join('')+'</div><button id="camApply" class="soft wide">Update camera</button>':range('zoom','Zoom',Math.round(s.zoom*100),100,500)}
 ${full?range('cx','Horizontal focus',Math.round((s.cx??s.cx_auto??.5)*100),0,100)+range('cy','Vertical focus',Math.round((s.cy??s.cy_auto??.45)*100),0,100)+'<label class="row">Reaction shake<input type="checkbox" id="shake" '+(s.shake?'checked':'')+'></label>':''}
 ${idx?'<label>Transition into shot<select id="transition">'+opts(['cut','whip','zoom'],s.transition)+'</select></label>':''}
 <div class="duo"><button class="soft" id="trimIn">Trim start</button><button class="soft" id="trimOut">Trim end</button></div>
 <p>Trim to the playhead within this shot. Use Cut to keep both sides.</p>
 <div class="rule"></div><label>Color grade · whole short<select id="grade">${opts(['pop','none','night','warm','cool','desat'],clip.grade)}</select></label>
 <p>Fast preview. The final render applies the skill’s denoising, transitions and audio mastering.</p><button id="discard" class="plain danger wide">Discard this draft</button>`;
 all('[data-layout]').forEach(b=>b.onclick=()=>{video.pause();remember();s.layout=b.dataset.layout;panel();change()});
 for(const key of ['cx','cy','zoom'])bindRange(key,v=>s[key]=v/100);
 if($('shake'))$('shake').onchange=e=>{remember();s.shake=e.target.checked;change()};
 if($('camApply'))$('camApply').onclick=()=>{
  const rect=cam.map((_,i)=>$('cam'+i).valueAsNumber/100);
  if(rect.some(v=>!Number.isFinite(v)||v<0)||rect[2]<.05||rect[3]<.05||rect[0]+rect[2]>1||rect[1]+rect[3]>1)return toast('Keep the camera box inside the picture.');
  remember();s.cam=rect;change()
 };
 if($('transition'))$('transition').onchange=e=>{remember();s.transition=e.target.value;change()};
 $('grade').onchange=e=>{remember();clip.grade=e.target.value;change()};
 $('trimIn').onclick=()=>clock()>before(idx+1)-.08?toast('Move the playhead earlier.'):removeTime(before(idx),clock());
 $('trimOut').onclick=()=>clock()<before(idx)+.08?toast('Move the playhead later.'):removeTime(clock(),before(idx+1));
 $('discard').onclick=()=>{modal('Discard draft?','<p>This removes the working excerpt and draft from your library. Your original file and other shorts stay untouched.</p><button class="primary wide" id="yes">Discard this draft</button>');
  $('yes').onclick=async()=>{await flush();video.removeAttribute('src');video.load();await api('discard/'+project.id,{id:clip.id});dialog.close();await openProject(project.id)}
 }
}
function captions(box){
 box.innerHTML='<div class="row"><h2>Captions</h2><button class="soft" id="add">+ Add text</button></div>'+range('fontSize','Anton · centered',clip.caption_style.size,50,160,' px')+
 '<p>Click a time to adjust the word, its box or its timing.</p>'+clip.captions.map((c,i)=>`<div class="caption" id="cap${i}"><button data-edit="${i}" title="Edit timing">${c.t.toFixed(2)}</button><input aria-label="Caption ${i+1}" data-caption="${i}" value="${esc(c.text)}" maxlength="100"><select data-color="${i}" aria-label="Color ${i+1}" style="color:${colors[c.color]}">${Object.entries(colors).map(([k,v])=>`<option value="${k}" title="${k}" style="color:${v}" ${k===c.color?'selected':''}>● ${k}</option>`).join('')}</select><button aria-label="Remove caption ${i+1}" data-delete="${i}">×</button></div>`).join('');
 bindRange('fontSize',v=>clip.caption_style.size=v);
 $('add').onclick=()=>editCaption(-1);
 all('[data-caption]').forEach(el=>{
  const c=clip.captions[+el.dataset.caption];el.onfocus=()=>{video.pause();remember();seek((c.t+c.end)/2)};
  el.oninput=()=>{c.text=el.value;change()}
 });
 all('[data-edit]').forEach(el=>el.onclick=()=>editCaption(+el.dataset.edit));
 all('[data-delete]').forEach(el=>el.onclick=()=>{remember();clip.captions.splice(+el.dataset.delete,1);panel();change()});
 all('[data-color]').forEach(el=>el.onchange=()=>{remember();const c=clip.captions[+el.dataset.color];c.color=el.value;el.style.color=colors[c.color];video.pause();seek((c.t+c.end)/2);change()});draw()
}
function editCaption(i){
 const c=clip.captions[i]||{text:'',t:Math.min(clock(),total()-.2),end:Math.min(total(),clock()+1),color:'white'};
 seek(c.t);
 modal(i<0?'Add text or action tag':'Edit caption',`<label>Text<input id="word" value="${esc(c.text)}" placeholder="*SHOCKED*" maxlength="100"></label><div class="duo">${field('from','Start (s)',c.t,0,total())+field('until','End (s)',c.end,0,total())}</div><div class="duo"><label>Color<select id="tint">${opts(Object.keys(colors),c.color)}</select></label><label>Box<select id="box">${opts(['none','black','yellow','pink','green','teal'],c.box||'none')}</select></label></div><p>Text replaces overlapping words during this interval.</p><div class="error" id="error" hidden></div><button id="apply" class="primary wide">Apply caption</button>`);
 $('apply').onclick=()=>{
  const t=$('from').valueAsNumber,end=$('until').valueAsNumber,text=$('word').value.trim();
  if(!text||!(t>=0&&end>t&&end<=Math.max(total()+.002,c.end))){ $('error').hidden=false;$('error').textContent='Add text and enter a valid time range.';return }
  remember();clip.captions=clip.captions.flatMap((x,n)=>n===i?[]:x.end<=t||x.t>=end?[x]:[...(x.t<t?[{...x,end:t}]:[]),...(x.end>end?[{...x,t:end}]:[])]);
  clip.captions.push({text,t,end,color:$('tint').value,box:$('box').value==='none'?null:$('box').value});
  clip.captions.sort((a,b)=>a.t-b.t);dialog.close();panel();seek((t+end)/2);change()
 }
}
function postPanel(box){
 const meta=clip.info;
 box.innerHTML='<div class="row"><h2>Post details</h2><button class="soft" id="copy">Copy all</button></div>'+
 [['title',2,200],['description',5,2500],['hashtags',3,450]].map(([k,n,m])=>`<label>${k[0].toUpperCase()+k.slice(1)}<textarea id="${k}" rows="${n}" maxlength="${m}">${esc(meta[k])}</textarea></label>`).join('')+
 '<div class="rule"></div><h3>Title suggestions</h3><p>Based on the transcript. Check the names and wording before posting.</p>'+meta.ideas.map((t,i)=>`<button class="idea" data-idea="${i}">${esc(t)}</button>`).join('');
 for(const k of ['title','description','hashtags']){$(k).onfocus=remember;$(k).oninput=e=>{meta[k]=e.target.value;change()}}
 all('[data-idea]').forEach(b=>b.onclick=()=>{remember();meta.title=$('title').value=meta.ideas[+b.dataset.idea];change()});
 $('copy').onclick=async()=>{await navigator.clipboard.writeText([meta.title,meta.description,meta.hashtags].join('\n\n'));toast('Post copied.')}
}
function cues(box){
 const labels={red:'Shock / payoff',green:'Money / win',white:'Scene jump',black:'Blink',purple:'Awkward',yellow:'Highlight'};
 box.innerHTML='<h2>Editor cues</h2><p>Timing notes only. The short uses original audio, with no added flashes, sounds or music.</p>'+clip.flashes.map((f,i)=>`<div class="row"><button data-go="${i}" class="plain">${f.t.toFixed(2)}s</button><select aria-label="Cue ${i+1}" data-cue="${i}">${Object.entries(labels).map(([k,v])=>`<option value="${k}" ${k===f.color?'selected':''}>${v}</option>`).join('')}</select><button data-drop="${i}" aria-label="Delete cue">×</button></div>`).join('')+'<button class="wide soft" id="newCue">+ Cue at playhead</button>';
 $('newCue').onclick=()=>{remember();clip.flashes.push({t:round(clock()),color:'red',dur:.3});panel();change()};
 all('[data-go]').forEach(b=>b.onclick=()=>{video.pause();seek(clip.flashes[+b.dataset.go].t)});
 all('[data-cue]').forEach(b=>b.onchange=()=>{remember();clip.flashes[+b.dataset.cue].color=b.value;change()});
 all('[data-drop]').forEach(b=>b.onclick=()=>{remember();clip.flashes.splice(+b.dataset.drop,1);panel();change()})
}
all('[data-tab]').forEach(b=>b.onclick=()=>{tab=b.dataset.tab;panel();$('panel').scrollTop=0});
$('export').onclick=async()=>{
 if(final())return document.querySelector('#panel a').click();
 video.pause();await flush();
 const drafts=project.clips.filter(c=>c.state==='draft');
 modal('Export video','<label>Export quality<select id="quality"><option value="fast">Fast · 720p · 30 fps</option><option value="balanced" selected>Balanced · 1080p · 30 fps</option><option value="original">Original · 1080p · 60 fps</option></select></label><p id="qualityHint"></p>'+
 (drafts.length>1?'<label>Export<select id="scope"><option value="one">Current short</option><option value="all">All '+drafts.length+' drafts</option></select></label>':'')+
 '<p>After each verified export, Cutroom deletes its working video. This ends editing for that short. Your original file stays on your computer.</p><button class="primary wide" id="render">'+icon('download')+'Export and finish</button>');
 const quality=$('quality');
 quality.value=Object.hasOwn(formats,localStorage.cutroomQuality)?localStorage.cutroomQuality:'balanced';
 quality.onchange=()=>{$('qualityHint').textContent=formats[quality.value]+' · '+({fast:'Quick review with denoising off.',balanced:'Full HD with light denoising.',original:'Highest quality with the original denoising. Takes longer.'})[quality.value]};
 quality.onchange();
 $('render').onclick=async()=>{
  const ids=$('scope')?.value==='all'?drafts.map(c=>c.id):[clip.id];
  localStorage.cutroomQuality=quality.value;
  video.removeAttribute('src');video.load();waiting('Exporting shorts');await track(api('export/'+project.id,{ids,quality:quality.value}),clip.id)
 }
};
(async()=>{await home();const job=await api('status');if(job.busy){waiting('Processing video');await track(job)}})();
