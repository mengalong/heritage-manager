(() => {
  const $ = id => document.getElementById(id);
  const elem = (tag,value='',className='') => {
    const node = document.createElement(tag);
    node.textContent = value;
    if (className) node.className = className;
    return node;
  };
  const button = (label,action,className='') => {
    const node = elem('button',label,className);
    node.type = 'button';
    node.onclick = action;
    return node;
  };
  const url = (name,query={}) => '/api/visits/' + name + '?' + new URLSearchParams(query);
  async function api(name,data,query={}) {
    const options = data === undefined ? {} : {
      method:'POST',headers:{'Content-Type':'application/json','X-Heritage-Token':window.heritageToken},
      body:JSON.stringify(data),
    };
    const response = await fetch(url(name,query),options);
    const value = await response.json();
    if (!response.ok) throw Error(value.error || response.statusText);
    return value;
  }
  let current, source, editingVisit;
  let route = 0, importTimer;
  const visitName = visit => [visit.venue,visit.exhibition].filter(Boolean).join(' · ');
  const today = () => new Date().toLocaleDateString('sv-SE');
  const pageError = error => { $('pageError').textContent = error.message; };
  const pathVisit = () => new URLSearchParams(location.search).get('visit');

  function navigate(id='') {
    history.pushState(null,'',id ? '/visits?visit=' + encodeURIComponent(id) : '/visits');
    openRoute();
  }

  async function openRoute() {
    const version = ++route;
    const id = pathVisit();
    clearTimeout(importTimer);
    $('pageError').textContent = '';
    $('visitHome').hidden = Boolean(id);
    $('visitDetail').hidden = !id;
    $('showVisits').setAttribute('aria-pressed',String(!id));
    current = null;
    try {
      if (!id) {
        const rows = await api('list');
        if (version !== route) return;
        const list = $('visitList');
        list.replaceChildren(...rows.map(visit => {
          const card = button('',() => navigate(visit.id),'visit-card');
          card.append(elem('strong',visitName(visit)),elem('span',visit.date),
            elem('small',visit.photo_count+' 张照片 · '+visit.artifact_count+' 件文物 · '+visit.pending_count+' 张待整理'));
          return card;
        }));
        if (!rows.length) list.append(elem('p','创建第一条参观记录后，即可导入你选好的照片。','empty'));
        return;
      }
      $('detailTitle').textContent = '加载参观记录…';
      for (const target of ['detailMeta','visitNotes','importJobs','visitContent']) $(target).replaceChildren();
      const data = await api('detail',undefined,{id});
      if (version !== route) return;
      showDetail(data);
      refreshJobs();
    } catch (error) { if (version === route) pageError(error); }
  }

  function showDetail(data) {
    current = data;
    $('detailTitle').textContent = visitName(data.visit);
    $('detailMeta').textContent = data.visit.date + ' · ' + data.photos.length + ' 张照片';
    $('visitNotes').textContent = data.visit.notes;
    renderDetail();
  }

  function photoCard(photo) {
    const card = elem('figure','','photo-card');
    const image = document.createElement('img');
    image.src = url('photo',{id:photo.id,thumb:1});
    image.loading = 'lazy';
    image.alt = photo.name || photo.original;
    card.append(image,elem('div',(photo.name || photo.original) + (photo.captured ? ' · ' + photo.captured.slice(11,16) : '')));
    return card;
  }

  function renderDetail() {
    const container = $('visitContent');
    container.replaceChildren();
    if (!current.photos.length) {
      container.append(elem('p','选择「导入照片」，从本机目录复制原图到资料库。','empty'));
      return;
    }
    const grid = elem('div','','photo-grid');
    grid.append(...current.photos.map(photoCard));
    container.append(grid);
  }

  function openVisitEditor(visit=null) {
    editingVisit = visit?.id;
    $('visitEditorTitle').textContent = visit ? '编辑参观' : '新建参观';
    const fields = $('visitForm').elements;
    for (const key of ['venue','date','exhibition','notes']) fields[key].value = visit?.[key] ?? (key === 'date' ? today() : '');
    $('visitFormError').textContent = '';
    $('visitEditor').showModal();
  }

  $('showVisits').onclick = () => navigate();
  $('newVisit').onclick = () => openVisitEditor();
  $('editVisit').onclick = () => { if (current) openVisitEditor(current.visit); };
  $('visitForm').onsubmit = async event => {
    event.preventDefault();
    const submit = event.submitter;
    if (submit) submit.disabled = true;
    try {
      const data = Object.fromEntries(new FormData(event.target));
      const saved = await api('save-visit',{...data,id:editingVisit});
      $('visitEditor').close();
      navigate(saved.id);
    } catch (error) { $('visitFormError').textContent = error.message; }
    finally { if (submit) submit.disabled = false; }
  };
  for (const control of document.querySelectorAll('[data-close]')) {
    control.onclick = () => $(control.dataset.close).close();
  }
  $('pickFolder').onclick = async () => {
    if (!current) return;
    const id = current.visit.id;
    $('pickFolder').disabled = true;
    $('pageError').textContent = '请在 macOS 选取窗口中选择照片目录。';
    try {
      const result = await api('choose',{});
      if (id !== current?.visit.id) return;
      $('pageError').textContent = '';
      if (result.cancelled) return;
      source = {...result,files:result.files.map(file => ({...file,selected:!file.error}))};
      $('importSource').textContent = source.directory;
      $('trashSources').checked = false;
      $('importError').textContent = '';
      renderSource();
      $('importDialog').showModal();
    } catch (error) { pageError(error); }
    finally { $('pickFolder').disabled = false; }
  };

  function sourceCount() {
    const selected = source.files.filter(file => file.selected).length;
    $('selectionCount').textContent = '已选 '+selected+' / '+source.files.length+' 张';
    $('startImport').disabled = !selected;
    return selected;
  }

  function renderSource() {
    const list = $('sourceFiles'), scroll = list.scrollTop;
    list.replaceChildren(...source.files.map((file,index) => {
      const row = elem('li','','source-row');
      const preview = document.createElement('img');
      preview.loading = 'lazy';
      preview.alt = file.name;
      if (!file.error) preview.src = url('source-photo',{token:source.token,index:file.id});
      const label = document.createElement('label');
      const check = document.createElement('input');
      check.type = 'checkbox';
      check.checked = file.selected;
      check.disabled = Boolean(file.error);
      check.onchange = () => { file.selected=check.checked;sourceCount(); };
      const note = elem('span',file.name);
      note.append(elem('small',file.error || [file.captured?.replace('T',' '),file.time_source].filter(Boolean).join(' · ')));
      label.append(check,note);
      const actions = elem('div','','actions');
      for (const [offset,name] of [[-1,'上移'],[1,'下移']]) {
        const control = button(name,() => {
          [source.files[index],source.files[index+offset]]=[source.files[index+offset],source.files[index]];
          renderSource();
          list.children[index+offset].querySelector('button:not(:disabled)')?.focus();
        });
        control.disabled = !source.files[index+offset];
        control.setAttribute('aria-label',name+' '+file.name);
        actions.append(control);
      }
      row.append(preview,label,actions);
      return row;
    }));
    if (!source.files.length) list.append(elem('li','目录里没有可导入的照片。','empty'));
    list.scrollTop = scroll;
    sourceCount();
  }

  $('selectAllSource').onclick = () => { source.files.forEach(file => {file.selected=!file.error;});renderSource(); };
  $('clearSource').onclick = () => { source.files.forEach(file => {file.selected=false;});renderSource(); };
  $('startImport').onclick = async () => {
    const trash = $('trashSources').checked, count=sourceCount();
    if (trash && !confirm('复制并核验 '+count+' 张照片后，将成功入库的源文件移入废纸篓？\n'+source.directory)) return;
    $('startImport').disabled = true;
    try {
      await api('import',{visit:current.visit.id,token:source.token,trash,
        files:source.files.filter(file => file.selected).map(file => file.id)});
      $('importDialog').close();
      refreshJobs();
    } catch (error) { $('importError').textContent=error.message; }
    finally { sourceCount(); }
  };

  async function refreshJobs() {
    clearTimeout(importTimer);
    if (!current) return;
    const id = current.visit.id;
    try {
      const jobs = await api('imports',undefined,{id});
      if (id !== current?.visit.id) return;
      const active = jobs.some(job => ['queued','running'].includes(job.state));
      const section = $('importJobs');
      const opened = new Set([...section.querySelectorAll('details[open]')].map(node => node.dataset.job));
      section.replaceChildren(...jobs.map(job => {
        const done = job.files.filter(file => file.state !== 'pending').length;
        const failed = job.files.filter(file => file.state === 'failed').length;
        const reused = job.files.filter(file => file.state === 'reused').length;
        const trashFailed = job.files.filter(file => file.trash.startsWith('回收失败')).length;
        const box = elem('details','','box import-job');
        box.dataset.job = job.id;
        box.open = opened.has(job.id) || ['running','queued'].includes(job.state);
        const label = job.state==='interrupted' ? '导入已中断' : job.state==='done' ? '导入已结束' : '正在导入';
        box.append(elem('summary',label+' · '+done+' / '+job.files.length+' 张 · 复用 '+reused+' · 失败 '+failed+' · 回收失败 '+trashFailed));
        const progress = document.createElement('progress');
        progress.max = job.files.length;
        progress.value = done;
        progress.setAttribute('aria-label','本批照片导入进度');
        box.append(progress,elem('p',job.source,'muted'));
        if (job.error) box.append(elem('p',job.error,'error'));
        if (job.state==='interrupted' || failed && job.state==='done') {
          box.append(button('继续或重试失败项',async () => {
            if (job.trash && !confirm('继续入库后，将按本批设置把成功校验的源文件移入废纸篓。')) return;
            try { await api('resume',{job:job.id});refreshJobs(); } catch (error) { pageError(error); }
          }));
        }
        const detail = elem('ul');
        for (const row of job.files) {
          if (row.error || row.trash) detail.append(elem('li',[row.name,row.error,row.trash==='pending'?'回收状态待核对':row.trash].filter(Boolean).join(' · ')));
        }
        if (detail.children.length) box.append(detail);
        return box;
      }));
      const data = await api('detail',undefined,{id});
      if (id !== current?.visit.id) return;
      if (data.photos.length !== current.photos.length) showDetail(data);
      if (active) importTimer=setTimeout(refreshJobs,1000);
    } catch (error) { pageError(error); }
  }

  window.addEventListener('popstate',openRoute);
  openRoute();
})();
