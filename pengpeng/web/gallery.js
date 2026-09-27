/* 高清画廊。列表只解码邻近视口的缩略图；查看器持有一张原图，关闭即释放。
 * 所有来源文字经过 HTML 转义。请求代次同时检查页面与弹窗，避免切页后回填旧图。
 */
const Gallery = (() => {
  let observer = null, queue = [], busy = false, ticket = 0, viewerTicket = 0, dialog = null;
  function leave() {
    ticket++; queue = []; observer?.disconnect(); observer = null;
    if (dialog?.open) dialog.close();
  }
  function filters() {
    const node = $('#gallery-filters');
    node.hidden = state.view !== 'gallery';
    if (node.hidden) return;
    node.innerHTML = `<div class="gallery-filter-row">
      <label>图片方向<select data-gallery-filter="orientation"><option value="">全部方向</option>${['横向','纵向','近方形'].map(v=>`<option>${v}</option>`).join('')}</select></label>
      <label>原始长边<select data-gallery-filter="resolution"><option value="1024">1024 px 及以上</option><option value="2048">2048 px 及以上</option><option value="3840">3840 px 及以上</option></select></label>
      <label>排序<select data-gallery-filter="gallery_sort"><option value="art">绘画优先</option><option value="pixels">像素数量 · 从高到低</option><option value="name">资源名称</option></select></label>
    </div><div id="gallery-groups" class="gallery-groups" role="group" aria-label="图片智能分组"></div><p id="gallery-note" class="note" role="status"></p><details id="gallery-errors" hidden><summary>索引读取错误</summary><pre></pre></details>`;
    node.querySelectorAll('[data-gallery-filter]').forEach(input => {
      input.value = state.filters[input.dataset.galleryFilter] || ({resolution:'1024',gallery_sort:'art'}[input.dataset.galleryFilter] || '');
      input.onchange = guarded(() => { state.filters[input.dataset.galleryFilter] = input.value; state.offset = 0; return refresh(); });
    });
  }
  async function drain() {
    if (busy) return;
    busy = true;
    try {
      while (queue.length) {
        const job = queue.shift();
        if (job.ticket !== ticket || state.view !== 'gallery' || !job.node.isConnected) continue;
        try {
          const image = await api('gallery_image', {identity:job.id, thumbnail:true, rgb:job.rgb});
          if (job.ticket === ticket && job.node.isConnected && state.view === 'gallery') {
            job.node.innerHTML = `<img src="${esc(image.url)}" alt="${esc(image.name)}" loading="lazy" decoding="async">`;
          }
        } catch (error) {
          if (job.ticket === ticket && job.node.isConnected) { job.node.textContent = '预览失败 · 点击查看详情'; job.node.title = error.message; }
        }
      }
    } finally { busy = false; }
  }
  function render(data, append, generation) {
    const results = $('#results'); results.className = 'gallery-grid';
    if (!append) { ticket++; observer?.disconnect(); queue = []; }
    const groups = data.groups.slice();
    if (state.category && state.category !== '绘画精选' && !groups.some(g=>g.category === state.category)) groups.push({category:state.category,count:0});
    const artCount = groups.filter(g=>['宣传 / 加载画面','角色 / 完整绘画','场景 / 背景','商店 / 活动插画'].includes(g.category)).reduce((sum,g)=>sum+g.count,0);
    $('#gallery-groups').innerHTML = [{category:'绘画精选',count:artCount},{category:'',count:data.groups.reduce((sum,g)=>sum+g.count,0)}, ...groups]
      .map(g=>`<button class="subtle" data-gallery-group="${esc(g.category)}" aria-pressed="${state.category === g.category}">${esc(g.category || '全部图片')} <small>${fmt(g.count)}</small></button>`).join('');
    $('#gallery-groups').querySelectorAll('button').forEach(b=>b.onclick=guarded(()=>{state.category=b.dataset.galleryGroup;state.offset=0;return refresh();}));
    $('#gallery-note').textContent = `${data.indexed ? '画廊索引已完成' : `已扫描 ${fmt(data.bundles)} 个资源包 · 点击右上角建立 / 继续索引` }。收录长边 ≥1024、短边 ≥512 的原始纹理，不放大低清图。分组依据资源命名推断；图集与蒙版单独标记。`;
    $('#gallery-errors').hidden = !data.errors.length;
    $('#gallery-errors pre').textContent = data.errors.map(e=>e.name+'\n'+e.error).join('\n\n');
    if (!data.items.length) { results.innerHTML = '<div class="empty"><strong>尚无匹配的高清图片</strong>首次进入请点击右上角建立画廊索引。已扫描内容可随时检索；也可调整语言、分类和尺寸条件。</div>'; return; }
    results.insertAdjacentHTML('beforeend', data.items.map(a=>`<article class="gallery-tile">
      <button class="gallery-open" data-gallery-open="${esc(a.id)}" aria-label="打开 ${esc(a.name)}"><div class="gallery-thumb" data-gallery-thumb="${esc(a.id)}"><span class="placeholder">▧</span></div><div class="gallery-tile-copy"><b>${esc(a.name)}</b><span>${a.width} × ${a.height} · ${esc(a.orientation)}</span><small>${esc(a.category)}</small><p title="${esc(a.annotation)}">${esc(a.annotation)}</p></div></button>
      <div class="gallery-tile-bottom"><small title="${esc(a.source || a.bundle)}">${esc(a.bundle)}</small><button class="icon-button" data-gallery-fav="${esc(a.id)}" aria-label="收藏 ${esc(a.name)}" aria-pressed="${!!a.favorite}">${a.favorite?'★':'☆'}</button></div></article>`).join(''));
    const byId = new Map(data.items.map(a=>[a.id,a]));
    results.querySelectorAll('[data-gallery-open]').forEach(b=> {if(byId.has(b.dataset.galleryOpen)) b.onclick=guarded(()=>open(byId.get(b.dataset.galleryOpen)));});
    results.querySelectorAll('[data-gallery-fav]').forEach(b=>b.onclick=guarded(async()=>{
      const enabled = b.getAttribute('aria-pressed') !== 'true';
      await api('favorite',{kind:'gallery',identity:b.dataset.galleryFav,enabled});
      b.setAttribute('aria-pressed',String(enabled));b.textContent=enabled?'★':'☆';
      if(state.favorites) await refresh(false,true);
    }));
    if (!append || !observer) observer = new IntersectionObserver(entries=>{
      for (const entry of entries) if(entry.isIntersecting) {
        observer.unobserve(entry.target);
        queue.push({id:entry.target.dataset.galleryThumb,node:entry.target,ticket,rgb:entry.target.dataset.rgb==='true'});
      }
      drain();
    },{rootMargin:'250px'});
    results.querySelectorAll('[data-gallery-thumb]').forEach(node=>{
      const item=byId.get(node.dataset.galleryThumb);
      if(item) { node.dataset.rgb=String(item.category==='角色 / 完整绘画');observer.observe(node); }
    });
  }
  async function open(item) {
    if (state.view !== 'gallery') return;
    if(dialog?.open) dialog.close();
    const opener=document.activeElement;
    const token=++viewerTicket;
    dialog=document.createElement('dialog'); dialog.className='gallery-viewer';
    dialog.setAttribute('aria-label','高清图片查看器');
    dialog.innerHTML=`<header><div><b>${esc(item.name)}</b><small>${item.width} × ${item.height} · ${esc(item.category)}</small></div><button class="subtle" data-close aria-label="关闭大图">✕</button></header>
      <div class="gallery-tools"><button class="subtle" data-fit>适应屏幕</button><button class="subtle" data-actual>100%</button><button class="subtle" data-minus aria-label="缩小">−</button><output data-zoom>—</output><button class="subtle" data-plus aria-label="放大">＋</button><button class="subtle" data-left aria-label="向左旋转90度">↶</button><label>旋转 <input data-angle type="number" min="-360" max="360" step="1" value="0" aria-label="旋转角度">°</label><button class="subtle" data-right aria-label="向右旋转90度">↷</button><label><input data-rgb type="checkbox" ${item.category==='角色 / 完整绘画'?'checked':''}>完整 RGB</label><button class="subtle" data-export-image disabled>↓ 导出原尺寸 PNG</button><button class="subtle" data-export-folder hidden>打开导出目录 ↗</button></div>
      <div class="gallery-stage" data-wheel-canvas tabindex="0" aria-label="图片画布：滚轮缩放，拖动平移，方向键平移，F适应屏幕，1原始尺寸"><img draggable="false" alt="${esc(item.name)}" hidden><p class="gallery-loading" role="status">正在读取原始高清纹理…</p></div>
      <footer><span>${esc(item.annotation)}</span><details><summary>来源与操作说明</summary><p>资源包：${esc(item.bundle)}<br>容器路径：${esc(item.source || '未提供')}<br>CAB：${esc(item.cab)} · PathID：${esc(item.pathid)}</p><p>滚轮缩放、拖动平移；方向键移动，F 适应屏幕、1 原始尺寸、Esc 关闭。完整 RGB 忽略材质透明蒙版；取消勾选可检查原始 Alpha。旋转和平移仅用于查看，导出保留原像素与所选颜色模式。</p></details></footer>`;
    document.body.append(dialog); const current=dialog;
    const q=s=>current.querySelector(s), stage=q('.gallery-stage'), img=q('img');
    let scale=1,x=0,y=0,angle=0,fitting=true,media=null,loadTicket=0,drag=null;
    const paint=()=>{img.style.transform=`translate(calc(-50% + ${x}px), calc(-50% + ${y}px)) rotate(${angle}deg) scale(${scale})`;q('[data-zoom]').textContent=`${(scale*100).toFixed(scale<.1?1:0)}%`;q('[data-angle]').value=angle;};
    const fit=()=>{
      fitting=true;x=y=0;
      const rad=angle*Math.PI/180;
      const w=Math.abs(item.width*Math.cos(rad))+Math.abs(item.height*Math.sin(rad));
      const h=Math.abs(item.width*Math.sin(rad))+Math.abs(item.height*Math.cos(rad));
      scale=Math.max(.01,Math.min((stage.clientWidth-32)/w,(stage.clientHeight-32)/h));paint();
    };
    // 缩放以光标为锚点；旋转后的图像仍围绕同一个中心缩放，避免图像跳回原点。
    const zoom=(next,cx=0,cy=0)=>{next=Math.max(.01,Math.min(16,next));const ratio=next/scale;x=cx-(cx-x)*ratio;y=cy-(cy-y)*ratio;scale=next;fitting=false;paint();};
    const rotate=value=>{angle=((value+180)%360+360)%360-180;if(fitting)fit();else paint();};
    const resize=new ResizeObserver(()=>{if(fitting)fit();});resize.observe(stage);
    current.onclose=()=>{if(dialog===current){++viewerTicket;dialog=null;}++loadTicket;resize.disconnect();img.removeAttribute('src');current.remove();if(!dialog?.open&&opener?.isConnected)opener.focus();};
    q('[data-close]').onclick=()=>current.close();q('[data-fit]').onclick=fit;
    q('[data-actual]').onclick=()=>{fitting=false;scale=1;x=y=0;paint();};
    q('[data-plus]').onclick=()=>zoom(scale*1.25);q('[data-minus]').onclick=()=>zoom(scale/1.25);
    q('[data-left]').onclick=()=>rotate(angle-90);q('[data-right]').onclick=()=>rotate(angle+90);
    q('[data-angle]').onchange=e=>{if(e.target.value!==''&&e.target.checkValidity())rotate(Number(e.target.value));else e.target.value=angle;};
    const wheel=(dy,cx,cy,page=false)=>{const r=stage.getBoundingClientRect();const delta=dy*(page?r.height:1);zoom(scale*Math.exp(-Math.max(-200,Math.min(200,delta))*.002),(cx-r.left-r.width/2)*stage.clientWidth/r.width,(cy-r.top-r.height/2)*stage.clientHeight/r.height);};
    stage.addEventListener('wheel',e=>{e.preventDefault();e.stopPropagation();wheel(e.deltaY*(e.deltaMode===1?16:1),e.clientX,e.clientY,e.deltaMode===2);},{passive:false});
    // Qt 兼容引擎由宿主统一转发滚轮；复用同一个缩放函数，不让输入滚动背后的列表。
    stage.addEventListener('canvas-wheel',e=>wheel(e.detail.dy,e.detail.x,e.detail.y,e.detail.pageY));
    stage.onpointerdown=e=>{if(e.button!==0)return;stage.focus();stage.setPointerCapture(e.pointerId);drag={id:e.pointerId,x:e.clientX,y:e.clientY};};
    stage.onpointermove=e=>{if(!drag||drag.id!==e.pointerId)return;const r=stage.getBoundingClientRect();x+=(e.clientX-drag.x)*stage.clientWidth/r.width;y+=(e.clientY-drag.y)*stage.clientHeight/r.height;drag.x=e.clientX;drag.y=e.clientY;fitting=false;paint();};
    stage.onpointerup=stage.onpointercancel=stage.onlostpointercapture=()=>{drag=null;};
    stage.ondblclick=fit;
    current.addEventListener('keydown',e=>{
      // 模态大图独占键盘，避免后台卡牌快捷键同时触发；输入框保留原生编辑行为。
      e.stopPropagation();if(e.target.matches('input'))return;
      if(e.key.toLowerCase()==='f'){e.preventDefault();fit();}
      else if(e.key==='1'){e.preventDefault();q('[data-actual]').click();}
      else if(e.key==='+'||e.key==='='){e.preventDefault();zoom(scale*1.25);}
      else if(e.key==='-'){e.preventDefault();zoom(scale/1.25);}
      else if(['ArrowLeft','ArrowRight','ArrowUp','ArrowDown'].includes(e.key)){e.preventDefault();fitting=false;x+=e.key==='ArrowLeft'?40:e.key==='ArrowRight'?-40:0;y+=e.key==='ArrowUp'?40:e.key==='ArrowDown'?-40:0;paint();}
    });
    const load=async()=>{
      const loadId=++loadTicket;media=null;q('[data-export-image]').disabled=true;img.hidden=true;
      q('.gallery-loading').hidden=false;q('.gallery-loading').textContent='正在读取原始高清纹理…';
      try {
        const result=await api('gallery_image',{identity:item.id,rgb:q('[data-rgb]').checked});
        if(token!==viewerTicket||loadId!==loadTicket||!current.open)return;
        img.onload=()=>{if(loadId!==loadTicket||!current.open)return;media=result;img.hidden=false;q('.gallery-loading').hidden=true;q('[data-export-image]').disabled=false;fit();};
        img.onerror=()=>{q('.gallery-loading').textContent='图片无法显示，请重新打开或重新建立索引。';};
        img.src=result.url;
      } catch(error){if(token===viewerTicket&&loadId===loadTicket)q('.gallery-loading').textContent='读取失败：'+error.message;}
    };
    q('[data-rgb]').onchange=load;
    q('[data-export-image]').onclick=guarded(async()=>{if(media){await exportFiles({gallery_id:item.id,gallery_rgb:media.rgb});const folder=state.exports[0]?.folder;if(folder&&current.open){q('[data-export-folder]').hidden=false;q('[data-export-folder]').onclick=()=>host.openFolder(folder);}}});
    current.showModal();stage.focus();await load();
  }
  return {filters,render,leave,open};
})();
