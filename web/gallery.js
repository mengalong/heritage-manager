(() => {
  const $=id=>document.getElementById(id);
  const sourceNames={visit:'文博足迹',workshop:'图鉴工坊'};
  const sources=document.querySelectorAll('.gallery-sources [data-source]');
  const preview=$('galleryPreview');
  const stage=$('galleryPhotoStage');
  const loadPreview=window.createPhotoPreviewLoader(preview,$('galleryPhoto'),$('galleryPhotoStatus'));
  const photoInfo=window.createOriginalPhotoInfo(preview,$('galleryPhotoInfoPanel'),$('galleryOriginalInfo'));
  const search=$('galleryQuery');
  const cards=$('galleryPhotos');
  const more=$('galleryMore');
  const loader=window.createGalleryLoader();
  let photos=[], displayed=[], position=0, selectedSource='all';
  let rendered=0, renderedQuery='', angle=0, zoom=1, panX=0, panY=0, drag;

  function imageURL(photo,{thumbnail=false,info=false}={}) {
    const params=new URLSearchParams(thumbnail ? {thumb:'1'} : {});
    const endpoint=info ? 'photo-info' : 'photo';
    if (photo.source==='visit') {
      params.set('id',photo.id);
      return '/api/visits/'+endpoint+'?'+params;
    }
    params.set('id',photo.artifact);
    params.set('file',photo.file);
    params.set('project',photo.project);
    return '/api/'+endpoint+'?'+params;
  }

  function showPhoto(index) {
    const photo=displayed[index];
    if (!photo) return;
    position=index;
    $('galleryPhotoTitle').textContent=photo.name;
    $('galleryPhotoOrigin').textContent=[
      sourceNames[photo.source],photo.context,photo.captured?.slice(0,10)
    ].filter(Boolean).join(' · ');
    const link=$('galleryPhotoSource');
    const fromVisit=photo.source==='visit';
    link.href=fromVisit ? '/visits?'+new URLSearchParams({visit:photo.visit})
      : '/?'+new URLSearchParams({project:photo.project,artifact:photo.artifact});
    link.textContent=fromVisit ? '查看这次参观' : '在图鉴工坊查看';
    $('galleryPhotoIndex').textContent=(index+1)+' / '+displayed.length;
    $('previousGalleryPhoto').disabled=index===0;
    $('nextGalleryPhoto').disabled=index===displayed.length-1;
    if (!preview.open) photoInfo.close();
    photoInfo.setSource(imageURL(photo,{info:true}));
    angle=0;
    zoom=1;
    panX=panY=0;
    loadPreview(imageURL(photo),photo.name).then(loaded=>{if(loaded)applyView();});
    if (!preview.open) preview.showModal();
    applyView();
  }

  function applyView() {
    const image=$('galleryPhoto');
    const sideways=window.fitPreviewRotation(image,stage,angle);
    const width=sideways ? image.naturalHeight : image.naturalWidth;
    const height=sideways ? image.naturalWidth : image.naturalHeight;
    const fit=width && height ? Math.min(stage.clientWidth/width,stage.clientHeight/height) : 0;
    const xLimit=Math.max(0,(width*fit*zoom-stage.clientWidth)/2);
    const yLimit=Math.max(0,(height*fit*zoom-stage.clientHeight)/2);
    panX=Math.max(-xLimit,Math.min(xLimit,panX));
    panY=Math.max(-yLimit,Math.min(yLimit,panY));
    image.style.transform=`translate(-50%, -50%) translate(${panX}px, ${panY}px) scale(${zoom}) rotate(${angle}deg)`;
    $('galleryZoomValue').value=Math.round(zoom*100)+'%';
    stage.toggleAttribute('data-pannable',Boolean(xLimit || yLimit));
  }
  function setZoom(value) {
    zoom=Math.max(.4,Math.min(8,value));
    applyView();
  }
  $('galleryRotateLeft').onclick=()=>{angle=(angle-90)%360;panX=panY=0;applyView();};
  $('galleryRotateRight').onclick=()=>{angle=(angle+90)%360;panX=panY=0;applyView();};
  $('galleryZoomOut').onclick=()=>setZoom(zoom/1.2);
  $('galleryZoomIn').onclick=()=>setZoom(zoom*1.2);
  $('galleryFit').onclick=()=>{panX=panY=0;setZoom(1);};
  stage.addEventListener('wheel',event=>{
    if (!event.deltaY || $('galleryPhoto').hidden) return;
    event.preventDefault();
    setZoom(event.deltaY<0 ? zoom*1.15 : zoom/1.15);
  },{passive:false});
  stage.onpointerdown=event=>{
    if (event.button!==0 || drag || !stage.hasAttribute('data-pannable')) return;
    drag={id:event.pointerId,x:event.clientX-panX,y:event.clientY-panY};
    stage.setPointerCapture(event.pointerId);
  };
  stage.onpointermove=event=>{
    if (event.pointerId!==drag?.id) return;
    panX=event.clientX-drag.x;
    panY=event.clientY-drag.y;
    applyView();
  };
  stage.onlostpointercapture=()=>{drag=null;};
  new ResizeObserver(()=>{if(preview.open)applyView();}).observe(stage);

  function render(source) {
    selectedSource=source;
    for (const control of sources) control.setAttribute('aria-pressed',String(control.dataset.source===source));
    renderedQuery=search.value;
    const matches=window.gallerySearchMatcher(renderedQuery);
    displayed=photos.filter(photo=>(source==='all' || photo.source===source) &&
      (!matches || matches(photo.name,photo.original,photo.file,...(photo.artifact_names || []))));
    cards.replaceChildren();
    rendered=0;
    updateCount();
    appendGalleryBatch();
  }

  function updateCount() {
    $('galleryCount').textContent=displayed.length ? displayed.length+' 张照片'
      : search.value.trim() ? '没有找到匹配的照片' : '暂无照片';
  }

  function watchGalleryMore() {
    loader.disconnect();
    more.hidden=rendered>=displayed.length;
    if (!more.hidden) loader.watch(more,appendGalleryBatch);
  }

  function appendGalleryBatch() {
    const batch=document.createDocumentFragment();
    for (const photo of displayed.slice(rendered,rendered+32)) {
      const card=document.createElement('figure');
      card.className='photo-card collection-photo';
      const open=document.createElement('button');
      open.type='button';
      open.className='photo-card-open';
      open.onclick=()=>showPhoto(displayed.indexOf(photo));
      const thumb=document.createElement('img');
      thumb.loading='lazy';
      thumb.src=imageURL(photo,{thumbnail:true});
      thumb.alt='';
      const copy=document.createElement('div');
      const name=document.createElement('span');
      name.textContent=photo.name;
      const origin=document.createElement('small');
      origin.textContent=sourceNames[photo.source];
      copy.append(name,origin);
      open.append(thumb,copy);
      card.append(open);
      batch.append(card);
      rendered++;
    }
    cards.append(batch);
    watchGalleryMore();
  }
  window.bindGallerySearch($('gallerySearch'),search,submitted=>{
    const changed=search.value!==renderedQuery;
    if (changed) render(selectedSource);
    if (changed || submitted) window.scrollTo(0,0);
  });
  $('loadGalleryPhotos').onclick=event=>{
    const firstNew=rendered;
    appendGalleryBatch();
    if (!event.detail) cards.children[firstNew]?.querySelector('button').focus();
  };

  $('removeGalleryPreviewPhoto').onclick=()=>{
    const photo=displayed[position];
    const fromVisit=photo.source==='visit';
    const destination=fromVisit ? '参观记录的「任务记录 → 已删除照片」' : '图鉴工坊的「回收站」';
    window.confirmPreviewPhotoRemoval({
      message:'可以在'+destination+'中恢复。',
      remove:async()=>{
        const path=fromVisit ? '/api/visits/delete-photo' : '/api/delete';
        const body=fromVisit ? {id:photo.id,visit:photo.visit} : {id:photo.artifact,project:photo.project,file:photo.file};
        const response=await fetch(path,{method:'POST',
          headers:{'Content-Type':'application/json','X-Heritage-Token':window.heritageToken},body:JSON.stringify(body)});
        const result=await response.json();
        if (!response.ok) throw Error(result.error || '删除照片失败。');
      },
      onRemoved:()=>{
        photos=photos.filter(item=>item!==photo);
        const index=displayed.indexOf(photo);
        displayed.splice(index,1);
        if (index<rendered) {
          cards.children[index].remove();
          rendered--;
        }
        updateCount();
        watchGalleryMore();
        if (displayed.length) showPhoto(Math.min(position,displayed.length-1));
        else preview.close();
      },
    });
  };
  $('previousGalleryPhoto').onclick=()=>showPhoto(position-1);
  $('nextGalleryPhoto').onclick=()=>showPhoto(position+1);
  preview.addEventListener('keydown',event=>{
    if (event.key!=='ArrowLeft' && event.key!=='ArrowRight') return;
    event.preventDefault();
    showPhoto(position+(event.key==='ArrowLeft' ? -1 : 1));
  });
  for (const control of sources) {
    control.disabled=true;
    control.onclick=()=>render(control.dataset.source);
  }

  async function load() {
    try {
      const response=await fetch('/api/gallery-photos');
      const data=await response.json();
      if (!response.ok) throw Error(data.error || '读取图库失败。');
      const visits=data.photos.filter(photo=>photo.source==='visit');
      const workshop=data.photos.filter(photo=>photo.source==='workshop');
      const length=Math.max(visits.length,workshop.length);
      for (let index=0;index<length;index++) {
        if (visits[index]) photos.push(visits[index]);
        if (workshop[index]) photos.push(workshop[index]);
      }
      $('galleryError').textContent=data.errors.join('\n');
      search.disabled=false;
      for (const control of sources) control.disabled=false;
      render('all');
    } catch (error) {
      $('galleryCount').textContent='';
      $('galleryError').textContent=error.message;
    }
  }
  load();
})();
