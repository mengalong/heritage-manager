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
