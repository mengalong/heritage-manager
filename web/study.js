(() => {
  const $ = id => document.getElementById(id);
  const token = $('studyLibrary').dataset.token;
  const route = new URLSearchParams(location.search);
  const visitId = route.get('visit');
  const imageLink = location.pathname==='/study/image';
  const preview = $('studyViewer');
  const albumViewer = window.createAlbumPhotoViewer(preview,$('studyPhotoInfoPanel'),$('studyOriginalInfo'));
  const editorForm = $('studyEditorForm');
  const uploadForm = $('studyUploadForm');
  const linkForm = $('studyLinkForm');
  const formatter = new Intl.DateTimeFormat('zh-CN',{
    year:'numeric', month:'2-digit', day:'2-digit', hour:'2-digit', minute:'2-digit', hourCycle:'h23',
  });
  const fileTypes = {'.doc':'word','.docx':'word','.ppt':'ppt','.pptx':'ppt','.xls':'excel','.xlsx':'excel','.pdf':'pdf'};
  const editableOffice = new Set(['.docx','.pptx','.xlsx']);
  const archiveExtensions = new Set(['.zip','.zipx','.rar','.7z','.tar','.gz','.tgz','.bz2','.tbz','.tbz2','.xz','.txz','.zst']);
  const labels = {word:'Word',ppt:'PPT',excel:'Excel',pdf:'PDF',image:'图片',archive:'压缩包',other:'其他格式'};
  const fileType = version => version.preview_image ? 'image' :
    fileTypes[version.extension] || (archiveExtensions.has(version.extension) ? 'archive' : 'other');
  let entries = [];
  let visits = new Map();
  let trash = route.get('trash')==='1';
  let selected = route.get(imageLink ? 'entry' : 'id');
  let shownTheme = null;
  let editEntry = null;
  let uploadEntry = null;
  let uploadTarget = null;

  function node(tag, value='', cls='') {
    const element = document.createElement(tag);
    element.textContent = value;
    if (cls) element.className = cls;
    return element;
  }
  function button(label, click, cls='') {
    const element = node('button',label,cls);
    element.type = 'button';
    element.onclick = click;
    return element;
  }
  function link(label, url) {
    const element = node('a',label);
    element.href = url;
    return element;
  }
  function time(value) {
    const element = node('time',formatter.format(new Date(value)));
    element.dateTime = value;
    return element;
  }
  function visitURL(id) { return '/visits?'+new URLSearchParams({visit:id}); }
  function fileURL(id, download=false) {
    const query = new URLSearchParams({id});
    if (download) query.set('download','1');
    return '/api/study/file?'+query;
  }
  function imageURL(photo, thumbnail=false) {
    const query = new URLSearchParams({id:photo.id,preview:'image'});
    if (thumbnail) query.set('thumb','1');
    return '/api/study/file?'+query;
  }
  function visitLabel(visit) {
    return [visit.date,visit.venue,visit.exhibition].filter(Boolean).join(' · ');
  }
  async function api(action, data) {
    const response = await fetch('/api/study'+(action ? '/'+action : ''), data ? {
      method:'POST', headers:{'Content-Type':'application/json','X-Heritage-Token':token}, body:JSON.stringify(data),
    } : {cache:'no-store'});
    const result = await response.json();
    if (!response.ok) throw Error(result.error || '读取资料失败');
    return result;
  }
  const themeName = entry => entry.topic || entry.title;
  const themeKey = name => name.normalize('NFKC').trim().toLowerCase();
  function collectThemes(scope) {
    const themes = new Map();
    for (const entry of scope) {
      const name = themeName(entry);
      const key = themeKey(name);
      if (!themes.has(key)) themes.set(key,{name,members:[]});
      themes.get(key).members.push(entry);
    }
    return [...themes.values()];
  }
  function visibleAttachments(entry) {
    const showDeleted = trash && !entry.deleted_at;
    return entry.attachments.filter(attachment=>Boolean(attachment.deleted_at)===showDeleted);
  }
  function openPhoto(id) {
    if (!shownTheme) return false;
    const photos = shownTheme.members.flatMap(entry=>visibleAttachments(entry).filter(file=>!file.deleted_at)
      .map(file=>file.versions.find(version=>version.id===id) || file.versions[0]))
      .filter(version=>version.preview_image);
    const index = photos.findIndex(photo=>photo.id===id);
    if (index<0) return false;
    const theme = shownTheme.name;
    function showPhoto(position) {
      const photo = photos[position];
      $('studyViewerTitle').textContent = photo.name;
      $('studyViewerMeta').textContent = theme+' · v'+photo.version;
      $('studyViewerDownload').href = fileURL(photo.id,true);
      if (!preview.open) albumViewer.info.close();
      albumViewer.info.setSource('/api/study/photo-info?'+new URLSearchParams({id:photo.id}));
      albumViewer.load(imageURL(photo),photo.name);
      albumViewer.setNavigation(photos,position,{
        label:'同主题图片',thumbnail:photo=>imageURL(photo,true),name:photo=>photo.name,onSelect:showPhoto,
      });
      if (!preview.open) {
        preview.showModal();
        albumViewer.revealSelection();
      }
    }
    showPhoto(index);
    return true;
  }
  function matchesEntry(entry, matches) {
    return !matches || matches(entry.title,entry.topic,entry.summary,entry.tags,entry.source,
      ...visibleAttachments(entry).flatMap(attachment => attachment.versions.map(version => version.name)),
      ...entry.visits.map(id => visits.has(id) ? visitLabel(visits.get(id)) : ''));
  }
  function render() {
    const themes = collectThemes(entries.filter(entry=>trash ? entry.deleted_at || visibleAttachments(entry).length : !entry.deleted_at));
    $('studyTrash').setAttribute('aria-pressed',String(trash));
    const matcher = window.gallerySearchMatcher($('studySearch').value);
    const type = $('studyType').value;
    const rows = themes.filter(theme=>(!visitId || theme.members.some(entry=>entry.visits.includes(visitId))) &&
      theme.members.some(entry=>matchesEntry(entry,matcher) &&
      (!type || visibleAttachments(entry).some(attachment=>fileType(attachment.versions[0])===type))));
    const active = rows.find(theme=>theme.members.some(entry=>entry.id===selected)) || rows[0];
    selected = active?.members[0].id;
    const list = $('studyList');
    list.replaceChildren(...rows.map(theme=>{
      const id = theme.members[0].id;
      const control = button('',()=>{
        selected = id;
        render();
        [...list.children].find(item=>item.dataset.id===id)?.focus({preventScroll:true});
        if (matchMedia('(max-width:800px)').matches) $('studyDetail').scrollIntoView({block:'start'});
      });
      control.dataset.id=id;
      control.setAttribute('aria-pressed',String(theme===active));
      const files = theme.members.flatMap(visibleAttachments);
      const types = [...new Set(files.map(item=>labels[fileType(item.versions[0])]))];
      const description = node('span',[files.length+' 个文件',...types].join(' · '),'study-muted');
      const uploaded = node('span','首次上传 ','study-muted');
      uploaded.append(time(theme.members.at(-1).uploaded_at));
      control.append(node('strong',theme.name),description,uploaded);
      return control;
    }));
    if (!rows.length) list.append(node('p',matcher || type ? '没有匹配的主题' :
      trash ? '回收站为空' : visitId ? '本次参观还没有关联资料' : '还没有学习资料','study-muted'));
    $('studyCount').textContent = rows.length+' 个主题';
    renderDetail(active);
    const available = collectThemes(entries.filter(entry=>!entry.deleted_at))
      .some(theme=>theme.members.every(entry=>!entry.visits.includes(visitId)));
    $('studyLink').hidden = !visits.has(visitId) || trash;
    $('studyLink').disabled = !available;
  }
  function fileRow(version, label, entry, editing=false) {
    const row = node('div','','study-file');
    const info = node('div');
    const uploaded = node('small',label+(version.edited ? ' · 在线保存 ' : ' · 上传 '),'study-muted');
    uploaded.append(time(version.uploaded_at));
    info.append(node('strong',version.name),uploaded);
    const actions = node('div','','study-actions');
    function viewerAction(label, path, mode='view') {
      const query = new URLSearchParams({id:version.id,entry:entry.id,mode});
      if (visitId) query.set('visit',visitId);
      if (trash) query.set('trash','1');
      return link(label,'/study/'+path+'?'+query);
    }
    if (version.extension==='.pdf') actions.append(viewerAction('预览 PDF','pdf'));
    else if (version.preview_image) {
      const open = viewerAction('预览图片','image');
      open.onclick = event=>{
        if (event.button!==0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
        if (openPhoto(version.id)) event.preventDefault();
      };
      actions.append(open);
    }
    else if (['word','ppt','excel'].includes(fileType(version))) {
      actions.append(viewerAction('预览','office'));
      if (editing && editableOffice.has(version.extension)) actions.append(viewerAction('在线编辑','office','edit'));
    }
    actions.append(link('下载原件',fileURL(version.id,true)));
    row.append(info,actions);
    return {row,actions};
  }
  function renderDetail(theme) {
    shownTheme = theme;
    const detail = $('studyDetail');
    detail.replaceChildren();
    detail.hidden = !theme;
    if (!theme) return;
    const main = theme.members.at(-1);
    const grouped = theme.members.length>1;
    const heading = node('div','','study-detail-heading');
    const actions = node('div','','study-actions');
    if (!trash) actions.append(button('添加文件',()=>openUpload(main,null,theme.name),'primary'));
    if (!grouped) appendEntryActions(main,actions);
    heading.append(node('h2',theme.name),actions);
    const uploaded = node('p','首次上传于 ','study-muted');
    uploaded.append(time(main.uploaded_at));
    detail.append(heading,uploaded);
    for (const entry of theme.members) {
      const files = node('section');
      if (grouped) {
        const groupHeading = node('div','','study-detail-heading');
        const groupActions = node('div','','study-actions');
        appendEntryActions(entry,groupActions,true);
        groupHeading.append(node('h3',entry.title),groupActions);
        files.append(groupHeading);
      } else files.append(node('h3',trash && !entry.deleted_at ? '已删除文件' : '文件'));
      if (entry.tags) files.append(node('p',entry.tags,'study-muted'));
      if (entry.summary) files.append(node('p',entry.summary,'study-description'));
      if (entry.source) files.append(node('p','出处 '+entry.source,'study-description'));
      const attachments = visibleAttachments(entry);
      if (!attachments.length) files.append(node('p','这个主题暂无文件','study-muted'));
      for (const attachment of attachments) renderAttachment(files,entry,attachment);
      detail.append(files);
    }
    const linked = [...new Set(theme.members.flatMap(entry=>entry.visits))];
    if (linked.length) {
      const references = node('section');
      const related = node('ul');
      for (const id of linked) {
        const visit = visits.get(id);
        if (!visit) continue;
        const item = node('li');
        item.append(link(visitLabel(visit),visitURL(id)));
        related.append(item);
      }
      references.append(node('h3','关联参观'),related);
      detail.append(references);
    }
  }
  function appendEntryActions(entry,actions,grouped=false) {
    if (entry.deleted_at) actions.append(button(grouped ? '恢复资料' : '恢复主题',()=>changeTrash(entry,false),'primary'));
    else if (!trash) actions.append(button(grouped ? '编辑资料' : '编辑主题',()=>openEditor(entry)),
      button('移入回收站',()=>changeTrash(entry,true),'quiet danger'));
  }
  function renderAttachment(attachments,entry,attachment) {
    const [current,...previous] = attachment.versions;
    if (attachment.deleted_at) {
      const row = node('div','','study-file');
      const info = node('div');
      const deleted = node('small','删除于 ','study-muted');
      deleted.append(time(attachment.deleted_at));
      info.append(node('strong',current.name),deleted);
      row.append(info,button('恢复文件',()=>changeAttachmentTrash(entry,attachment,false)));
      attachments.append(row);
      return;
    }
    const {row,actions:fileActions} = fileRow(current,'v'+current.version,entry,!entry.deleted_at);
    if (!entry.deleted_at) fileActions.append(
      button('上传新版',()=>openUpload(entry,attachment),'quiet'),
      button('删除文件',()=>changeAttachmentTrash(entry,attachment,true),'quiet danger'),
    );
    attachments.append(row);
    if (previous.length) {
      const history = node('details');
      history.append(node('summary','历史版本（'+previous.length+'）'));
      for (const version of previous) {
        const item = fileRow(version,'v'+version.version,entry);
        if (!entry.deleted_at) item.actions.append(button('设为当前',async()=>{
          try {
            await api('restore-version',{id:entry.id,version:version.id});
            await reload();
          } catch (failure) { $('studyError').textContent=failure.message; }
        },'quiet'));
        history.append(item.row);
      }
      attachments.append(history);
    }
  }
  async function reload(requestedImage) {
    const result = await api('');
    entries = result.entries;
    if (requestedImage) {
      const entry = entries.find(entry=>entry.attachments.some(file=>!file.deleted_at &&
        file.versions.some(version=>version.id===requestedImage && version.preview_image)));
      if (entry) {
        selected = entry.id;
        trash = Boolean(entry.deleted_at);
      }
    }
    visits = new Map(result.visits.map(visit=>[visit.id,visit]));
    const visit = visits.get(visitId);
    $('studyVisitContext').hidden = !visit;
    if (visit) {
      $('studyVisitBack').href = visitURL(visit.id);
      $('studyVisitBack').textContent = visitLabel(visit);
    } else if (visitId) {
      $('studyError').textContent = '本次参观已不存在。可从顶部进入全部学习资料。';
    }
    $('studyAdd').disabled = Boolean(visitId && !visit);
    render();
  }
  function openEditor(entry=null) {
    editEntry = entry;
    editorForm.reset();
    editorDrop.refresh();
    editorForm.querySelector('.error').textContent = '';
    $('studyEditorTitle').textContent = entry ? '编辑主题' : '按主题添加文件';
    $('studyNewFiles').hidden = Boolean(entry);
    editorForm.elements.files.required = !entry;
    editorForm.elements.theme.value = entry ? themeName(entry) : '';
    for (const key of ['summary','tags','source']) editorForm.elements[key].value = entry?.[key] || '';
    const themes = collectThemes(entries.filter(item=>!item.deleted_at));
    $('studyTopicSuggestions').replaceChildren(...themes.map(({name})=>new Option(name)));
    $('studyThemeFields').open = Boolean(entry);
    updateThemeMatch();
    const linked = entry?.visits || (visits.has(visitId) ? [visitId] : []);
    const options = $('studyVisitOptions');
    options.replaceChildren(...[...visits.values()].map(visit=>{
      const field = node('label');
      const input = node('input');
      input.type = 'checkbox';
      input.name = 'visits';
      input.value = visit.id;
      input.checked = linked.includes(visit.id);
      field.append(input,visitLabel(visit));
      return field;
    }));
    if (!visits.size) options.append(node('p','暂无参观记录','study-muted'));
    $('studyVisitPicker').open = linked.length>0;
    updateVisitCount();
    $('studyEditor').showModal();
  }
  function updateThemeMatch() {
    const key = themeKey(editorForm.elements.theme.value);
    const existing = !editEntry && key && entries.find(entry=>!entry.deleted_at && themeKey(themeName(entry))===key);
    $('studyThemeMatch').hidden = !existing;
    $('studyThemeMatch').textContent = existing ? '文件将添加到已有主题「'+themeName(existing)+'」。' : '';
    $('studyThemeFields').hidden = Boolean(existing);
  }
  editorForm.elements.theme.oninput = updateThemeMatch;
  function updateVisitCount() {
    const count = $('studyVisitOptions').querySelectorAll('input:checked').length;
    $('studyVisitCount').textContent = count ? '（'+count+' 条）' : '';
  }
  $('studyVisitOptions').onchange = updateVisitCount;
  $('studyVisitSearch').oninput = () => {
    const matches = window.gallerySearchMatcher($('studyVisitSearch').value);
    for (const label of $('studyVisitOptions').querySelectorAll('label')) label.hidden=Boolean(matches && !matches(label.textContent));
  };
  function openUpload(entry,attachment=null,name=themeName(entry)) {
    uploadEntry = entry;
    uploadTarget = attachment;
    uploadForm.reset();
    uploadForm.querySelector('.error').textContent = '';
    $('studyUploadTitle').textContent = attachment ? '上传新版 · '+attachment.versions[0].name : '添加到「'+name+'」';
    $('studyUploadLabel').textContent = attachment ? '拖入或选择一个新版文件' : '拖入文件，或选择多个文件';
    uploadForm.elements.files.multiple = !attachment;
    const extension = attachment?.versions[0].extension;
    if (extension) uploadForm.elements.files.accept = extension;
    else uploadForm.elements.files.removeAttribute('accept');
    uploadDrop.refresh();
    $('studyUpload').showModal();
  }
  function showSavedEntry() {
    trash = false;
    $('studySearch').value = '';
    $('studyType').value = '';
  }
  function readFile(file) {
    return new Promise((resolve,reject)=>{
      const reader = new FileReader();
      reader.onload = () => resolve({name:file.name,data:reader.result.split(',',2)[1]});
      reader.onerror = () => reject(Error('无法读取 '+file.name));
      reader.readAsDataURL(file);
    });
  }
  function bindFileDrop(zone,form) {
    const input = form.elements.files;
    const picked = zone.querySelector('.study-picked');
    const notice = form.querySelector('.error');
    function refresh() {
      picked.replaceChildren(...[...input.files].map(file=>node('li',file.name)));
    }
    input.addEventListener('change',()=>{
      notice.textContent = '';
      refresh();
    });
    for (const type of ['dragenter','dragover']) zone.addEventListener(type,event=>{
      if (!event.dataTransfer.types.includes('Files')) return;
      event.preventDefault();
      event.dataTransfer.dropEffect = input.disabled ? 'none' : 'copy';
      if (!input.disabled) zone.dataset.over = '';
    });
    zone.addEventListener('dragleave',event=>{
      if (!(event.relatedTarget instanceof Node) || !zone.contains(event.relatedTarget)) delete zone.dataset.over;
    });
    zone.addEventListener('drop',event=>{
      if (!event.dataTransfer.types.includes('Files')) return;
      event.preventDefault();
      delete zone.dataset.over;
      if (input.disabled) return;
      const dropped = [...event.dataTransfer.files];
      if (!input.multiple && dropped.length>1) {
        notice.textContent = '上传新版时请选择一个文件。';
        return;
      }
      if (!dropped.length) {
        notice.textContent = '请拖入文件。';
        return;
      }
      const files = input.multiple ? [...input.files,...dropped] : dropped;
      const selection = new Map(files.map(file=>[JSON.stringify([file.name,file.size,file.lastModified]),file]));
      try {
        validateFiles([...selection.values()]);
        const transfer = new DataTransfer();
        for (const file of selection.values()) transfer.items.add(file);
        input.files = transfer.files;
        input.dispatchEvent(new Event('change',{bubbles:true}));
      } catch (failure) { notice.textContent = failure.message; }
    });
    return {refresh};
  }
  const editorDrop = bindFileDrop($('studyNewFiles'),editorForm);
  const uploadDrop = bindFileDrop($('studyMoreFiles'),uploadForm);
  function validateFiles(files) {
    if (files.length>20 || files.reduce((size,file)=>size+file.size,0)>100*1024*1024) {
      throw Error('单次最多上传 20 个附件，总大小不能超过 100 MB');
    }
  }
  async function encodeFiles(files) {
    const list = [...files];
    validateFiles(list);
    return Promise.all(list.map(readFile));
  }
  async function submit(form, operation, label) {
    const dialog = form.closest('dialog');
    const error = form.querySelector('.error');
    const controls = [...form.querySelectorAll('input,textarea,button')].filter(control=>!control.disabled);
    const submitButton = form.querySelector('[type=submit]');
    const previousLabel = submitButton.textContent;
    controls.forEach(control=>control.disabled=true);
    submitButton.textContent = label;
    error.textContent = '';
    dialog.dataset.busy = 'true';
    try {
      const result = await operation();
      if (form!==uploadForm || !uploadTarget) showSavedEntry();
      selected = result.id;
      dialog.close();
      await reload().catch(failure => $('studyError').textContent=failure.message);
    } catch (failure) {
      error.textContent = failure.message;
    } finally {
      delete dialog.dataset.busy;
      controls.forEach(control=>control.disabled=false);
      submitButton.textContent=previousLabel;
    }
  }
  for (const dialog of [$('studyEditor'),$('studyUpload'),$('studyLinkDialog')]) {
    dialog.addEventListener('cancel',event=>{ if (dialog.dataset.busy) event.preventDefault(); });
  }
  editorForm.onsubmit = event => {
    event.preventDefault();
    const data = Object.fromEntries(new FormData(editorForm));
    delete data.files;
    data.visits = [...$('studyVisitOptions').querySelectorAll('input:checked')].map(input=>input.value);
    const files = editorForm.elements.files.files;
    submit(editorForm,async()=>{
      if (editEntry) Object.assign(data,{id:editEntry.id,revision:editEntry.revision});
      else data.files = await encodeFiles(files);
      return api('save',data);
    },'正在保存…');
  };
  uploadForm.onsubmit = event => {
    event.preventDefault();
    const files = uploadForm.elements.files.files;
    submit(uploadForm,async()=>api('attachments',{
      id:uploadEntry.id, attachment:uploadTarget?.id, files:await encodeFiles(files),
    }),'正在上传…');
  };
  async function changeTrash(entry,deleted) {
    if (deleted && !confirm('把「'+entry.title+'」移入回收站？文件和参观关联可一并恢复。')) return;
    try {
      await api(deleted ? 'trash' : 'restore',{id:entry.id});
      await reload();
    } catch (failure) { $('studyError').textContent=failure.message; }
  }
  async function changeAttachmentTrash(entry,attachment,deleted) {
    const name = attachment.versions[0].name;
    if (deleted && !confirm('把文件「'+name+'」及其历史版本移入回收站？主题中的其他文件会保留。')) return;
    const message = $('studyMessage');
    message.hidden = true;
    $('studyError').textContent = '';
    try {
      await api(deleted ? 'trash-file' : 'restore-file',{id:entry.id,attachment:attachment.id});
      await reload();
      message.textContent = deleted ? '已将「'+name+'」移入回收站，可在回收站恢复。' : '已恢复「'+name+'」。';
      message.hidden = false;
    } catch (failure) { $('studyError').textContent=failure.message; }
  }
  function renderLinkOptions() {
    const matcher = window.gallerySearchMatcher($('studyLinkSearch').value);
    const options = $('studyLinkOptions');
    const themes = collectThemes(entries.filter(entry=>!entry.deleted_at)).filter(theme=>
      theme.members.every(entry=>!entry.visits.includes(visitId)) && theme.members.some(entry=>matchesEntry(entry,matcher)));
    options.replaceChildren(...themes.map(theme=>{
        const label = node('label');
        const input = node('input');
        input.type = 'radio';
        input.name = 'entry';
        input.value = theme.members.at(-1).id;
        input.required = true;
        label.append(input,theme.name);
        return label;
      }));
    if (!options.children.length) options.append(node('p','没有匹配的资料','study-muted'));
    linkForm.querySelector('[type=submit]').disabled = !options.querySelector('input');
  }
  $('studyLink').onclick = () => {
    linkForm.reset();
    linkForm.querySelector('.error').textContent = '';
    renderLinkOptions();
    $('studyLinkDialog').showModal();
  };
  $('studyLinkSearch').oninput = renderLinkOptions;
  linkForm.onsubmit = event => {
    event.preventDefault();
    const id = new FormData(linkForm).get('entry');
    if (id) submit(linkForm,()=>api('link-visit',{id,visit:visitId}),'正在关联…');
  };
  $('studyAdd').onclick = () => openEditor();
  $('studyTrash').onclick = () => { trash = !trash; render(); };
  $('studyType').onchange = render;
  window.bindGallerySearch($('studyFilters'),$('studySearch'),render);
  const requestedImage = imageLink ? route.get('id') : null;
  reload(requestedImage).then(()=>{
    if (!imageLink) return;
    function returnToTheme() {
      const query = new URLSearchParams();
      if (selected) query.set('id',selected);
      if (visitId) query.set('visit',visitId);
      if (trash) query.set('trash','1');
      history.replaceState(null,'','/study'+(query.size ? '?'+query : ''));
    }
    if (openPhoto(requestedImage)) preview.addEventListener('close',returnToTheme,{once:true});
    else {
      returnToTheme();
      $('studyError').textContent = '图片不存在、已移入回收站或无法预览。';
    }
  }).catch(error=>{
    $('studyCount').textContent = '';
    $('studyError').textContent = error.message;
  });
})();
