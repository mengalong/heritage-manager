(() => {
  const $ = id => document.getElementById(id);
  const token = $('studyLibrary').dataset.token;
  const route = new URLSearchParams(location.search);
  const visitId = route.get('visit');
  const editorForm = $('studyEditorForm');
  const uploadForm = $('studyUploadForm');
  const linkForm = $('studyLinkForm');
  const formatter = new Intl.DateTimeFormat('zh-CN',{
    year:'numeric', month:'2-digit', day:'2-digit', hour:'2-digit', minute:'2-digit', hourCycle:'h23',
  });
  const fileTypes = {'.doc':'word','.docx':'word','.ppt':'ppt','.pptx':'ppt','.pdf':'pdf'};
  const labels = {word:'Word',ppt:'PPT',pdf:'PDF'};
  const accept = '.ppt,.pptx,.doc,.docx,.pdf';
  let entries = [];
  let visits = new Map();
  let topic = '';
  let trash = false;
  let selected = route.get('id');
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
  function scopedEntries() {
    return entries.filter(entry => (!visitId || entry.visits.includes(visitId)) && Boolean(entry.deleted_at)===trash);
  }
  function matchesEntry(entry, matches) {
    return !matches || matches(entry.title,entry.topic,entry.summary,entry.tags,entry.source,
      ...entry.attachments.flatMap(attachment => attachment.versions.map(version => version.name)),
      ...entry.visits.map(id => visits.has(id) ? visitLabel(visits.get(id)) : ''));
  }
  function render() {
    const scope = scopedEntries();
    const topics = [...new Set(entries.filter(entry=>!entry.deleted_at && (!visitId || entry.visits.includes(visitId)))
      .map(entry=>entry.topic).filter(Boolean))].sort((a,b)=>a.localeCompare(b,'zh-CN'));
    if (topic && !topics.includes(topic)) topic = '';
    $('studyTopics').replaceChildren(...['',...topics].map(name => {
      const control = button(name || '全部资料',()=>{
        topic = name;
        trash = false;
        render();
      },'quiet');
      control.setAttribute('aria-pressed',String(name===topic && !trash));
      return control;
    }));
    $('studyTrash').setAttribute('aria-pressed',String(trash));
    const matcher = window.gallerySearchMatcher($('studySearch').value);
    const type = $('studyType').value;
    const rows = scope.filter(entry => (!topic || entry.topic===topic) && matchesEntry(entry,matcher) &&
      (!type || entry.attachments.some(attachment=>fileTypes[attachment.versions[0].extension]===type)));
    if (!rows.some(entry=>entry.id===selected)) selected=rows[0]?.id;
    const list = $('studyList');
    list.replaceChildren(...rows.map(entry=>{
      const control = button('',()=>{
        selected = entry.id;
        render();
        [...list.children].find(item=>item.dataset.id===entry.id)?.focus({preventScroll:true});
        if (matchMedia('(max-width:800px)').matches) $('studyDetail').scrollIntoView({block:'start'});
      });
      control.dataset.id=entry.id;
      control.setAttribute('aria-pressed',String(entry.id===selected));
      const types = [...new Set(entry.attachments.map(item=>labels[fileTypes[item.versions[0].extension]]))];
      const description = node('span',[entry.topic,...types].filter(Boolean).join(' · '),'study-muted');
      const uploaded = node('span','上传 ','study-muted');
      uploaded.append(time(entry.uploaded_at));
      control.append(node('strong',entry.title),description,uploaded);
      return control;
    }));
    if (!rows.length) list.append(node('p',matcher || type || topic ? '没有匹配的资料' :
      trash ? '回收站为空' : visitId ? '本次参观还没有关联资料' : '还没有学习资料','study-muted'));
    $('studyCount').textContent = rows.length+' 份'+(trash ? '已删除资料' : '资料');
    renderDetail(rows.find(entry=>entry.id===selected));
    const available = entries.some(entry=>!entry.deleted_at && !entry.visits.includes(visitId));
    $('studyLink').hidden = !visits.has(visitId) || trash;
    $('studyLink').disabled = !available;
  }
  function fileRow(version, label) {
    const row = node('div','','study-file');
    const info = node('div');
    const uploaded = node('small',label+' · 上传 ','study-muted');
    uploaded.append(time(version.uploaded_at));
    info.append(node('strong',version.name),uploaded);
    const actions = node('div','','study-actions');
    if (version.extension==='.pdf') actions.append(button('预览 PDF',()=>{
      const url = fileURL(version.id);
      $('studyPdfTitle').textContent = version.name;
      $('studyPdfLink').href = url;
      $('studyPdfFrame').src = url;
      $('studyPdf').showModal();
    },'quiet'));
    actions.append(link('下载原件',fileURL(version.id,true)));
    row.append(info,actions);
    return {row,actions};
  }
  function renderDetail(entry) {
    const detail = $('studyDetail');
    detail.replaceChildren();
    detail.hidden = !entry;
    if (!entry) return;
    const heading = node('div','','study-detail-heading');
    const actions = node('div','','study-actions');
    if (entry.deleted_at) actions.append(button('恢复资料',()=>changeTrash(entry,false),'primary'));
    else actions.append(button('编辑资料',()=>openEditor(entry)),
      button('移入回收站',()=>changeTrash(entry,true),'quiet danger'));
    heading.append(node('h2',entry.title),actions);
    const uploaded = node('p',entry.topic ? entry.topic+' · 上传于 ' : '上传于 ','study-muted');
    uploaded.append(time(entry.uploaded_at));
    detail.append(heading,uploaded);
    if (entry.tags) detail.append(node('p',entry.tags,'study-muted'));
    if (entry.summary) detail.append(node('p',entry.summary,'study-description'));
    if (entry.source) detail.append(node('p','出处 '+entry.source,'study-description'));

    const attachments = node('section');
    const fileHeading = node('div','','study-detail-heading');
    fileHeading.append(node('h3','附件'));
    if (!entry.deleted_at) fileHeading.append(button('添加附件',()=>openUpload(entry),'quiet'));
    attachments.append(fileHeading);
    for (const attachment of entry.attachments) {
      const [current,...previous] = attachment.versions;
      const {row,actions:fileActions} = fileRow(current,'v'+current.version);
      if (!entry.deleted_at) fileActions.append(button('上传新版',()=>openUpload(entry,attachment),'quiet'));
      attachments.append(row);
      if (previous.length) {
        const history = node('details');
        history.append(node('summary','历史版本（'+previous.length+'）'));
        for (const version of previous) {
          const item = fileRow(version,'v'+version.version);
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
    detail.append(attachments);
    if (entry.visits.length) {
      const references = node('section');
      const related = node('ul');
      for (const id of entry.visits) {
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
  async function reload() {
    const result = await api('');
    entries = result.entries;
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
    editorForm.querySelector('.error').textContent = '';
    $('studyEditorTitle').textContent = entry ? '编辑资料' : '添加资料';
    $('studyNewFiles').hidden = Boolean(entry);
    editorForm.elements.files.required = !entry;
    for (const key of ['title','topic','summary','tags','source']) editorForm.elements[key].value = entry?.[key] || '';
    if (!entry && topic && !trash) editorForm.elements.topic.value = topic;
    const topics = [...new Set(entries.filter(item=>!item.deleted_at).map(item=>item.topic).filter(Boolean))];
    $('studyTopicSuggestions').replaceChildren(...topics.map(value=>new Option(value)));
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
  function updateVisitCount() {
    const count = $('studyVisitOptions').querySelectorAll('input:checked').length;
    $('studyVisitCount').textContent = count ? '（'+count+' 条）' : '';
  }
  $('studyVisitOptions').onchange = updateVisitCount;
  $('studyVisitSearch').oninput = () => {
    const matches = window.gallerySearchMatcher($('studyVisitSearch').value);
    for (const label of $('studyVisitOptions').querySelectorAll('label')) label.hidden=Boolean(matches && !matches(label.textContent));
  };
  function openUpload(entry,attachment=null) {
    uploadEntry = entry;
    uploadTarget = attachment;
    uploadForm.reset();
    uploadForm.querySelector('.error').textContent = '';
    $('studyUploadTitle').textContent = attachment ? '上传新版 · '+attachment.versions[0].name : '添加附件';
    uploadForm.elements.files.multiple = !attachment;
    uploadForm.elements.files.accept = attachment ? attachment.versions[0].extension : accept;
    $('studyUpload').showModal();
  }
  function showSavedEntry() {
    topic = '';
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
  async function encodeFiles(files) {
    const list = [...files];
    if (list.length>20 || list.reduce((size,file)=>size+file.size,0)>100*1024*1024) {
      throw Error('单次最多上传 20 个附件，总大小不能超过 100 MB');
    }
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
      if (form!==uploadForm) showSavedEntry();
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
    if (deleted && !confirm('把「'+entry.title+'」移入回收站？附件和参观关联可一并恢复。')) return;
    try {
      await api(deleted ? 'trash' : 'restore',{id:entry.id});
      await reload();
    } catch (failure) { $('studyError').textContent=failure.message; }
  }
  function renderLinkOptions() {
    const matcher = window.gallerySearchMatcher($('studyLinkSearch').value);
    const options = $('studyLinkOptions');
    options.replaceChildren(...entries.filter(entry=>!entry.deleted_at && !entry.visits.includes(visitId) && matchesEntry(entry,matcher))
      .map(entry=>{
        const label = node('label');
        const input = node('input');
        input.type = 'radio';
        input.name = 'entry';
        input.value = entry.id;
        input.required = true;
        label.append(input,entry.title+(entry.topic ? ' · '+entry.topic : ''));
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
  $('studyPdf').onclose = () => $('studyPdfFrame').removeAttribute('src');
  $('studyAdd').onclick = () => openEditor();
  $('studyTrash').onclick = () => { trash = !trash; topic = ''; render(); };
  $('studyType').onchange = render;
  window.bindGallerySearch($('studyFilters'),$('studySearch'),render);
  reload().catch(error=>{
    $('studyCount').textContent = '';
    $('studyError').textContent = error.message;
  });
})();
