(() => {
  window.fitPreviewRotation=function(image,stage,angle) {
    const sideways=angle%180!==0;
    image.style.setProperty('--preview-fit-width',sideways ? stage.clientHeight+'px' : '100%');
    image.style.setProperty('--preview-fit-height',sideways ? stage.clientWidth+'px' : '100%');
    return sideways;
  };

  const dialog=document.createElement('dialog');
  dialog.className='original-photo-info';
  dialog.setAttribute('data-dismiss-backdrop','');
  dialog.setAttribute('aria-labelledby','originalPhotoInfoTitle');
  dialog.innerHTML=`
    <header class="dialog-heading">
      <h2 id="originalPhotoInfoTitle">图片详情</h2>
      <button type="button" class="quiet dialog-close" data-close>关闭</button>
    </header>
    <p data-photo-info-status role="status"></p>
    <dl></dl>
  `;
  document.body.append(dialog);
  const status=dialog.querySelector('[data-photo-info-status]');
  const fields=dialog.querySelector('dl');
  let request=0;

  const bytes=new Intl.NumberFormat('zh-CN');
  const sizeFormat=new Intl.NumberFormat('zh-CN',{maximumFractionDigits:2});
  function formatSize(size) {
    if (size<1000) return bytes.format(size)+' 字节';
    const mb=size>=1000000;
    return sizeFormat.format(size/(mb ? 1000000 : 1000))+(mb ? ' MB' : ' KB')+'（'+bytes.format(size)+' 字节）';
  }

  window.showOriginalPhotoInfo=async function(path) {
    if (dialog.open) return;
    const version=++request;
    const active=()=>dialog.open && version===request;
    fields.replaceChildren();
    status.textContent='正在读取原图信息…';
    dialog.showModal();
    try {
      const response=await fetch(path);
      const info=await response.json();
      if (!response.ok) throw Error(info.error || '读取原图信息失败。');
      if (!active()) return;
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
      if (active()) status.textContent=error.message;
    }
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
