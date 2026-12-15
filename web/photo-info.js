(() => {
  window.fitPreviewRotation=function(image,stage,angle) {
    const sideways=angle%180!==0;
    image.style.setProperty('--preview-fit-width',sideways ? stage.clientHeight+'px' : '100%');
    image.style.setProperty('--preview-fit-height',sideways ? stage.clientWidth+'px' : '100%');
    return sideways;
  };

  window.createPhotoPreviewLoader=function(dialog,image,status) {
    const template=image.cloneNode(false);
    template.removeAttribute('src');
    dialog.addEventListener('close',()=>{
      if (dialog.open) return;
      image.hidden=true;
      image.removeAttribute('src');
      status.hidden=true;
      status.textContent='';
    });

    return async (url,name)=>{
      // Reusing the displayed img can leave its previous frame visible while src is pending.
      const next=template.cloneNode(false);
      next.alt=name;
      next.hidden=true;
      image.replaceWith(next);
      image=next;
      status.textContent='正在加载图片…';
      status.hidden=false;
      next.src=url;
      try {
        await next.decode();
      } catch {
        if (dialog.open && image===next) status.textContent='图片加载失败，请重新打开重试。';
        return false;
      }
      if (!dialog.open || image!==next) return false;
      next.hidden=false;
      status.hidden=true;
      status.textContent='';
      return true;
    };
  };

  const bytes=new Intl.NumberFormat('zh-CN');
  const sizeFormat=new Intl.NumberFormat('zh-CN',{maximumFractionDigits:2});
  function formatSize(size) {
    if (size<1000) return bytes.format(size)+' 字节';
    const mb=size>=1000000;
    return sizeFormat.format(size/(mb ? 1000000 : 1000))+(mb ? ' MB' : ' KB')+'（'+bytes.format(size)+' 字节）';
  }

  window.createOriginalPhotoInfo=function(dialog,panel,trigger) {
    panel.classList.add('original-photo-info');
    panel.setAttribute('aria-labelledby',panel.id+'Title');
    panel.innerHTML=`
      <header class="dialog-heading">
        <h2>图片详情</h2>
        <button type="button" class="quiet dialog-close">关闭</button>
      </header>
      <p role="status"></p>
      <dl></dl>
    `;
    panel.querySelector('h2').id=panel.id+'Title';
    trigger.setAttribute('aria-controls',panel.id);
    trigger.setAttribute('aria-expanded','false');
    const status=panel.querySelector('[role=status]');
    const fields=panel.querySelector('dl');
    let source='',request;

    function close(restoreFocus=false) {
      request?.abort();
      panel.hidden=true;
      dialog.removeAttribute('data-photo-info-open');
      trigger.setAttribute('aria-expanded','false');
      if (restoreFocus) trigger.focus({preventScroll:true});
    }

    async function load() {
      request?.abort();
      const controller=request=new AbortController();
      fields.replaceChildren();
      status.textContent='正在读取原图信息…';
      try {
        const response=await fetch(source,{signal:controller.signal});
        const info=await response.json();
        if (!response.ok) throw Error(info.error || '读取原图信息失败。');
        if (controller.signal.aborted) return;
        for (const [label,value] of [
          ['文件名',info.original],
          ['拍摄时间',info.captured ? info.captured.replace('T',' ') : '未记录'],
          ['时间来源',info.time_source],
          ['文件大小',formatSize(info.size)],
          ['原图尺寸',info.width+' × '+info.height+' 像素'],
          ['文件格式',info.extension.replace(/^\./,'').toUpperCase()],
        ]) {
          const key=document.createElement('dt'), detail=document.createElement('dd');
          key.textContent=label;
          detail.textContent=value;
          fields.append(key,detail);
        }
        status.textContent='';
      } catch (error) {
        if (!controller.signal.aborted) status.textContent=error.message;
      }
    }

    trigger.addEventListener('click',()=>{
      if (!panel.hidden) return close();
      if (!source) return;
      panel.hidden=false;
      dialog.setAttribute('data-photo-info-open','');
      trigger.setAttribute('aria-expanded','true');
      load();
    });
    panel.querySelector('button').onclick=()=>close(true);
    dialog.addEventListener('close',()=>{ if (!dialog.open) close(); });
    return {
      close,
      setSource(url) {
        if (source===url) return;
        source=url;
        if (!source) close();
        else if (!panel.hidden) load();
      },
    };
  };

  window.createAlbumPhotoViewer=function(dialog,panel,infoButton) {
    dialog.querySelector('.viewer-layout').insertAdjacentHTML('afterbegin',`
      <section class="viewer-media" aria-label="照片">
        <div class="viewer-canvas">
          <div id="photoStage" class="photo-stage">
            <img id="zoomPhoto" alt="" draggable="false" hidden>
            <p id="photoLoadStatus" role="status" hidden></p>
          </div>
          <div id="visitPhotoSideNav" class="viewer-side-nav" role="group" aria-label="大图切换" hidden>
            <button id="previousVisitPhotoSide" type="button" aria-label="大图上一张" title="上一张"><span aria-hidden="true">◀</span></button>
            <button id="nextVisitPhotoSide" type="button" aria-label="大图下一张" title="下一张"><span aria-hidden="true">▶</span></button>
          </div>
          <div class="actions viewer-zoom" role="group" aria-label="旋转和缩放">
            <button id="photoRotateLeft" type="button" aria-label="向左旋转" title="向左旋转 90°">↶</button>
            <button id="photoRotateRight" type="button" aria-label="向右旋转" title="向右旋转 90°">↷</button>
            <button id="photoZoomOut" type="button" aria-label="缩小">−</button><button id="photoFit" type="button">适应窗口</button>
            <button id="photoZoomIn" type="button" aria-label="放大">＋</button><output id="photoPercent" aria-live="polite">100%</output>
          </div>
        </div>
        <div id="visitPhotoNavigation" class="actions viewer-toolbar" aria-label="切换照片">
          <button id="previousVisitPhoto" type="button" aria-label="上一张照片">上一张</button>
          <span id="visitPhotoPosition" role="status"></span>
          <button id="nextVisitPhoto" type="button" aria-label="下一张照片">下一张</button>
        </div>
        <div id="relatedPhotos" class="photo-thumbs" aria-label="同组照片"></div>
      </section>
    `);
    const $=id=>dialog.querySelector('#'+id);
    const stage=$('photoStage');
    const media=dialog.querySelector('.viewer-media');
    const strip=$('relatedPhotos');
    const info=window.createOriginalPhotoInfo(dialog,panel,infoButton);
    const loadImage=window.createPhotoPreviewLoader(dialog,$('zoomPhoto'),$('photoLoadStatus'));
    const zoomButtons=stage.parentElement.querySelectorAll('.viewer-zoom button');
    const previousButtons=[$('previousVisitPhoto'),$('previousVisitPhotoSide')];
    const nextButtons=[$('nextVisitPhoto'),$('nextVisitPhotoSide')];
    let photos=[], position=-1, select;
    let photoRequest=0, loadingPhoto=false, pendingThumbnails=[];
    let zoom=1, panX=0, panY=0, angle=0, dragging, blankPress;

    function step(offset) {
      if (position>=0 && photos[position+offset]) select(position+offset);
    }
    for (const button of previousButtons) button.onclick=()=>step(-1);
    for (const button of nextButtons) button.onclick=()=>step(1);
    dialog.addEventListener('keydown',event=>{
      if (!['ArrowLeft','ArrowRight'].includes(event.key) || event.target.closest('input:not([type=checkbox]),textarea,select,[contenteditable]')) return;
      event.preventDefault();
      step(event.key==='ArrowLeft' ? -1 : 1);
    });

    function revealSelection() {
      if (!dialog.open || strip.hidden) return;
      strip.children[position]?.scrollIntoView({block:'nearest',inline:'nearest'});
    }

    function setNavigation(items,index,{label,thumbnail,name,onSelect}) {
      select=onSelect;
      strip.children[position]?.setAttribute('aria-pressed','false');
      if (items.length!==photos.length || items.some((item,index)=>item!==photos[index])) {
        photos=items.slice();
        pendingThumbnails=[];
        strip.replaceChildren(...photos.map((item,index)=>{
          const button=document.createElement('button');
          button.type='button';
          button.setAttribute('aria-label','查看第 '+(index+1)+' 张照片');
          button.setAttribute('aria-pressed','false');
          button.onclick=()=>select(index);
          const image=document.createElement('img');
          image.loading='lazy';
          image.fetchPriority='low';
          image.alt='';
          const src=thumbnail(item);
          if (loadingPhoto) pendingThumbnails.push([image,src]);
          else image.src=src;
          const caption=document.createElement('span');
          caption.textContent=name(item);
          button.append(image,caption);
          return button;
        }));
      }
      position=index;
      strip.children[position]?.setAttribute('aria-pressed','true');
      for (const button of previousButtons) button.disabled=position<=0;
      for (const button of nextButtons) button.disabled=position<0 || position>=photos.length-1;
      $('visitPhotoPosition').textContent=(position+1)+' / '+photos.length;
      $('visitPhotoNavigation').hidden=photos.length<2;
      $('visitPhotoSideNav').hidden=photos.length<2;
      strip.hidden=photos.length<2;
      strip.setAttribute('aria-label',label);
      revealSelection();
    }

    function applyZoom() {
      const image=$('zoomPhoto');
      const sideways=window.fitPreviewRotation(image,stage,angle);
      const width=sideways ? image.offsetHeight : image.offsetWidth;
      const height=sideways ? image.offsetWidth : image.offsetHeight;
      const limitX=Math.max(0,(width*zoom-stage.clientWidth)/2);
      const limitY=Math.max(0,(height*zoom-stage.clientHeight)/2);
      panX=Math.max(-limitX,Math.min(limitX,panX));
      panY=Math.max(-limitY,Math.min(limitY,panY));
      image.style.transform=`translate(-50%, -50%) translate(${panX}px, ${panY}px) scale(${zoom}) rotate(${angle}deg)`;
      stage.toggleAttribute('data-pannable',!image.hidden && zoom>1);
      $('photoPercent').value=Math.round(zoom*100)+'%';
    }

    function fitPhoto() {
      zoom=1;
      panX=panY=0;
      applyZoom();
    }

    function scalePhoto(factor,point) {
      const next=Math.max(.4,Math.min(6,zoom*factor));
      if (point && next!==zoom) {
        const bounds=stage.getBoundingClientRect();
        const x=point.clientX-bounds.left-bounds.width/2, y=point.clientY-bounds.top-bounds.height/2;
        panX=x-(x-panX)*next/zoom;
        panY=y-(y-panY)*next/zoom;
      }
      zoom=next;
      applyZoom();
    }

    function rotatePhoto(offset) {
      angle=(angle+offset)%360;
      panX=panY=0;
      applyZoom();
    }

    async function load(url,name) {
      const request=++photoRequest;
      blankPress=null;
      loadingPhoto=true;
      zoomButtons.forEach(control=>{control.disabled=true;});
      angle=0;
      const loaded=loadImage(url,name);
      fitPhoto();
      const ready=await loaded;
      if (request!==photoRequest || !dialog.open) return;
      loadingPhoto=false;
      if (ready) {
        zoomButtons.forEach(control=>{control.disabled=false;});
        applyZoom();
      }
      for (const [image,src] of pendingThumbnails) image.src=src;
      pendingThumbnails=[];
    }

    $('photoFit').onclick=fitPhoto;
    $('photoRotateLeft').onclick=()=>rotatePhoto(-90);
    $('photoRotateRight').onclick=()=>rotatePhoto(90);
    $('photoZoomIn').onclick=()=>scalePhoto(1.25);
    $('photoZoomOut').onclick=()=>scalePhoto(1/1.25);
    stage.addEventListener('wheel',event=>{
      if (!event.deltaY || $('zoomPhoto').hidden) return;
      blankPress=null;
      event.preventDefault();
      scalePhoto(event.deltaY<0 ? 1.15 : 1/1.15,event);
    },{passive:false});
    function onBlank(event) {
      const image=$('zoomPhoto');
      if (event.target===media) return true;
      if (event.target!==stage || image.hidden) return false;
      const bounds=image.getBoundingClientRect();
      return event.clientX<bounds.left || event.clientX>=bounds.right ||
        event.clientY<bounds.top || event.clientY>=bounds.bottom;
    }
    function isTap(event) {
      return blankPress && Math.hypot(event.clientX-blankPress.x,event.clientY-blankPress.y)<=5;
    }
    media.onpointerdown=event=>{
      blankPress=event.isPrimary && event.button===0 && onBlank(event) ? {x:event.clientX,y:event.clientY} : null;
    };
    media.onpointermove=event=>{
      if (blankPress && !isTap(event)) blankPress=null;
    };
    media.onpointercancel=()=>{blankPress=null;};
    media.onclick=event=>{
      const dismiss=isTap(event) && onBlank(event);
      blankPress=null;
      if (dismiss) dialog.querySelector('.viewer-header > [data-close]').click();
    };
    stage.onpointerdown=event=>{
      if (!stage.hasAttribute('data-pannable') || event.button!==0 || dragging) return;
      dragging={id:event.pointerId,x:event.clientX-panX,y:event.clientY-panY};
      stage.setPointerCapture(event.pointerId);
      stage.classList.add('dragging');
    };
    stage.onpointermove=event=>{
      if (dragging?.id!==event.pointerId) return;
      panX=event.clientX-dragging.x;
      panY=event.clientY-dragging.y;
      applyZoom();
    };
    stage.onlostpointercapture=()=>{
      dragging=null;
      stage.classList.remove('dragging');
    };
    new ResizeObserver(()=>{if (dialog.open) applyZoom();}).observe(stage);
    return {info,load,applyZoom,setNavigation,revealSelection};
  };

  const removal=document.createElement('dialog');
  removal.className='photo-remove-confirm';
  removal.setAttribute('aria-labelledby','photoRemoveTitle');
  removal.innerHTML=`
    <header class="dialog-heading">
      <h2 id="photoRemoveTitle">删除这张照片？</h2>
      <button type="button" class="quiet dialog-close" data-close>关闭</button>
    </header>
    <p data-removal-message></p>
    <p data-removal-status role="status"></p>
    <div class="photo-remove-actions">
      <button type="button" data-cancel-removal data-close autofocus>取消</button>
      <button type="button" class="danger" data-confirm-removal>删除照片</button>
    </div>
  `;
  document.body.append(removal);
  const cancel=removal.querySelector('[data-cancel-removal]');
  const confirm=removal.querySelector('[data-confirm-removal]');
  const removalStatus=removal.querySelector('[data-removal-status]');
  removal.addEventListener('cancel',event=>{ if (confirm.disabled) event.preventDefault(); });
  window.confirmPreviewPhotoRemoval=function({message,remove,onRemoved}) {
    if (removal.open) return;
    removal.querySelector('[data-removal-message]').textContent=message;
    removalStatus.textContent='';
    confirm.onclick=async()=>{
      if (confirm.disabled) return;
      confirm.disabled=cancel.disabled=true;
      removalStatus.textContent='正在删除照片…';
      try {
        await remove();
      } catch (error) {
        removalStatus.textContent=error.message;
        return;
      } finally {
        confirm.disabled=cancel.disabled=false;
      }
      removal.close();
      onRemoved?.();
    };
    removal.showModal();
  };
})();
