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
  let current, source, editingVisit, catalogData;
  const visitFeatures = {localAnalysis:false,descriptionResearch:false};
  for (const id of ['analyseVisit','analysisStatus','importAnalysisOption']) $(id).hidden=!visitFeatures.localAnalysis;
  let galleryMode = 'objects', galleryBusy = false;
  const thumbnailSizes={compact:'紧凑',standard:'标准',large:'较大'};
  const thumbnailPreference='heritage-visit-thumbnail-size';
  let thumbnailSize='standard';
  try {
    const saved=localStorage.getItem(thumbnailPreference);
    if (Object.hasOwn(thumbnailSizes,saved)) thumbnailSize=saved;
  } catch {}
  const checkedGroups = new Set();
  let route = 0, importTimer;
  const visitName = visit => [visit.venue,visit.exhibition].filter(Boolean).join(' · ');
  const today = () => new Date().toLocaleDateString('sv-SE');
  const pageError = error => { $('pageError').textContent = error.message; };
  const pathVisit = () => new URLSearchParams(location.search).get('visit');
  const siteHeader=document.querySelector('.site-header');
  const visitHeading=$('detailTitle').closest('.heading');
  const headerSize=new ResizeObserver(()=>{
    const height=siteHeader.offsetHeight;
    document.documentElement.style.setProperty('--visit-site-height',height+'px');
    document.documentElement.style.setProperty('--visit-sticky-height',height+visitHeading.offsetHeight+'px');
  });
  headerSize.observe(siteHeader);
  headerSize.observe(visitHeading);

  function navigate(id='') {
    history.pushState(null,'',id ? '/visits?visit=' + encodeURIComponent(id) : '/visits');
    openRoute();
  }
  function openLibrary() {
    if (!$('visitLibrary').hidden) {
      if (!$('libraryBack').hidden) $('libraryBack').click();
      return;
    }
    history.pushState(null,'','/visits?library=1');
    openRoute();
  }

  async function openRoute() {
    const version = ++route;
    const params = new URLSearchParams(location.search);
    const id = params.get('visit');
    const library = !id && params.has('library');
    clearTimeout(importTimer);
    $('pageError').textContent = '';
    $('galleryStatus').textContent = '';
    checkedGroups.clear();
    $('visitHome').hidden = Boolean(id || library);
    $('visitDetail').hidden = !id;
    $('visitLibrary').hidden = !library;
    $('showVisits').setAttribute('aria-pressed',String(!library));
    $('showVisitLibrary').setAttribute('aria-pressed',String(library));
    current = null;
    try {
      if (library) {
        await showLibrary(params,version);
        return;
      }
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
      for (const target of ['detailMeta','visitNotes','importJobs','doubaoJobs','visitContent']) $(target).replaceChildren();
      const [data,catalog] = await Promise.all([api('detail',undefined,{id}),api('catalog')]);
      if (version !== route) return;
      catalogData = catalog;
      showDetail(data);
      window.scrollTo(0,0);
      refreshJobs();
    } catch (error) { if (version === route) pageError(error); }
  }

  function showDetail(data) {
    current = data;
    $('detailTitle').textContent = visitName(data.visit);
    $('detailMeta').textContent = data.visit.date + ' · ' + data.photos.length + ' 张照片';
    $('visitNotes').textContent = data.visit.notes;
    showAnalysisStatus();
    renderDoubaoJobs();
    renderDetail();
    if($('doubaoDialog').open && !$('doubaoSelection').hidden)renderDoubaoSelection();
  }

  function inheritedPhotoName(photo,context) {
    if (photo.artifacts.length===1) {
      const artifacts=context.artifacts || catalogData.items;
      return artifacts.find(item=>item.id===photo.artifacts[0])?.name;
    }
    if (!photo.artifacts.length) {
      return context.draft?.groups.find(group=>group.photos.includes(photo.id))?.name || photo.meta.scene?.name;
    }
  }

  function sceneOf(photo,context) {
    if (photo.meta.scene && !photo.artifacts.length
        && !context.draft?.groups.some(group=>group.photos.includes(photo.id))) return photo.meta.scene;
  }

  function sceneGroups(photos) {
    const byName=new Map();
    for (const photo of orderedPhotos(photos)) {
      const scene=photo.meta.scene;
      if (!scene) continue;
      const key=JSON.stringify([scene.category,scene.name]);
      if (!byName.has(key)) byName.set(key,{...scene,photos:[]});
      byName.get(key).photos.push(photo);
    }
    return [...byName.values()];
  }

  function photoDisplayName(photo,context,groupName) {
    return photo.name || groupName || inheritedPhotoName(photo,context) || photo.original;
  }

  function photoCard(photo,context=current,artifact=null,groupName=artifact?.name) {
    const card = elem('figure','','photo-card');
    const image = document.createElement('img');
    image.src = url('photo',{id:photo.id,thumb:1});
    image.loading = 'lazy';
    image.alt = '';
    const open = button('',() => showViewer(photo,context,artifact),'photo-card-open');
    open.append(image,elem('div',photoDisplayName(photo,context,groupName)));
    card.append(open);
    return card;
  }

  function renderDetail() {
    const container = $('visitContent');
    const previous=container.querySelector('.visit-layout');
    const sameMode=previous?.dataset.mode===galleryMode;
    const directoryScroll=sameMode ? previous.querySelector('.visit-jumps').scrollTop : 0;
    container.replaceChildren();
    if (!current.photos.length) {
      container.append(elem('p','选择「导入照片」，从本机目录复制原图到资料库。','empty'));
      return;
    }
    const layout = elem('div','','visit-layout');
    layout.dataset.mode=galleryMode;
    const sidebar = elem('aside','','box visit-directory');
    const content = elem('div','','visit-gallery');
    content.dataset.thumbnailSize=thumbnailSize;
    content.setAttribute('role','region');
    content.setAttribute('aria-label','参观图册');
    for (const [mode,label] of [['objects','按文物'],['photos','按拍摄顺序'],['history','按历史时期']]) {
      const control = button(label,() => {
        if (galleryMode===mode) return;
        const scrolled=window.scrollY>0;
        galleryMode=mode;
        renderDetail();
        if (scrolled) container.querySelector('.visit-layout').scrollIntoView({block:'start'});
        container.querySelector('.view-mode[aria-pressed=true]').focus({preventScroll:true});
      },'view-mode');
      control.setAttribute('aria-pressed',String(galleryMode===mode));
      sidebar.append(control);
    }
    const thumbnailPicker=elem('label','缩略图尺寸','visit-thumbnail-picker');
    const sizes=document.createElement('select');
    sizes.replaceChildren(...Object.entries(thumbnailSizes).map(([size,label])=>new Option(label,size)));
    sizes.value=thumbnailSize;
    sizes.onchange=()=>{
      const top=parseFloat(getComputedStyle(document.documentElement).scrollPaddingTop) || 0;
      const visible=window.scrollY>0 && [...content.querySelectorAll('.photo-card')].find(card=>{
        const bounds=card.getBoundingClientRect();
        return bounds.bottom>top && bounds.top<innerHeight;
      });
      const before=visible ? visible.getBoundingClientRect().top : 0;
      thumbnailSize=sizes.value;
      content.dataset.thumbnailSize=thumbnailSize;
      if (visible) window.scrollBy(0,visible.getBoundingClientRect().top-before);
      try { localStorage.setItem(thumbnailPreference,thumbnailSize); } catch {}
    };
    thumbnailPicker.append(sizes);
    sidebar.append(thumbnailPicker);
    const jumps = elem('nav','','visit-jumps');
    jumps.setAttribute('aria-label','跳到图册分组');
    function jumpTo(label, section) {
      const jump=button(label,()=>{
        jumps.querySelector('[aria-current]')?.removeAttribute('aria-current');
        jump.setAttribute('aria-current','location');
        section.scrollIntoView({block:'start'});
      });
      return jump;
    }
    if (galleryMode==='photos') {
      const groups = [];
      for (const photo of orderedPhotos(current.photos)) {
        const label = photo.captured ? photo.captured.slice(0,13).replace('T',' · ')+'时' : '按导入顺序';
        if (groups.at(-1)?.[0]!==label) groups.push([label,[]]);
        groups.at(-1)[1].push(photo);
      }
      for (const [label,photos] of groups) {
        const section = elem('section','','gallery-section');
        section.append(elem('h2',label),photoGrid(photos,current));
        jumps.append(jumpTo(label,section));
        content.append(section);
      }
    } else {
      const groups=visitGroups();
      const grouped=new Set(groups.flatMap(group=>group.photos.map(photo=>photo.id)));
      const loose=current.photos.filter(photo=>!grouped.has(photo.id));
      const scenes=sceneGroups(loose).map(scene=>({scene,title:scene.name,photos:scene.photos,fields:scene.era || {}}));
      const displayed=galleryMode==='history' ? sortVisitGroups([...groups,...scenes]) : sortVisitGroups(groups);
      if (groups.some(group=>group.draft?.name)) content.append(batchConfirmControls());
      let previous, section;
      for (const group of displayed) {
        const card=group.scene ? sceneGroupCard(group.scene) : visitGroupCard(group);
        if (galleryMode==='history') {
          const period=group.fields.period || eraLabel(group.fields) || '年代待考';
          const label=[group.fields.scheme,period].filter(Boolean).join(' · ');
          if (label!==previous) {
            previous=label;
            section=elem('section','','gallery-section');
            section.append(elem('h2',label));
            content.append(section);
            jumps.append(jumpTo(label,section));
          }
          section.append(card);
        } else {
          const jump=jumpTo(group.title,card);
          if (group.draft) jump.append(elem('small','待确认','status-chip'));
          content.append(card);
          jumps.append(jump);
        }
      }
      if (galleryMode!=='history') {
        for (const {scene} of sortVisitGroups(scenes)) {
          const section=sceneGroupCard(scene);
          jumps.append(jumpTo(scene.name,section));
          content.append(section);
        }
      }
      const uncategorized=loose.filter(photo=>!photo.meta.scene);
      for (const [label,photos] of [['参观现场',uncategorized.filter(photo=>photo.role==='环境照')],
        ['未分组照片',uncategorized.filter(photo=>photo.role!=='环境照')]]) {
        if (!photos.length) continue;
        const section = elem('section','','gallery-section');
        section.append(elem('h2',label),photoGrid(photos,current));
        jumps.append(jumpTo(label,section));
        content.append(section);
      }
    }
    sidebar.append(jumps);
    layout.append(sidebar,content);
    container.append(layout);
    jumps.scrollTop=directoryScroll;
    syncBatchControls();
  }

  function draftFields(group) {
    return {...current.suggested_eras?.[group.id],...group.fields};
  }

  function sceneGroupCard(scene) {
    const section=elem('section','','box gallery-section scene-group');
    section.append(elem('h3',scene.name));
    const labels=[scene.category===scene.name?'':scene.category,eraLabel(scene.era || {})].filter(Boolean);
    if(labels.length)section.append(elem('p',labels.join(' · '),'muted'));
    section.append(photoGrid(scene.photos,current,null,scene.name));
    return section;
  }

  function visitGroups() {
    const byId=new Map(current.photos.map(photo=>[photo.id,photo]));
    const confirmed=new Map();
    for (const photo of current.photos) for (const id of photo.artifacts) {
      if (!confirmed.has(id)) confirmed.set(id,[]);
      confirmed.get(id).push(photo);
    }
    return [
      ...current.draft.groups.map(draft=>({draft,fields:draftFields(draft),title:draft.name || '未命名分组',
        photos:draft.photos.map(id=>byId.get(id)).filter(Boolean)})),
      ...current.artifacts.map(artifact=>({artifact,fields:artifact,title:artifact.name,photos:confirmed.get(artifact.id) || []})),
    ].filter(group=>group.photos.length);
  }

  function sortVisitGroups(groups) {
    return groups.map(group=>{
      const {fields,photos}=group;
      const year=Number(fields.start || fields.end) || catalogData.period_years?.[fields.period] || Infinity;
      const phase=['早期','中期','晚期'].indexOf(fields.phase?.replace(fields.period || '', ''));
      const captured=Math.min(...photos.map(photo=>Date.parse(photo.captured) || Infinity));
      const position=Math.min(...photos.map(photo=>photo.position));
      return {...group,year,phase:phase<0 ? 3 : phase,captured,position};
    }).sort((a,b)=>(a.year-b.year) || (a.year!==Infinity && a.phase-b.phase) ||
      (a.captured-b.captured) || (a.position-b.position));
  }

  function eraLabel(fields) {
    if (fields.period) return [fields.period,fields.phase].filter(Boolean).join(' · ');
    if (fields.era_raw) return fields.era_raw;
    return [...new Set([fields.start,fields.end].filter(Boolean))].map(value=>Number(value)<0
      ? '公元前'+Math.abs(Number(value))+'年' : value+'年').join('至');
  }

  function visitGroupCard(group) {
    const {artifact,draft,fields,title,photos}=group;
    const card=elem('article','','box visit-group '+(artifact?'artifact-block':'suggested-group'));
    const header=elem('div','','heading visit-group-header');
    const heading=elem('div');
    const actions=elem('div','','actions visit-group-actions');
    actions.setAttribute('role','group');
    actions.setAttribute('aria-label','文物操作');
    const era=eraLabel(fields);
    const meta=elem('div','','group-meta muted');
    heading.append(elem('h3',title),meta);
    meta.append(elem('span',[era,photos.length+' 张'].filter(Boolean).join(' · ')));
    if (draft) meta.append(elem('span','待确认','status-chip'));
    const updated=(artifact || draft).updated_at;
    if (updated) {
      const date=new Date(updated);
      const confirmed=artifact?.confirmed_at===updated;
      const time=elem('time',(confirmed ? '确认于 ' : '更新于 ')+date.toLocaleString('sv-SE').slice(0,16));
      time.dateTime=updated;
      meta.append(time);
    }
    actions.append(button('编辑分组',()=>openReview((draft ? 'draft:' : 'artifact:')+(artifact || draft).id)));
    if (draft) {
      if (visitFeatures.descriptionResearch && draft.name) {
        const research=current.research?.[draft.id];
        if (research?.state==='pending') meta.append(elem('span','正在查找资料'));
        const count=research?.results.length || 0;
        actions.append(button(count ? '候选资料（'+count+'）' : '查找资料',
          ()=>openDescriptionResearch(draftFields(draft),{draft})));
      }
      const confirmButton=button('确认分组',()=>confirmVisitGroups([draft.id]),'primary');
      confirmButton.disabled=!draft.name;
      if (draft.name) {
        const check=document.createElement('input');
        check.type='checkbox';
        check.dataset.confirmGroup=draft.id;
        check.setAttribute('aria-label','选择「'+title+'」参与批量确认');
        check.onchange=()=>{
          if (check.checked) checkedGroups.add(draft.id);
          else checkedGroups.delete(draft.id);
          syncBatchControls();
        };
        actions.append(check);
      } else confirmButton.title='请先填写分组名称';
      actions.append(confirmButton,button('编辑档案',()=>openDraftEditor(draft)),button('展示设置',openPinned));
    } else {
      actions.append(...archiveActions(artifact,current));
    }
    header.append(heading,actions);
    card.append(header,photoGrid(photos,current,artifact || null,artifact?.name || draft?.name),
      archivePanel(fields,current,{compact:true,draft}));
    return card;
  }

  function batchConfirmControls() {
    const row=elem('div','','actions batch-confirm');
    const label=elem('label','','checkbox');
    const all=document.createElement('input');
    all.type='checkbox';
    all.id='selectConfirmGroups';
    all.onchange=()=>{
      checkedGroups.clear();
      if (all.checked) for (const check of $('visitContent').querySelectorAll('[data-confirm-group]')) {
        checkedGroups.add(check.dataset.confirmGroup);
      }
      syncBatchControls();
    };
    label.append(all,document.createTextNode('全选待确认分组'));
    const confirmButton=button('批量确认',()=>confirmVisitGroups([...checkedGroups]),'primary');
    confirmButton.id='batchConfirmGroups';
    row.append(label,confirmButton);
    return row;
  }

  function syncBatchControls() {
    const all=$('selectConfirmGroups');
    if (!all) return;
    const checks=[...$('visitContent').querySelectorAll('[data-confirm-group]')];
    const ids=new Set(checks.map(check=>check.dataset.confirmGroup));
    for (const id of checkedGroups) if (!ids.has(id)) checkedGroups.delete(id);
    for (const check of checks) check.checked=checkedGroups.has(check.dataset.confirmGroup);
    all.checked=checkedGroups.size===checks.length;
    all.indeterminate=checkedGroups.size>0 && !all.checked;
    const control=$('batchConfirmGroups');
    control.disabled=!checkedGroups.size;
    control.textContent=checkedGroups.size ? '批量确认（'+checkedGroups.size+'）' : '批量确认';
  }

  async function confirmVisitGroups(ids) {
    if (galleryBusy || !ids.length) return;
    galleryBusy=true;
    $('visitContent').inert=true;
    $('galleryStatus').textContent='';
    showAnalysisStatus();
    const id=current.visit.id;
    try {
      const data=await api('confirm-groups',{visit:id,revision:current.draft.revision,ids});
      if (current?.visit.id!==id) return;
      for (const gid of ids) checkedGroups.delete(gid);
      showDetail(data);
      $('galleryStatus').textContent='已确认 '+ids.length+' 组。';
      catalogData=await api('catalog').catch(()=>catalogData);
    } catch (error) {
      if (current?.visit.id===id) $('galleryStatus').textContent=error.message;
    } finally {
      galleryBusy=false;
      $('visitContent').inert=false;
      if (current) showAnalysisStatus();
    }
  }

  function orderedPhotos(photos) {
    const timed = photos.filter(photo=>photo.captured).sort((a,b)=>a.captured.localeCompare(b.captured));
    let index = 0;
    return photos.map(photo=>photo.captured ? timed[index++] : photo);
  }

  function photoGrid(photos,context,artifact=null,groupName=artifact?.name) {
    const grid = elem('div','','photo-grid');
    grid.append(...photos.map(photo=>photoCard(photo,context,artifact,groupName)));
    return grid;
  }

  function facts(entries,style='facts') {
    const dl = elem('dl','',style);
    for (const [key,value,style=''] of entries) if (value) {
      const pair = elem('div','',style);
      const detail=elem('dd');
      detail.append(value);
      pair.append(elem('dt',key),detail);
      dl.append(pair);
    }
    return dl;
  }

  function referenceLink(value,label=value) {
    try {
      const address=new URL(value);
      if(!['http:','https:'].includes(address.protocol) || address.username || address.password)return;
      const link=elem('a',label);
      link.href=address.href;
      link.target='_blank';
      link.rel='noopener noreferrer';
      return link;
    } catch {}
  }

  function sourceList(sources) {
    const list=elem('ul','','archive-sources');
    const labels=new Map(catalogData.fields);
    for (const {title,url,fields,fieldLabels} of sources) {
      const item=elem('li');
      const link=referenceLink(url,title || url);
      if (link && !title) link.textContent=link.hostname;
      item.append(link || title || url);
      const names=new Set([...(fields || []).map(key=>labels.get(key)).filter(Boolean),...(fieldLabels || [])]);
      const context=[title && link?.hostname,[...names].join('、') || '通用参考'].filter(Boolean);
      item.append(elem('small',context.join(' · '),'muted'));
      list.append(item);
    }
    return list;
  }

  function archiveReferences(artifact) {
    const sources=(artifact.sources || []).map(source=>({...source}));
    const urls=new Map(sources.filter(source=>source.url).map(source=>[source.url,source]));
    const parts=(artifact.notes || '').split(/(\r?\n[ \t]*\r?\n)/);
    for (let index=0;index<parts.length;index+=2) {
      const [heading,...lines]=parts[index].trim().split(/\r?\n/);
      if (heading!=='资料出处' || !lines.length) continue;
      const references=lines.map(line=>{
        const segments=line.split(' · ').map(part=>part.trim());
        const position=segments.findIndex(part=>/^https?:\/\/\S+$/i.test(part));
        if (position<0) return null;
        const url=segments[position];
        const title=segments.slice(0,position).join(' · ');
        const fieldLabels=segments.slice(position+1).join(' · ').split('、').filter(Boolean);
        return {url,title,fieldLabels};
      });
      if (references.some(source=>!source)) continue;
      for (const source of references) {
        const existing=urls.get(source.url);
        if (existing) {
          existing.title ||= source.title;
          existing.fieldLabels=[...(existing.fieldLabels || []),...source.fieldLabels];
        } else {
          urls.set(source.url,source);
          sources.push(source);
        }
      }
      parts[index]='';
      if (index>0) parts[index-1]='';
      else if (parts.length>1) parts[1]='';
    }
    return {sources,notes:parts.join('').trim()};
  }

  function longArchiveField(artifact,key) {
    const raw=String(artifact[key]);
    return ['context','provenance'].includes(key) || raw.length>52 || raw.includes('\n');
  }

  function archiveFacts(artifact,fields) {
    const short=[],long=[];
    for (const [key,label] of fields) {
      const value=archiveValue(artifact,key) || elem('span','未填写','muted');
      if (longArchiveField(artifact,key)) {
        long.push([label,value,'archive-fact-wide']);
      } else {
        short.push([label,value]);
      }
    }
    return facts([...short,...long],'archive-facts');
  }

  const archiveTopics = [
    ['年代与分期',['period','phase','start','end','era_raw','scheme']],
    ['器物与工艺',['type','kind','object_status','original_ref','material','dimensions','maker','technique','original_function']],
    ['出土与考古',['site','discovered','culture','arch_type']],
    ['馆藏与保存',['collection','catalog','condition']],
  ];

  function appendArchiveTopics(body,artifact,fields) {
    const remaining=new Map(fields);
    for (const [title,keys] of archiveTopics) {
      const entries=[];
      for (const key of keys) {
        if (!remaining.has(key)) continue;
        entries.push([key,remaining.get(key)]);
        remaining.delete(key);
      }
      if (!entries.length) continue;
      const section=elem('section','','archive-topic');
      section.append(elem('h4',title),archiveFacts(artifact,entries));
      body.append(section);
    }
    if (remaining.size) body.append(archiveFacts(artifact,[...remaining]));
  }

  function archiveActions(artifact,context) {
    return [button('编辑档案',()=>openArtifactEditor(artifact),'edit-archive'),
      button('加入图鉴项目',()=>openTransfer(artifact,context)),button('展示设置',openPinned)];
  }

  function archiveOverview(artifact,pinned,style='archive-overview') {
    const selected=new Set(pinned.map(([key])=>key));
    const range=selected.has('start') && selected.has('end');
    const entries=pinned.flatMap(([key,label])=>{
      if (range && key==='end') return [];
      if (range && key==='start') {
        const start=Number(artifact.start),end=Number(artifact.end);
        const dates=start===end ? archiveValue(artifact,'start') : (start<0)===(end<0)
          ? (start<0?'公元前':'公元')+Math.abs(start)+'—'+Math.abs(end)+'年'
          : archiveValue(artifact,'start')+'至公元'+end+'年';
        return [['年代',dates]];
      }
      return [[label,archiveValue(artifact,key)]];
    });
    return facts(entries.slice(0,5),style);
  }

  function archivePanel(artifact,context,{compact=false,draft=null,overview=true}={}) {
    const panel = elem('section','','archive-panel');
    const basics = elem('section','','archive-section');
    const heading = elem('div','','heading');
    heading.append(elem('h3','基本资料'));
    if (!compact) {
      const tools = elem('div','','actions');
      tools.append(...archiveActions(artifact,context));
      heading.append(tools);
    }
    const inscriptionKeys=['inscription','inscription_reading'];
    const {sources,notes}=archiveReferences(artifact);
    const fields = catalogData.fields.filter(([key])=>
      (artifact[key] || (compact && ['culture','arch_type'].includes(key))) &&
      !['name','description','notes',...inscriptionKeys].includes(key));
    const pinned=fields.filter(([key])=>artifact[key] && catalogData.pinned.includes(key));
    const basicBody=elem('div','','archive-section-body');
    const supplements=[];
    if (compact) {
      const factsForTopics=fields.filter(([key,label])=>{
        if (['context','provenance'].includes(key) || (key==='condition' && longArchiveField(artifact,key))) {
          supplements.push([key,label]);
          return false;
        }
        return true;
      });
      appendArchiveTopics(basicBody,artifact,factsForTopics);
      if (!factsForTopics.length) basicBody.append(elem('p','暂无已填写的基本资料。','muted'));
    } else {
      basicBody.append(pinned.length ? archiveFacts(artifact,pinned) : elem('p','暂无常显属性。','muted'));
      const extra=fields.filter(([key])=>!catalogData.pinned.includes(key));
      const more=elem('details');
      more.append(elem('summary',extra.length ? '更多属性（'+extra.length+'）' : '更多属性'),
        extra.length ? archiveFacts(artifact,extra) : elem('p','暂无更多属性。','muted'));
      basicBody.append(more);
    }
    basics.append(heading,basicBody);
    const narrative=elem('section','','archive-section');
    const narrativeHeading=elem('div','','heading');
    narrativeHeading.append(elem('h3','文物说明'));
    if (visitFeatures.descriptionResearch && !draft) {
      const resultCount=artifact.research?.results.length || 0;
      narrativeHeading.append(button(resultCount ? '联网查找资料（'+resultCount+'）' : '联网查找资料',
        ()=>openDescriptionResearch(artifact)));
    }
    const narrativeBody=elem('div','','archive-section-body');
    narrativeBody.append(archiveNarrative(artifact.description));
    narrative.append(narrativeHeading,narrativeBody);
    const source=elem('section','','archive-section');
    source.append(elem('h3','展签'));
    const signs = context.photos.filter(photo=>draft
      ? draft.photos.includes(photo.id) && (photo.role==='展签' || draft.anchor===photo.id)
      : photo.artifacts.includes(artifact.id) && photo.role==='展签');
    const sign = elem('details');
    sign.append(elem('summary','展签与识别原文'));
    if (!signs.length) sign.append(elem('p',context.library ? '暂无关联的展签照片。' : '本次记录暂无展签。','muted'));
    for (const photo of signs) {
      const entry=elem('div','','sign-entry');
      entry.append(button('查看展签原图',()=>showViewer(photo,context,draft?null:artifact)),recognitionPanel(photo));
      sign.append(entry);
    }
    const signBody=elem('div','','archive-section-body');
    signBody.append(sign);
    source.append(signBody);
    let content=panel;
    if (compact) {
      const details=elem('details','','archive-details');
      content=elem('div','','archive-details-content');
      details.append(elem('summary',overview ? '查看文物资料' : '查看完整资料'),content);
      if (overview && pinned.length) panel.append(archiveOverview(artifact,pinned));
      if (overview && catalogData.pinned.includes('description') && artifact.description) {
        const preview=elem('div','','archive-description-preview');
        preview.append(elem('h4','文物说明'),elem('p',artifact.description));
        panel.append(preview);
      }
      panel.append(details);
    }
    content.append(basics,narrative);
    if (supplements.length) {
      const section=elem('section','','archive-section');
      const extra=elem('details','','archive-supplements');
      extra.append(elem('summary','补充资料（'+supplements.length+'）'),archiveFacts(artifact,supplements));
      section.append(extra);
      content.append(section);
    }
    if (compact || inscriptionKeys.some(key=>artifact[key])) {
      const entry=elem('section','','archive-section');
      const body=elem('div','','archive-section-body');
      for (const [key,label] of catalogData.fields) {
        if (!inscriptionKeys.includes(key)) continue;
        const value=artifact[key];
        body.append(elem('h4',label),elem('p',value || '未填写',value ? 'notes' : 'muted'));
      }
      entry.append(elem('h3','铭文'),body);
      content.append(entry);
    }
    if (compact) content.append(source);
    if (notes) {
      const entry=elem('section','','archive-section');
      const body=elem('div','','archive-section-body');
      body.append(elem('p',notes,'notes'));
      entry.append(elem('h3','备注'),body);
      content.append(entry);
    }
    if (sources.length) {
      const entry=elem('section','','archive-section');
      const body=elem('div','','archive-section-body');
      body.append(sourceList(sources));
      entry.append(elem('h3','资料出处'),body);
      content.append(entry);
    }
    if (!compact) content.append(source);
    return panel;
  }
  function archiveValue(artifact,key) {
    const value=artifact[key];
    if (key==='original_ref' && value) return referenceLink(value) || value;
    return value && ['start','end'].includes(key) && Number(value)<0
      ? '公元前'+Math.abs(Number(value))+'年' : value;
  }

  function archiveNarrative(description) {
    if (!description) return elem('p','暂无说明，可在编辑档案中补充。','muted');
    const paragraph=elem('p','','archive-narrative notes');
    description.split('\n').forEach((line,index)=>{
      if (index) paragraph.append('\n');
      if (/^https:\/\/\S+$/.test(line)) {
        const link=elem('a',line);
        link.href=line;
        link.target='_blank';
        link.rel='noopener noreferrer';
        paragraph.append(link);
      } else paragraph.append(line);
    });
    return paragraph;
  }

  function recognitionOriginal(photo) {
    const label=photo?.meta.doubao_label_text;
    if (photo?.meta.scene?.category==='展览展牌' && label) return label;
    return photo?.analysis.text || label || '';
  }
  const recognitionText = photo => photo?.meta.ocr_correction ?? recognitionOriginal(photo);
  const hasRecognition = photo => photo.role==='展签' || recognitionOriginal(photo) || photo.analysis.error
    || Object.hasOwn(photo.meta,'ocr_correction');

  function recognitionPanel(photo) {
    const panel=elem('div','','recognition-panel');
    panel.dataset.recognitionPhoto=photo.id;
    const status=elem('p','','recognition-status muted');
    status.setAttribute('role','status');

    function showText(message='') {
      const corrected=Object.hasOwn(photo.meta,'ocr_correction');
      const text=recognitionText(photo);
      const controls=elem('div','','actions');
      controls.append(button('校订文字',edit,'quiet'));
      if (corrected) controls.append(elem('small','已校订','muted'));
      else if (!photo.analysis.text && photo.meta.doubao_label_text) controls.append(elem('small','来自豆包整理','muted'));
      status.textContent=message;
      panel.replaceChildren(controls,elem('p',text || (!corrected && photo.analysis.error) || '暂无文字。','notes'));
      if (corrected && recognitionOriginal(photo)) {
        const raw=elem('details');
        raw.append(elem('summary','查看识别原文'),elem('p',recognitionOriginal(photo),'notes'));
        panel.append(raw);
      }
      panel.append(status);
    }

    function edit() {
      const form=elem('form','','recognition-form');
      const label=elem('label','展签文字');
      const field=document.createElement('textarea');
      field.rows=8;
      field.value=recognitionText(photo);
      label.append(field);
      const actions=elem('div','','actions');
      const cancel=button('取消',()=>showText());
      const save=elem('button','保存校订','primary');
      save.type='submit';
      actions.append(cancel,save);
      if (Object.hasOwn(photo.meta,'ocr_correction')) actions.append(button('恢复识别原文',()=>persist(null)));
      const error=elem('p','','error');
      error.setAttribute('role','alert');
      form.append(label,error,actions);
      panel.replaceChildren(form);
      field.focus();
      form.onsubmit=event=>{event.preventDefault();persist(field.value);};

      async function persist(value) {
        if (save.disabled) return;
        const root=panel.closest('#photoDetails,#reviewGroups,#visitContent,#libraryContent');
        const buttons=[...actions.querySelectorAll('button')];
        buttons.forEach(control=>{control.disabled=true;});
        field.readOnly=true;
        error.textContent='';
        try {
          await api('save-photo',{id:photo.id,ocr_correction:value});
        } catch (reason) {
          error.textContent=reason.message;
          buttons.forEach(control=>{control.disabled=false;});
          field.readOnly=false;
          return;
        }
        if (value===null) delete photo.meta.ocr_correction;
        else photo.meta.ocr_correction=value;
        const message=value===null ? '已恢复识别原文。' : '展签文字已保存。';
        showText(message);
        try {
          await reloadArchive();
          if ($('visitReview').open) renderReview();
          const target=[...(root?.querySelectorAll('[data-recognition-photo]') || [])]
            .find(item=>item.dataset.recognitionPhoto===photo.id);
          if (!target) return;
          for (let detail=target.closest('details');detail;detail=detail.parentElement.closest('details')) detail.open=true;
          target.querySelector('.recognition-status').textContent=message;
          if (target.getClientRects().length) target.querySelector('button').focus({preventScroll:true});
        } catch (reason) {
          pageError(reason);
        }
      }
    }
    showText();
    return panel;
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
  $('showVisitLibrary').onclick = () => openLibrary();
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
      $('skipLocalAnalysis').checked = false;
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
        auto_analysis:visitFeatures.localAnalysis && !$('skipLocalAnalysis').checked,
        files:source.files.filter(file => file.selected).map(file => file.id)});
      $('importDialog').close();
      refreshJobs();
    } catch (error) { $('importError').textContent=error.message; }
    finally { sourceCount(); }
  };

  const pending = data => data.photos.filter(photo=>!photo.artifacts.length && photo.role!=='环境照' && !photo.meta.scene);
  let review, archiveEdit, viewer, reviewBusy=false;
  const reviewedSelection = new Map();
  let doubaoOpen = null, doubaoView = null, doubaoCreating = false, doubaoAdoption = null, doubaoReloading = false;
  const doubaoSelection = new Set();
  const doubaoPhotoLabels={todo:'待整理',done:'已整理',waiting:'等待结果',invalid:'结果待修正',unassigned:'未归组'};
  const doubaoPhotoState=photo=>current.doubao_photo_states?.[photo.id] || 'todo';

  function doubaoStatus(job) {
    if(job.state==='done') {
      return '结果已加载 · '+job.applied+' 组待确认 · '+job.candidates+' 组候选'+
        (job.scene_photos?' · '+job.scene_photos+' 张已归入场景':'')+
        (job.scene_skipped?' · '+job.scene_skipped+' 张保留原分组':'')+
        (job.adopted?' · '+job.adopted+' 组已采纳':'')+' · '+job.unassigned+' 张未归组';
    }
    if(job.state==='invalid') return '结果待修正 · '+job.error;
    return '等待豆包写回结果';
  }

  function renderDoubaoJobs() {
    const list=$('doubaoJobs');
    const jobs=current.doubao_jobs || [];
    const expanded=list.firstElementChild?.open ?? jobs.some(job=>job.state!=='done');
    list.replaceChildren();
    if(!jobs.length)return;
    const panel=elem('details','','doubao-jobs');
    panel.open=expanded;
    panel.append(elem('summary','豆包本机整理 · '+jobs.length+' 批'));
    for(const job of jobs){
      const row=elem('div','','heading doubao-job');
      const date=new Date(job.created_at).toLocaleString('sv-SE').slice(0,16);
      const summary=elem('span',date+' · '+job.count+' 张 · '+doubaoStatus(job));
      if(job.update_available)summary.append(elem('small','有新结果','status-chip doubao-new-result'));
      row.append(summary,
        button(job.state==='done'?'查看结果':'查看提示词',()=>openDoubaoJob(job.id)));
      panel.append(row);
    }
    list.append(panel);
  }

  function filteredDoubaoPhotos() {
    const filter=$('doubaoPhotoFilter').value;
    return current.photos.filter(photo=>filter==='all' || doubaoPhotoState(photo)===filter);
  }

  function syncDoubaoSelection() {
    const pending=current.photos.filter(photo=>doubaoPhotoState(photo)==='todo').length;
    $('doubaoSelectionCount').textContent=doubaoCreating ? '正在准备 '+doubaoSelection.size+' 张照片…'
      : '已选择 '+doubaoSelection.size+' / '+current.photos.length+' 张 · 待整理 '+pending+' 张';
    $('createDoubaoJob').disabled=doubaoCreating || !doubaoSelection.size;
    $('selectPendingDoubao').disabled=doubaoCreating || !pending;
    $('selectAllDoubao').disabled=doubaoCreating || !filteredDoubaoPhotos().length;
    $('clearDoubao').disabled=doubaoCreating;
    $('doubaoPhotoFilter').disabled=doubaoCreating;
    $('doubaoPhotos').inert=doubaoCreating;
  }

  function renderDoubaoSelection() {
    const rows=filteredDoubaoPhotos().map(photo=>{
      const row=elem('li','','source-row');
      const image=document.createElement('img');
      image.alt='';
      image.loading='lazy';
      image.src=url('photo',{id:photo.id,thumb:1});
      const label=elem('label');
      const selected=document.createElement('input');
      selected.type='checkbox';
      selected.checked=doubaoSelection.has(photo.id);
      selected.onchange=()=>{
        if(selected.checked)doubaoSelection.add(photo.id);
        else doubaoSelection.delete(photo.id);
        syncDoubaoSelection();
      };
      const caption=elem('span',photo.original);
      const state=doubaoPhotoState(photo);
      const badge=elem('span',doubaoPhotoLabels[state],'status-chip doubao-photo-state');
      badge.dataset.state=state;
      caption.append(badge);
      caption.append(elem('small',[photo.captured?.replace('T',' '),photo.artifacts.length?'已归档':''].filter(Boolean).join(' · ')));
      label.append(selected,caption);
      row.append(image,label);
      return row;
    });
    if(!rows.length)rows.push(elem('li','当前状态下没有照片。','empty'));
    $('doubaoPhotos').replaceChildren(...rows);
    syncDoubaoSelection();
  }

  $('prepareDoubao').onclick=()=>{
    if(!current?.photos.length)return;
    doubaoOpen=null;
    doubaoSelection.clear();
    $('doubaoPhotoFilter').value=current.photos.some(photo=>doubaoPhotoState(photo)==='todo')?'todo':'all';
    $('doubaoError').textContent='';
    $('doubaoSelection').hidden=false;
    $('doubaoTask').hidden=true;
    $('doubaoAdoption').hidden=true;
    renderDoubaoSelection();
    $('doubaoDialog').showModal();
    refreshJobs();
  };
  $('doubaoPhotoFilter').onchange=renderDoubaoSelection;
  $('selectPendingDoubao').onclick=()=>{
    doubaoSelection.clear();
    $('doubaoPhotoFilter').value='todo';
    filteredDoubaoPhotos().forEach(photo=>doubaoSelection.add(photo.id));
    renderDoubaoSelection();
  };
  $('selectAllDoubao').onclick=()=>{
    filteredDoubaoPhotos().forEach(photo=>doubaoSelection.add(photo.id));
    renderDoubaoSelection();
  };
  $('clearDoubao').onclick=()=>{doubaoSelection.clear();renderDoubaoSelection();};

  $('createDoubaoJob').onclick=async()=>{
    if($('createDoubaoJob').disabled)return;
    const visit=current.visit.id;
    const photos=[...doubaoSelection];
    doubaoCreating=true;
    $('doubaoError').textContent='';
    syncDoubaoSelection();
    try {
      const job=await api('create-doubao-job',{visit,photos});
      if(current?.visit.id!==visit)return;
      if($('doubaoDialog').open)showDoubaoJob(job);
      refreshJobs();
    } catch(error){
      if(current?.visit.id===visit)$('doubaoError').textContent=error.message;
    } finally {
      doubaoCreating=false;
      if(current?.visit.id===visit)syncDoubaoSelection();
    }
  };

  async function openDoubaoJob(id, reopen=true) {
    const visit=current.visit.id;
    try {
      const job=await api('doubao-job',undefined,{visit,id});
      if(current?.visit.id!==visit)return;
      if(!reopen && (!$('doubaoDialog').open || doubaoOpen?.id!==id))return;
      showDoubaoJob(job);
      if(!$('doubaoDialog').open)$('doubaoDialog').showModal();
    } catch(error){pageError(error);}
  }

  function showDoubaoJob(job) {
    doubaoOpen=job;
    $('doubaoSelection').hidden=true;
    $('doubaoTask').hidden=false;
    $('doubaoAdoption').hidden=true;
    $('doubaoError').textContent='';
    $('doubaoTaskStatus').textContent=doubaoStatus(job);
    $('doubaoReloadPanel').hidden=job.state!=='done';
    $('doubaoReload').disabled=doubaoReloading;
    $('doubaoReloadStatus').textContent=job.update_available?'检测到新的 result.json':'';
    $('doubaoVersionLabel').hidden=!job.versions.length;
    $('doubaoVersion').replaceChildren(...job.versions.map(record=>{
      const date=record.loaded_at ? new Date(record.loaded_at).toLocaleString('sv-SE').slice(0,19) : '加载时间未记录';
      const latest=record.version===job.version ? '（当前）' : '';
      return new Option('第 '+record.version+' 版'+latest+' · '+date,record.version);
    }));
    $('doubaoDirectory').textContent=job.directory;
    const inputs=job.input_directories.filter(input=>input.path!==job.directory);
    $('doubaoInputDirectories').replaceChildren(...inputs.map(({path,kind})=>{
      const item=elem('li',kind);
      item.append(elem('code',path));
      return item;
    }));
    $('doubaoInputScope').hidden=!inputs.length;
    $('doubaoOutputLabel').textContent=inputs.length?'保存结果的目录':'读取照片和保存结果的目录';
    $('doubaoPrompt').value=job.prompt;
    $('doubaoPromptPanel').hidden=job.state==='done';
    $('doubaoCopyStatus').textContent='';
    renderDoubaoResult(job);
  }

  function renderDoubaoResult(job,resultVersion=null) {
    doubaoView={job,resultVersion};
    const result=$('doubaoResult');
    result.replaceChildren();
    if(job.state!=='done')return;
    const filenames=new Map(job.photos.map(photo=>[photo.id,photo.original]));
    const visitPhotos=new Map(current.photos.map(photo=>[photo.id,photo]));
    const byKey=new Map(job.photos.map(photo=>[photo.id,visitPhotos.get(photo.photo)]));
    const previews=photos=>{
      const grid=elem('div','','photo-grid doubao-result-photos');
      for (const {id,name} of photos) {
        const photo=byKey.get(id);
        if (photo) grid.append(photoCard(photo,current,null,name || filenames.get(id)));
        else grid.append(elem('p',filenames.get(id)+' · 照片不可用','muted'));
      }
      return grid;
    };
    const pending=new Set(current.draft.groups.flatMap(group=>group.photos));
    for(const [index,group] of job.result.groups.entries()){
      const details=elem('details');
      const related=group.photos.map(photo=>byKey.get(photo.id)).filter(Boolean);
      const archived=new Set(related.flatMap(photo=>photo.artifacts));
      const adopted=new Set(Object.keys(group.adoptions || {}));
      const remaining=[...archived].some(id=>!adopted.has(id));
      const label=resultVersion ? '历史结果' : adopted.size ? (remaining?'部分文物已采纳':'已采纳资料')
        : group.candidate_reason?'补充资料候选':'已加入待确认';
      details.append(elem('summary',group.fields.name+' · '+label));
      if(group.candidate_reason)details.append(elem('p',group.candidate_reason,'muted'));
      details.append(previews(group.photos));
      details.append(facts(catalogData.fields.filter(([key])=>key!=='name').map(([key,title])=>[title,group.fields[key]]),'archive-facts'));
      if(group.candidate_reason){
        for(const photo of group.photos){
          const attributes=[['照片名称',photo.name],['角色',photo.role],['照片说明',photo.description],['展签文字',photo.label_text]];
          if(!attributes.some(([,value])=>value))continue;
          details.append(elem('h3',filenames.get(photo.id)),facts(attributes,'archive-facts'));
        }
      }
      if(group.conflicts)details.append(elem('h3','资料分歧'),elem('p',group.conflicts,'notes'));
      const row=elem('div','','doubao-result-row');
      row.append(details);
      if(resultVersion && (archived.size || related.some(photo=>pending.has(photo.id)))){
        row.append(button('回退到此版本',()=>openDoubaoAdoption(job.id,index,resultVersion)));
      } else if(!resultVersion && group.candidate_reason && remaining){
        row.append(button('采纳豆包结果',()=>openDoubaoAdoption(job.id,index)));
      }
      result.append(row);
    }
    for(const scene of job.result.scenes || []){
      const details=elem('details');
      details.append(elem('summary',[scene.name,scene.category===scene.name?'':scene.category].filter(Boolean).join(' · ')));
      if(scene.era){
        const names=new Map(catalogData.fields);
        details.append(facts(Object.keys(scene.era).map(key=>[names.get(key),archiveValue(scene.era,key)]),'archive-facts'));
      }
      details.append(previews(scene.photos));
      const photos=elem('ul');
      for(const photo of scene.photos){
        const lines=[photo.name || filenames.get(photo.id),photo.description,scene.skipped?.[photo.id]];
        const item=elem('li',lines.filter(Boolean).join(' · '));
        if(photo.label_text){
          const text=elem('details');
          text.append(elem('summary','查看展牌文字'),elem('p',photo.label_text,'notes'));
          item.append(text);
        }
        photos.append(item);
      }
      details.append(photos);
      const row=elem('div','','doubao-result-row');
      row.append(details);
      result.append(row);
    }
    if(job.result.unassigned.length){
      const details=elem('details');
      details.append(elem('summary','未归组（'+job.result.unassigned.length+'）'),
        previews(job.result.unassigned.map(id=>({id}))));
      result.append(details);
    }
  }

  $('doubaoVersion').onchange=async event=>{
    const picker=event.currentTarget, version=Number(picker.value), job=doubaoOpen, visit=current.visit.id;
    $('doubaoError').textContent='';
    if(version===job.version){
      renderDoubaoResult(job);
      return;
    }
    $('doubaoResult').replaceChildren(elem('p','正在读取历史版本…','muted'));
    try {
      const snapshot=await api('doubao-job',undefined,{visit,id:job.id,version});
      if(doubaoOpen===job && Number(picker.value)===version && $('doubaoDialog').open)renderDoubaoResult(snapshot,version);
    } catch(error) {
      if(doubaoOpen===job && Number(picker.value)===version)$('doubaoError').textContent=error.message;
    }
  };

  $('doubaoReload').onclick=async()=>{
    if(doubaoReloading || doubaoOpen?.state!=='done')return;
    const visit=current.visit.id, job=doubaoOpen;
    doubaoReloading=true;
    $('doubaoReload').disabled=true;
    $('doubaoError').textContent='';
    $('doubaoReloadStatus').textContent='正在读取并校验…';
    try {
      const loaded=await api('reload-doubao-result',{visit,job:job.id,version:job.version});
      if(current?.visit.id!==visit)return;
      const detail=await api('detail',undefined,{id:visit});
      if(current?.visit.id!==visit)return;
      showDetail(detail);
      if(doubaoOpen?.id===job.id && $('doubaoDialog').open){
        showDoubaoJob(loaded.job);
        $('doubaoReloadStatus').textContent=loaded.changed?'已加载第 '+loaded.job.version+' 版':'文件内容与当前版本一致';
      }
    } catch(error){
      if(doubaoOpen?.id===job.id && $('doubaoDialog').open){
        $('doubaoError').textContent=error.message;
        $('doubaoReloadStatus').textContent='';
      }
    } finally {
      doubaoReloading=false;
      $('doubaoReload').disabled=false;
    }
  };

  async function openDoubaoAdoption(job,group,resultVersion=null) {
    const visit=current.visit.id;
    $('doubaoError').textContent='';
    try {
      const view=doubaoView;
      const query={visit,job,group};
      if(resultVersion)query.result_version=resultVersion;
      const preview=await api('doubao-candidate',undefined,query);
      if(current?.visit.id!==visit || doubaoOpen?.id!==job || !$('doubaoDialog').open)return;
      if(doubaoView!==view || Number($('doubaoVersion').value)!==(resultVersion || doubaoOpen.version))return;
      doubaoAdoption={visit,job,group,view,resultVersion,targets:preview.targets,saving:false};
      $('doubaoTask').hidden=true;
      $('doubaoAdoption').hidden=false;
      $('doubaoAdoptionTitle').textContent=(resultVersion?'回退到第 '+resultVersion+' 版':'采纳豆包结果')+' · '+preview.name;
      $('doubaoAdoptionSave').textContent=resultVersion?'确认回退所选字段':'确认更新所选字段';
      const picker=$('doubaoAdoptionTarget');
      picker.replaceChildren(...(preview.targets.length>1 ? [new Option('请选择要更新的文物','')] : []),
        ...preview.targets.map(target=>new Option(target.name,target.id)));
      $('doubaoTargetLabel').hidden=preview.targets.length<=1;
      renderDoubaoChanges();
      $('doubaoAdoptionBack').focus();
    } catch(error){$('doubaoError').textContent=error.message;}
  }

  function doubaoTarget() {
    return doubaoAdoption?.targets.find(target=>target.id===$('doubaoAdoptionTarget').value);
  }

  function syncDoubaoChanges() {
    const count=$('doubaoChanges').querySelectorAll('input:checked').length;
    $('doubaoAdoptionCount').textContent=count ? '已选 '+count+' 项' : '';
    $('doubaoAdoptionSave').disabled=!count || doubaoAdoption.saving;
  }

  function renderDoubaoChanges() {
    const target=doubaoTarget();
    const historical=Boolean(doubaoAdoption.resultVersion);
    const visibleChanges=target?.changes.filter(change=>change.field!=='sources') || [];
    const changes=$('doubaoChanges');
    changes.replaceChildren();
    $('doubaoAdoptionTargetName').textContent=target ? (historical?'回退档案 · ':'更新档案 · ')+target.name : '';
    $('doubaoCompareControls').hidden=!visibleChanges.length;
    if(visibleChanges.length){
      const table=elem('table','','doubao-change-list'), head=elem('thead'), body=elem('tbody');
      const headings=elem('tr');
      for(const name of ['选择字段','当前值',historical?'历史版本值':'豆包建议']){
        const column=elem('th',name);
        column.scope='col';
        headings.append(column);
      }
      head.append(headings);
      for(const change of visibleChanges){
        const row=elem('tr'), field=elem('td'), label=elem('label','','checkbox');
        const check=document.createElement('input');
        check.type='checkbox';
        check.value=change.id;
        const caption=elem('span',change.label);
        if(change.photo_name)caption.append(elem('small',change.photo_name));
        label.append(check,caption);
        field.append(label);
        row.append(field,...[change.current,change.suggested].map(value=>{
          const cell=elem('td');
          cell.append(elem('p',value || '未填写',value ? 'notes' : 'muted'));
          return cell;
        }));
        body.append(row);
      }
      table.append(head,body);
      changes.append(table);
    } else {
      const message=target?(historical?'当前档案与该版本已有字段一致。':'当前资料与候选值一致。')
        : doubaoAdoption.targets.length?'请选择要更新的档案。':'这组照片目前没有可更新的文物档案。';
      changes.append(elem('p',message,'muted'));
    }
    syncDoubaoChanges();
  }

  $('doubaoAdoptionTarget').onchange=renderDoubaoChanges;
  $('doubaoChanges').onchange=syncDoubaoChanges;
  $('doubaoAdoptionBack').onclick=()=>{
    $('doubaoTask').hidden=false;
    $('doubaoAdoption').hidden=true;
    $('doubaoError').textContent='';
  };
  for(const [id,checked] of [['doubaoSelectChanges',true],['doubaoClearChanges',false]]){
    $(id).onclick=()=>{
      $('doubaoChanges').querySelectorAll('input').forEach(input=>input.checked=checked);
      syncDoubaoChanges();
    };
  }
  $('doubaoAdoption').onsubmit=async event=>{
    event.preventDefault();
    const adoption=doubaoAdoption, target=doubaoTarget();
    if(!target || adoption.saving)return;
    const changes=[...$('doubaoChanges').querySelectorAll('input:checked')].map(input=>input.value);
    if(!changes.length)return;
    const form=event.target;
    adoption.saving=true;
    form.inert=true;
    $('doubaoError').textContent='';
    try {
      const {visit,job,group,resultVersion,view}=adoption;
      const saved=await api('adopt-doubao-result',{visit,job,group,result_version:resultVersion,target:target.id,version:target.version,changes});
      if(current?.visit.id!==visit)return;
      await reloadArchive();
      await openDoubaoJob(job,false);
      if(doubaoOpen?.id===job && $('doubaoDialog').open){
        if(resultVersion){
          $('doubaoVersion').value=resultVersion;
          renderDoubaoResult(view.job,resultVersion);
        }
        $('doubaoTaskStatus').textContent+=' · 本次'+(resultVersion?'回退 ':'更新 ')+saved.updated+' 项';
      }
    } catch(error){$('doubaoError').textContent=error.message;}
    finally {adoption.saving=false;form.inert=false;}
  };

  $('copyDoubaoPrompt').onclick=async()=>{
    try {
      await navigator.clipboard.writeText($('doubaoPrompt').value);
      $('doubaoCopyStatus').textContent='已复制，可粘贴到豆包电脑版。';
    } catch {
      $('doubaoPrompt').select();
      $('doubaoCopyStatus').textContent='提示词已选中，按 Cmd+C 复制。';
    }
  };

  function showAnalysisStatus() {
    const job = current.analysis, active=job?.state==='running';
    $('analyseVisit').disabled = !visitFeatures.localAnalysis || galleryBusy || active || !pending(current).length;
    $('prepareDoubao').disabled = !current.photos.length;
    $('showReview').disabled = galleryBusy || !current.photos.length;
    const state = {running:'正在识别',done:'识别结束',failed:'识别失败',interrupted:'识别已中断'};
    $('analysisStatus').textContent = job ? state[job.state]+' · '+job.done+' / '+job.total+' 张' +
      (job.error ? ' · '+job.error : '') : '';
  }
  $('analyseVisit').onclick = async () => {
    if (!current || !visitFeatures.localAnalysis) return;
    const replace = current.draft.groups.length > 0;
    if (replace && !confirm('重新生成待确认分组建议？已经归档的文物和照片关联会保留。')) return;
    $('analyseVisit').disabled = true;
    try {
      await api('analyse',{visit:current.visit.id,replace});
      refreshJobs();
    } catch (error) { pageError(error);showAnalysisStatus(); }
  };

  $('showReview').onclick = () => openReview();
  function openReview(ref='') {
    if (!current || galleryBusy) return;
    review = structuredClone(current.draft);
    reviewedSelection.clear();
    $('groupDestination').value='';
    $('reviewError').textContent = '';
    renderReview();
    $('visitReview').showModal();
    if (ref) focusReviewGroup(ref);
  }

  function focusReviewGroup(ref) {
    const group = [...$('reviewGroups').children].find(panel=>panel.dataset.groupId===ref);
    group?.querySelector('input')?.focus({preventScroll:true});
    group?.scrollIntoView({block:'start'});
  }

  function groupChoices(target){
    const previous=target.value;
    const placeholder = new Option('选择目标分组','');
    placeholder.disabled = true;
    target.replaceChildren(placeholder,new Option('移出所选分组','ungrouped'));
    for (const [label,options] of [
      ['待确认分组',review.groups.map((group,index)=>new Option(group.name || '未命名分组 '+(index+1),'draft:'+group.id))],
      ['已归档文物',current.artifacts.map(artifact=>new Option(artifact.name,'artifact:'+artifact.id))],
    ]) {
      if (!options.length) continue;
      const section=document.createElement('optgroup');
      section.label=label;
      section.append(...options);
      target.append(section);
    }
    target.value='';
    if ([...target.options].some(option=>option.value===previous)) target.value=previous;
  }

  function updateReviewSelection(message='') {
    $('moveGroupPhotos').disabled = reviewBusy || !reviewedSelection.size || !$('groupDestination').value;
    const selection=[...reviewedSelection.values()];
    const sources=new Set(selection.map(item=>item.source));
    for (const control of $('reviewGroups').querySelectorAll('[data-split-source]')) {
      control.disabled=!sources.has(control.dataset.splitSource);
    }
    const count=new Set(selection.map(item=>item.photo)).size;
    $('reviewStatus').textContent = message || ('已选 '+count+' 张。选择目标组后，点击「移动并保存」。');
  }
  $('groupDestination').onchange = () => updateReviewSelection();
  $('visitReview').oncancel = event => { if (reviewBusy) event.preventDefault(); };

  function renderReview(message='') {
    const container=$('reviewGroups'), lookup=new Map(current.photos.map(photo=>[photo.id,photo]));
    const used=new Set(review.groups.flatMap(group=>group.photos));
    const loose = current.photos.filter(photo=>!photo.artifacts.length && !used.has(photo.id));
    const sections = [
      {ref:'ungrouped',name:'未分组照片',photos:loose.filter(photo=>!photo.meta.scene).map(photo=>photo.id)},
      ...sceneGroups(loose).map((scene,index)=>({ref:'scene:'+index,source:'scene',name:scene.name,
        photos:scene.photos.map(photo=>photo.id)})),
      ...review.groups.map(draft=>({ref:'draft:'+draft.id,draft,photos:draft.photos})),
      ...current.artifacts.map(artifact=>({ref:'artifact:'+artifact.id,name:artifact.name,artifact,
        photos:current.photos.filter(photo=>photo.artifacts.includes(artifact.id)).map(photo=>photo.id)})),
    ];
    container.replaceChildren();
    groupChoices($('groupDestination'));
    for (const group of sections) {
      const photos=group.photos.map(id=>lookup.get(id)).filter(Boolean);
      if (group.ref==='ungrouped' && !photos.length) continue;
      const panel=elem('section','','box review-group');
      panel.dataset.groupId=group.ref;
      const head=elem('div','','heading');
      const actions=elem('div','','actions');
      const draft=group.draft;
      if (draft) {
        const name=document.createElement('input');
        name.value=draft.name;
        name.placeholder='文物或遗迹名称';
        name.setAttribute('aria-label','文物或遗迹名称');
        name.oninput=()=>{draft.name=name.value;groupChoices($('groupDestination'));updateReviewSelection();};
        head.append(name);
        actions.append(button('确认归档',()=>confirmGroup(draft),'primary'),
          button('编辑档案',()=>openDraftEditor(draft)),
          button('拆分组',()=>runReviewUpdate(async()=>{
            review=await saveDraft({...review,groups:review.groups.filter(item=>item!==draft)});
            reviewedSelection.clear();
            renderReview('已拆开分组并保存。');
          }),'quiet'));
        actions.firstChild.disabled=!photos.length;
      } else {
        const title=elem('div');
        title.append(elem('h3',group.name));
        if (group.artifact) {
          title.append(elem('small','已归档','muted'));
          const split=button('拆分所选',()=>splitArchived(group.ref),'quiet');
          split.dataset.splitSource=group.ref;
          actions.append(button('编辑档案',()=>openArtifactEditor(group.artifact)),split,
            button('删除分组',()=>removeArchived(group.artifact),'quiet danger'));
        }
        head.append(title);
      }
      const selectionKey=photo=>JSON.stringify([group.ref,photo.id]);
      const selectPhoto=photo=>reviewedSelection.set(selectionKey(photo),{photo:photo.id,source:group.source || group.ref});
      const toggle=button('选择整组',()=>{
        photos.forEach(selectPhoto);
        renderReview();
      },'quiet');
      toggle.disabled=!photos.length;
      actions.append(toggle);
      head.append(actions);
      panel.append(head);
      const grid=elem('div','','photo-grid');
      for (const photo of photos) {
        const card=photoCard(photo,current,group.artifact,draft?.name || group.artifact?.name);
        const controls=elem('div','','review-photo-controls');
        controls.append(card.firstElementChild);
        card.append(controls);
        const check=document.createElement('input');
        check.type='checkbox';
        check.checked=reviewedSelection.has(selectionKey(photo));
        const label=elem('label','','checkbox');
        const sign=photo.id===draft?.anchor || photo.role==='展签';
        label.append(check,document.createTextNode(sign ? '展签 · 选择照片' : '选择照片'));
        check.onchange=()=>{
          if(check.checked) selectPhoto(photo);
          else reviewedSelection.delete(selectionKey(photo));
          updateReviewSelection();
        };
        controls.append(label);
        if (draft) controls.append(button(photo.id===draft.anchor ? '取消展签标记' : '设为展签',()=>{
          draft.anchor=photo.id===draft.anchor ? '' : photo.id;
          renderReview();
        }));
        if(sign || hasRecognition(photo)) {
          const detail=elem('details','','review-ocr');
          detail.append(elem('summary','查看展签文字'),recognitionPanel(photo));
          card.append(detail);
        }
        grid.append(card);
      }
      if(photos.length) panel.append(grid);
      else panel.append(elem('p','可将选中的照片移到此分组。','muted'));
      container.append(panel);
    }
    updateReviewSelection(message);
  }

  function newDraftGroup() {
    return {id:crypto.randomUUID(),name:'',anchor:'',photos:[],fields:{}};
  }

  $('newGroup').onclick = () => {
    const group=newDraftGroup();
    review.groups.push(group);
    renderReview();
    $('groupDestination').value='draft:'+group.id;
    updateReviewSelection();
    focusReviewGroup('draft:'+group.id);
  };

  $('moveGroupPhotos').onclick = () => runReviewUpdate(async()=>{
    const target=$('groupDestination').value;
    const moves=[...reviewedSelection.values()];
    const count=new Set(moves.map(item=>item.photo)).size;
    const data=await api('move-photos',{visit:current.visit.id,...review,target,moves});
    showReviewResult(data,'已调整 '+count+' 张照片的归属并保存。');
  });

  async function splitArchived(source) {
    const moves=[...reviewedSelection.values()].filter(move=>move.source===source);
    if (!moves.length) return;
    const group=newDraftGroup();
    const target='draft:'+group.id;
    const saved=await runReviewUpdate(async()=>{
      const data=await api('move-photos',{visit:current.visit.id,...review,groups:[...review.groups,group],target,moves});
      showReviewResult(data,'已将 '+moves.length+' 张照片拆到新的待确认分组。');
      return true;
    });
    if (saved) focusReviewGroup(target);
  }

  function removeArchived(artifact) {
    if (!confirm('从本次参观删除「'+artifact.name+'」分组？\n照片会回到未分组或其他所属组，文物档案仍可在跨馆文物库查看。')) return;
    return runReviewUpdate(async()=>{
      const data=await api('remove-archived-group',{visit:current.visit.id,...review,artifact:artifact.id});
      showReviewResult(data,'已从本次参观删除分组。');
    });
  }

  function showReviewResult(data,message) {
    showDetail(data);
    review=structuredClone(current.draft);
    reviewedSelection.clear();
    renderReview(message);
  }

  async function runReviewUpdate(action) {
    if (reviewBusy) return;
    reviewBusy=true;
    $('closeReview').disabled=true;
    $('reviewControls').inert=true;
    $('reviewGroups').inert=true;
    $('reviewError').textContent='';
    try { return await action(); }
    catch (error) { $('reviewError').textContent=error.message; }
    finally {
      reviewBusy=false;
      $('closeReview').disabled=false;
      $('reviewControls').inert=false;
      $('reviewGroups').inert=false;
      $('moveGroupPhotos').disabled = !reviewedSelection.size || !$('groupDestination').value;
    }
  }

  async function saveDraft(draft=review) {
    const {suggested_eras,...saved} = await api('save-groups',{visit:current.visit.id,...draft});
    current.suggested_eras=suggested_eras;
    current.draft=saved;
    renderDetail();
    return structuredClone(saved);
  }
  $('saveGroups').onclick = () => runReviewUpdate(async()=>{
    review=await saveDraft();
    renderReview('分组草稿已保存。');
  });
  function confirmGroup(group) {
    return runReviewUpdate(async()=>{
      review=await saveDraft();
      renderReview();
      openDraftEditor(review.groups.find(item=>item.id===group.id),'confirm');
    });
  }

  function openDraftEditor(group,mode='draft') {
    const draft=$('visitReview').open ? review : current.draft;
    const fields=draftFields(group);
    const anchor=current.photos.find(photo=>photo.id===group.anchor);
    const description=fields.description ?? recognitionText(anchor).split('\n')
      .filter(line=>line.trim() && line.trim()!==group.name.trim()).join('\n');
    openArtifactEditor({...fields,name:group.name,description},
      {mode,id:group.id,draft,visit:current.visit.id});
  }

  function archiveSourceEditor(sources=[]) {
    const section=elem('section','','archive-field-section archive-source-editor');
    const rows=elem('div');
    function add(source={title:'',url:'',fields:[]}) {
      const row=elem('div','','archive-source-row');
      const grid=elem('div','','archive-field-grid');
      for (const [key,label] of [['title','出处名称'],['url','出处链接']]) {
        const field=elem('label',label);
        const input=document.createElement('input');
        input.type=key==='url'?'url':'text';
        input.value=source[key];
        input.dataset.sourceValue=key;
        field.append(input);
        grid.append(field);
      }
      const supported=elem('details');
      const summary=elem('summary');
      const options=elem('div','','archive-source-options');
      for (const [key,label] of catalogData.fields) {
        const field=elem('label','','checkbox');
        const check=document.createElement('input');
        check.type='checkbox';
        check.value=key;
        check.checked=source.fields.includes(key);
        field.append(check,document.createTextNode(label));
        options.append(field);
      }
      function updateSummary() {
        const count=options.querySelectorAll('input:checked').length;
        summary.textContent=count?'支持字段（'+count+'）':'选择支持字段';
      }
      options.onchange=updateSummary;
      updateSummary();
      supported.append(summary,options);
      row.append(grid,supported,button('移除此出处',()=>row.remove(),'quiet'));
      rows.append(row);
      return row;
    }
    const actions=elem('div','','heading');
    actions.append(elem('h3','资料出处'),button('添加出处',()=>add().querySelector('input').focus()));
    section.append(actions,rows);
    sources.forEach(add);
    return section;
  }

  function openArtifactEditor(artifact,group=null) {
    const inline=!group && $('visitViewer').open;
    archiveEdit={artifact,group,inline};
    const editor=archiveEdit;
    const confirming=group?.mode==='confirm';
    $('archiveEditTitle').textContent=confirming ? '确认归档' : group ? '编辑文物档案 · 待确认' : '编辑文物档案';
    $('archiveEditError').textContent='';
    $('existingArtifactLabel').hidden=!confirming;
    const existing=$('artifactForm').elements.existing;
    existing.replaceChildren(new Option('新建文物档案',''),...catalogData.items.map(item=>new Option(
      [item.name,item.period,item.collection].filter(Boolean).join(' · '),item.id)));
    const fields=$('archiveEditFields');
    const periodChoices=document.createElement('select');
    periodChoices.setAttribute('aria-label','选择历史时期');
    const editorFields=new Map(catalogData.fields.map(([key,label])=>{
      const multiline=['description','notes','context','provenance','inscription','inscription_reading'].includes(key);
      const field=elem('label',label,multiline?'full-row':'');
      field.dataset.archiveField=key;
      const input=document.createElement(multiline?'textarea':key==='object_status'?'select':'input');
      input.name=key;
      if(key==='object_status')input.append(new Option('未填写',''),...catalogData.object_statuses.map(value=>new Option(value)));
      input.value=artifact[key] || '';
      if(key==='name')input.required=true;
      if(['start','end'].includes(key))input.placeholder='公元前用负数，例如 -900';
      const examples={type:'例如青铜器',kind:'例如鼎',material:'例如青铜',
        arch_type:'例如半坡类型',original_ref:'原件名称、馆藏编号或链接'};
      if(examples[key])input.placeholder=examples[key];
      if(key==='period'){
        const row=elem('div','','period-field');
        field.append(input);
        row.append(field,periodChoices);
        periodChoices.onchange=()=>{
          if (periodChoices.value) input.value=periodChoices.value;
          periodChoices.selectedIndex=0;
        };
        return [key,row];
      }
      if(['scheme','phase'].includes(key)){
        const list=document.createElement('datalist');
        list.id='archive-options-'+key;
        const values=key==='scheme' ? Object.keys(catalogData.schemes) : ['早期','中期','晚期'];
        list.replaceChildren(...values.map(value=>new Option(value,value)));
        input.setAttribute('list',list.id);
        field.append(input,list);
      } else field.append(input);
      return [key,field];
    }));
    fields.removeAttribute('data-expanded-description');
    const fieldGrid=keys=>{
      const grid=elem('div','','archive-field-grid');
      grid.append(...keys.map(key=>editorFields.get(key)).filter(Boolean));
      for (const key of keys) editorFields.delete(key);
      return grid;
    };
    const attributes=elem('div','','archive-attributes');
    const primary=elem('div','','archive-edit-columns');
    const description=elem('section','','archive-description');
    const longText=editorFields.get('description').querySelector('textarea');
    longText.setAttribute('aria-label','文物说明');
    const expand=button('展开编辑',()=>{
      const expanded=fields.toggleAttribute('data-expanded-description');
      expand.textContent=expanded ? '返回完整表单' : '展开编辑';
      expand.setAttribute('aria-pressed',String(expanded));
      fields.scrollTop=0;
      longText.focus({preventScroll:true});
    });
    expand.setAttribute('aria-pressed','false');
    const descriptionHeader=elem('div','','heading');
    const descriptionActions=elem('div','','actions');
    if (visitFeatures.descriptionResearch) descriptionActions.append(button('联网查找资料',()=>{
      const values=Object.fromEntries(new FormData($('artifactForm')));
      openDescriptionResearch(values,{editor});
    }));
    descriptionActions.append(expand);
    descriptionHeader.append(elem('h3','文物说明'),descriptionActions);
    description.append(descriptionHeader,longText);
    editorFields.delete('description');
    const name=fieldGrid(['name']);
    name.classList.add('archive-name');
    for (const [title,keys] of [
      ['基本属性',['type','kind','material','original_function','dimensions','collection','catalog']],
      ['原件与复制品',['object_status','original_ref']],
      ['年代',['era_raw','scheme','period','phase','start','end']],
      ['出土与考古',['culture','arch_type','site','discovered']],
    ]) {
      const section=elem('section','','archive-field-section');
      section.append(elem('h3',title),fieldGrid(keys));
      attributes.append(section);
    }
    const more=elem('details','','archive-field-section');
    const inscription=elem('details','','archive-field-section');
    inscription.append(elem('summary','铭文'),fieldGrid(['inscription','inscription_reading']));
    inscription.open=Boolean(artifact.inscription || artifact.inscription_reading);
    more.append(elem('summary','更多属性与备注'),fieldGrid([...editorFields.keys()]));
    attributes.append(inscription,archiveSourceEditor(artifact.sources),more);
    primary.append(description,attributes);
    fields.replaceChildren(name,primary);
    const schemeField=fields.querySelector('[name=scheme]');
    const fillPeriods=()=>{
      const scheme=schemeField.value.trim();
      const presets=new Map(Object.entries(catalogData.schemes));
      const saved=new Map(Object.entries(catalogData.saved_periods || {}));
      const choices=new Set([
        ...(saved.get(scheme) || []),...(saved.get('') || []),
        ...(presets.get(scheme) || [...presets.values()].flat()),...[...saved.values()].flat(),
      ]);
      const placeholder=new Option('选择时期','');
      placeholder.disabled=true;
      periodChoices.replaceChildren(placeholder,...[...choices].map(value=>new Option(value,value)));
      periodChoices.value='';
    };
    schemeField.oninput=fillPeriods;
    fillPeriods();
    existing.onchange=()=>{
      fields.hidden=Boolean(existing.value);
      fields.querySelector('[name=name]').required=!existing.value;
    };
    fields.hidden=false;
    if (inline) {
      $('viewerArchiveEditor').append($('artifactForm'));
      setViewerDetails(true);
      $('archiveEditTitle').focus({preventScroll:true});
    } else {
      $('artifactEditor').showModal();
    }
    api('catalog').then(data=>{
      if (archiveEdit!==editor || !(inline ? $('visitViewer').open : $('artifactEditor').open)) return;
      if (JSON.stringify(catalogData.saved_periods)===JSON.stringify(data.saved_periods)) return;
      catalogData.saved_periods=data.saved_periods;
      fillPeriods();
    }).catch(()=>{});
  }

  function closeArtifactEditor(force=false) {
    if (!archiveEdit || (archiveEdit.saving && !force)) return;
    const {inline}=archiveEdit;
    archiveEdit=null;
    if (inline) {
      $('artifactEditor').append($('artifactForm'));
      setViewerDetails($('visitViewer').open && $('visitViewer').hasAttribute('data-details-open'));
      if ($('visitViewer').open) {
        $('photoDetails').querySelector('.edit-archive')?.focus({preventScroll:true});
      }
    } else {
      $('artifactEditor').close();
    }
  }
  $('cancelArtifactEdit').onclick=()=>closeArtifactEditor();
  $('visitViewer').addEventListener('cancel',event=>{
    if (!archiveEdit?.inline) return;
    event.preventDefault();
    closeArtifactEditor();
  });
  $('visitViewer').addEventListener('close',()=>{
    if (archiveEdit?.inline) closeArtifactEditor(true);
  });
  $('artifactEditor').addEventListener('cancel',event=>{
    if (archiveEdit?.saving) event.preventDefault();
  });
  $('artifactEditor').addEventListener('close',()=>{
    if (!$('artifactEditor').open && !archiveEdit?.inline) archiveEdit=null;
  });

  $('artifactForm').onsubmit=async event=>{
    event.preventDefault();
    const edit=archiveEdit;
    if (!edit || edit.saving) return;
    edit.saving=true;
    $('saveArtifactEdit').disabled=true;
    $('cancelArtifactEdit').disabled=true;
    $('archiveEditFields').inert=true;
    $('closeVisitViewer').disabled=edit.inline;
    const data=Object.fromEntries(new FormData(event.target));
    data.sources=[...event.target.querySelectorAll('.archive-source-row')].map(row=>({
      title:row.querySelector('[data-source-value=title]').value,
      url:row.querySelector('[data-source-value=url]').value,
      fields:[...row.querySelectorAll('input:checked')].map(input=>input.value),
    }));
    const {artifact,group}=edit;
    try {
      if(group?.mode==='draft') {
        const groups=group.draft.groups.map(item=>item.id===group.id ? {...item,name:data.name,fields:data} : item);
        const saved=await saveDraft({...group.draft,groups});
        if ($('visitReview').open) {
          review=saved;
          renderReview('档案草稿已保存。');
        }
      } else {
        if (group) await api('confirm',{visit:group.visit,group:group.id,revision:group.draft.revision,artifact:data.existing,fields:data});
        else await api('save-artifact',{id:artifact.id,fields:data});
        await reloadArchive();
        if ($('visitReview').open) {
          if (group) {
            review=structuredClone(current.draft);
            reviewedSelection.clear();
          }
          renderReview(group ? '本组已归档，可以继续调整照片。' : '文物档案已保存。');
        }
      }
      if (archiveEdit===edit) closeArtifactEditor(true);
    } catch(error){$('archiveEditError').textContent=error.message;}
    finally{
      edit.saving=false;
      $('saveArtifactEdit').disabled=false;
      $('cancelArtifactEdit').disabled=false;
      $('archiveEditFields').inert=false;
      $('closeVisitViewer').disabled=false;
    }
  };

  async function reloadArchive() {
    const version=route, id=pathVisit(), params=new URLSearchParams(location.search);
    const previous=$('visitViewer').open ? viewer : null;
    const archiveId=params.get('artifact');
    const catalog=await api('catalog');
    if (version!==route) return;
    catalogData=catalog;
    const archive=archiveId ? await api('artifact',undefined,{id:archiveId}) : null;
    if (id) {
      const detail=await api('detail',undefined,{id});
      if (version!==route) return;
      showDetail(detail);
    } else await showLibrary(params,version,{restore:true,catalog,record:archive});
    if (!previous || viewer!==previous || !$('visitViewer').open || version!==route) return;
    let context;
    if (previous.context.library) {
      const {id:aid,visitId}=previous.context.library;
      const record=aid===archiveId ? archive : await api('artifact',undefined,{id:aid});
      context=libraryPhotoContext(record,visitId);
    }
    if (!context?.photos.some(photo=>photo.id===previous.photo.id)) {
      context=await api('detail',undefined,{id:previous.photo.visit});
    }
    const selected=context.photos.find(photo=>photo.id===previous.photo.id);
    if (selected && version===route && viewer===previous && $('visitViewer').open) {
      showViewer(selected,context,previous.artifact);
    }
  }

  let descriptionLookup;

  function openDescriptionResearch(artifact,{draft,editor}={}) {
    const name=draft?.name || artifact.name || '';
    const group=draft || editor?.group?.draft.groups.find(item=>item.id===editor.group.id);
    const groupId=group?.name===name ? group.id : '';
    const artifactId=artifact.id || (editor?.artifact.name===name ? editor.artifact.id : '');
    const research=groupId ? current.research?.[groupId] : artifact.research || (artifactId && editor?.artifact.research);
    descriptionLookup={artifact,draft,editor,groupId,artifactId,results:research?.results || [],busy:false,manual:false};
    $('descriptionResearchTitle').textContent=name ? '查找资料 · '+name : '查找文物资料';
    const fields=$('descriptionSearch').elements;
    fields.keyword.value=[name,artifact.collection,artifact.catalog].filter(Boolean).join(' ').slice(0,160);
    fields.language.value='zh';
    $('descriptionSource').reset();
    $('descriptionResearchError').textContent='';
    $('searchDescription').disabled=false;
    $('readDescriptionSource').disabled=false;
    $('descriptionResults').inert=false;
    updateDescriptionSearchLinks();
    renderDescriptionResults(research);
    $('descriptionResearch').showModal();
  }

  function updateDescriptionSearchLinks() {
    const query=$('descriptionSearch').elements.keyword.value.trim();
    $('descriptionBaidu').href='https://www.baidu.com/s?'+new URLSearchParams({wd:query});
    $('descriptionBing').href='https://www.bing.com/search?'+new URLSearchParams({q:query});
  }

  function renderDescriptionResults(research) {
    const lookup=descriptionLookup;
    const result=lookup.results;
    const status=$('descriptionResearchStatus');
    if (result.length) status.textContent='找到 '+result.length+' 条候选。确认文物身份后可将摘要加入说明。';
    else if (research?.state==='pending') status.textContent='正在自动查找资料，可以继续整理照片。';
    else if (research?.state==='interrupted' || research?.state==='unavailable') status.textContent='自动检索暂未取得结果，可以重搜或读取馆方链接。';
    else if (lookup.manual || research?.state==='done') status.textContent='未找到匹配资料，可调整关键词或读取馆方链接。';
    else status.textContent='';
    $('descriptionResults').replaceChildren(...result.map(source=>{
      const item=elem('article','','box description-result');
      item.append(elem('h3',source.title),elem('p',source.summary || '这个来源没有可读取的摘要。','notes'));
      const actions=elem('div','','actions');
      const original=elem('a','查看原网页');
      original.href=source.url;
      original.target='_blank';
      original.rel='noopener noreferrer';
      actions.append(original);
      if (!source.loaded) actions.append(button('读取摘要',()=>readDescription(source.url,source)));
      if (source.summary) actions.append(button('加入说明',()=>addDescription(source),'primary'));
      item.append(actions);
      return item;
    }));
  }

  async function lookupDescription(action,body,accept) {
    const lookup=descriptionLookup;
    if (!lookup || lookup.busy) return;
    lookup.busy=true;
    lookup.manual=true;
    $('searchDescription').disabled=true;
    $('readDescriptionSource').disabled=true;
    $('descriptionResults').inert=true;
    $('descriptionResearchError').textContent='';
    $('descriptionResearchStatus').textContent='正在读取在线资料…';
    try {
      const result=await api(action,body);
      if (lookup!==descriptionLookup || !$('descriptionResearch').open) return;
      accept(lookup,result);
      renderDescriptionResults();
    } catch (error) {
      if (lookup!==descriptionLookup || !$('descriptionResearch').open) return;
      $('descriptionResearchStatus').textContent='';
      $('descriptionResearchError').textContent=error.message;
    } finally {
      if (lookup===descriptionLookup) {
        lookup.busy=false;
        $('searchDescription').disabled=false;
        $('readDescriptionSource').disabled=false;
        $('descriptionResults').inert=false;
      }
    }
  }

  function readDescription(url,original=null) {
    return lookupDescription('description-source',{url},(lookup,source)=>{
      const entry={...source,loaded:true};
      lookup.results=original ? lookup.results.map(row=>row===original ? entry : row)
        : [entry,...lookup.results.filter(row=>row.url!==source.url)];
    });
  }

  $('descriptionSearch').elements.keyword.oninput=updateDescriptionSearchLinks;
  $('descriptionSearch').onsubmit=event=>{
    event.preventDefault();
    const {keyword,language}=Object.fromEntries(new FormData(event.currentTarget));
    lookupDescription('description-search',{keyword,language},(lookup,data)=>{lookup.results=data.results;});
  };
  $('descriptionSource').onsubmit=event=>{
    event.preventDefault();
    readDescription(event.currentTarget.elements.url.value.trim());
  };

  function addDescription(source) {
    const {draft,artifact,editor}=descriptionLookup;
    $('descriptionResearch').close();
    if (editor!==archiveEdit || !editor) {
      if (draft) openDraftEditor(draft);
      else openArtifactEditor(artifact);
    }
    const input=$('artifactForm').elements.description;
    if (!input.value.split('\n').includes(source.url)) {
      input.value=[input.value.trimEnd(),source.summary+'\n来源：'+source.title+'\n'+source.url].filter(Boolean).join('\n\n');
    }
    input.focus();
  }

  const libraryFilterGroups=[
    ['年代',['period','phase','scheme']],
    ['考古文化与遗址',['culture','arch_type','site']],
    ['文物类别与材质',['type','kind','material']],
    ['馆藏与展品',['collection','object_status']],
  ];
  const libraryFacets=libraryFilterGroups.flatMap(([,keys])=>keys);
  const facetParents={period:['scheme'],phase:['scheme','period'],arch_type:['culture'],kind:['type']};
  let librarySearch, filterDraft, activeLibraryArchive, libraryPreviewRequest=0;

  function libraryPhaseRank(value) {
    const rank=['早期','中期','晚期'].indexOf(value);
    return rank===-1 ? 3 : rank;
  }

  function readLibrarySearch(params) {
    const filters=new Map(libraryFacets.map(key=>[key,new Set(params.getAll(key))]));
    return {filters,query:(params.get('q') || '').slice(0,160),sort:params.get('sort')==='era' ? 'era' : 'recent'};
  }

  function libraryHref(id='') {
    const {query,sort,filters}=librarySearch;
    const params=new URLSearchParams({library:'1'});
    if (id) params.set('artifact',id);
    if (query.trim()) params.set('q',query.trim());
    if (sort==='era') params.set('sort',sort);
    for (const [key,values] of filters) for (const value of values) params.append(key,value);
    return '/visits?'+params;
  }

  function libraryMatches(filters) {
    const terms=librarySearch.query.trim().toLowerCase().split(/\s+/).filter(Boolean);
    const active=[...filters].filter(([,values])=>values.size);
    return catalogData.items.filter(item=>{
      if (!active.every(([key,values])=>values.has(item[key]))) return false;
      const words=[item.name,item.kind,item.site].filter(Boolean).join(' ').toLowerCase();
      return terms.every(term=>words.includes(term));
    });
  }

  function facetOptions(key,filters) {
    const parents=(facetParents[key] || []).filter(parent=>filters.get(parent).size);
    const values=parents.length ? [...new Set(catalogData.items
      .filter(item=>parents.every(parent=>filters.get(parent).has(item[parent])))
      .map(item=>item[key]).filter(Boolean))] : [...(catalogData.options[key] || [])];
    if (key==='phase') return values.sort((a,b)=>libraryPhaseRank(a)-libraryPhaseRank(b) || a.localeCompare(b,'zh-CN'));
    if (key==='period') {
      const years=catalogData.period_years;
      return values.sort((a,b)=>((years[a] || Infinity)-(years[b] || Infinity)) || a.localeCompare(b,'zh-CN'));
    }
    return values.sort((a,b)=>a.localeCompare(b,'zh-CN'));
  }

  function pruneDependentFacets(filters) {
    for (const key of Object.keys(facetParents)) {
      const allowed=new Set(facetOptions(key,filters));
      for (const value of filters.get(key)) if (!allowed.has(value)) filters.get(key).delete(value);
    }
  }

  function renderFilterDialog() {
    for (const [title,keys] of libraryFilterGroups) {
      const group=$('libraryFilterGroups').querySelector('[data-facet-group="'+keys[0]+'"]');
      const count=keys.reduce((total,key)=>total+filterDraft.get(key).size,0);
      group.querySelector('summary').textContent=count ? title+'（'+count+'）' : title;
      for (const field of group.querySelectorAll('fieldset')) {
        const key=field.dataset.facet, choices=field.querySelector('.library-facet-options');
        const values=facetOptions(key,filterDraft);
        const active=filterDraft.get(key);
        const displayed=[...new Set([...values,...active])];
        choices.replaceChildren(...displayed.map(value=>checkField(key,value,value,active.has(value))));
        if (!displayed.length) choices.append(elem('p','暂无可选值','muted'));
      }
    }
    $('applyLibraryFilters').textContent='查看 '+libraryMatches(filterDraft).length+' 件文物';
  }

  $('openLibraryFilters').onclick=()=>{
    filterDraft=new Map([...librarySearch.filters].map(([key,values])=>[key,new Set(values)]));
    const labels=new Map(catalogData.fields);
    const groups=$('libraryFilterGroups');
    groups.replaceChildren(...libraryFilterGroups.map(([title,keys],index)=>{
      const group=elem('details','','library-filter-group');
      group.dataset.facetGroup=keys[0];
      group.open=index===0 || keys.some(key=>filterDraft.get(key).size);
      group.append(elem('summary',title));
      for (const key of keys) {
        const field=elem('fieldset');
        field.dataset.facet=key;
        field.append(elem('legend',labels.get(key)),elem('div','','library-facet-options'));
        group.append(field);
      }
      return group;
    }));
    renderFilterDialog();
    $('libraryFilterDialog').showModal();
  };
  $('libraryFilterGroups').onchange=event=>{
    const field=event.target;
    const {name,value,checked}=field;
    const active=filterDraft.get(name);
    if (checked) active.add(value);
    else active.delete(value);
    pruneDependentFacets(filterDraft);
    const scroll=$('libraryFilterGroups').scrollTop;
    renderFilterDialog();
    const options=$('libraryFilterGroups').querySelector('[data-facet="'+name+'"]');
    [...options.querySelectorAll('input')].find(input=>input.value===value)?.focus({preventScroll:true});
    $('libraryFilterGroups').scrollTop=scroll;
  };
  $('resetLibraryFilters').onclick=()=>{
    for (const values of filterDraft.values()) values.clear();
    renderFilterDialog();
  };
  $('applyLibraryFilters').onclick=()=>{
    librarySearch.filters=filterDraft;
    $('libraryFilterDialog').close();
    updateLibraryResults();
  };

  function updateLibraryResults() {
    history.replaceState(null,'',libraryHref());
    renderLibraryResults();
  }
  $('libraryQuery').oninput=event=>{
    if (!event.isComposing) {
      librarySearch.query=event.target.value;
      updateLibraryResults();
    }
  };
  $('libraryQuery').oncompositionend=()=>{
    librarySearch.query=$('libraryQuery').value;
    updateLibraryResults();
  };
  $('librarySort').onchange=()=>{
    librarySearch.sort=$('librarySort').value;
    updateLibraryResults();
  };

  function libraryLink(label,href,action,className='') {
    const link=elem('a',label,className);
    link.href=href;
    link.onclick=event=>{
      if (event.button || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
      event.preventDefault();
      action();
    };
    return link;
  }

  function libraryPhotoImage(id,thumb='gallery') {
    const image=document.createElement('img');
    image.src=url('photo',{id,thumb});
    image.loading='lazy';
    image.alt='';
    return image;
  }

  function libraryPhotoButton(id,label,action,className) {
    const control=button('',action,'library-photo-open '+className);
    control.dataset.libraryPhoto=id;
    control.setAttribute('aria-label','查看大图 · '+label);
    control.append(libraryPhotoImage(id),elem('span','查看大图','library-photo-action'));
    return control;
  }

  function openLibraryArtifact(id,href) {
    history.scrollRestoration='manual';
    history.replaceState({libraryScroll:window.scrollY,libraryCard:id},'');
    history.pushState({fromLibrary:true},'',href);
    openRoute();
  }

  async function openLibraryCover(item,trigger) {
    const request=++libraryPreviewRequest, version=route;
    try {
      const record=await api('artifact',undefined,{id:item.id});
      if (request!==libraryPreviewRequest || version!==route || !trigger.isConnected) return;
      const context=libraryPhotoContext(record);
      const photo=context.photos[0];
      if (photo) showViewer(photo,context,record.artifact,trigger);
    } catch (error) {
      if (version===route && request===libraryPreviewRequest) pageError(error);
    }
  }

  function renderLibraryResults() {
    const labels=new Map(catalogData.fields), criteria=$('libraryCriteria');
    const chips=[...librarySearch.filters].flatMap(([key,values])=>[...values].map(value=>
      button(labels.get(key)+' · '+value+' ×',()=>{
        values.delete(value);
        pruneDependentFacets(librarySearch.filters);
        updateLibraryResults();
        $('openLibraryFilters').focus();
      },'library-chip')));
    const filterButton=$('openLibraryFilters');
    filterButton.textContent=chips.length ? '筛选（'+chips.length+'）' : '筛选';
    const filtered=chips.length || librarySearch.query.trim();
    if (filtered) chips.push(button('清空条件',()=>{
      librarySearch=readLibrarySearch(new URLSearchParams({sort:librarySearch.sort}));
      $('libraryQuery').value='';
      updateLibraryResults();
      $('libraryQuery').focus();
    },'quiet'));
    criteria.replaceChildren(...chips);
    criteria.hidden=!chips.length;
    const matches=libraryMatches(librarySearch.filters);
    const recent=(a,b)=>(b.latest_visit_date || '').localeCompare(a.latest_visit_date || '');
    const year=item=>Number(item.start || item.end) || catalogData.period_years[item.period] || Infinity;
    const phase=item=>libraryPhaseRank(item.phase?.replace(item.period || '',''));
    if (librarySearch.sort==='era') matches.sort((a,b)=>(year(a)-year(b)) ||
      (year(a)===year(b) && year(a)!==Infinity ? phase(a)-phase(b) : 0) || recent(a,b));
    else matches.sort(recent);
    $('libraryCount').textContent=matches.length+' 件文物';
    const content=$('libraryContent');
    if (!matches.length) {
      content.replaceChildren(elem('p',filtered ? '没有符合当前条件的文物。' : '归档文物分组后，即可在这里跨馆查看。','empty'));
      return;
    }
    const list=elem('div','','library-list');
    for (const item of matches) {
      const card=elem('article','','library-card');
      const href=libraryHref(item.id);
      const title=libraryLink(item.name,href,()=>openLibraryArtifact(item.id,href),'library-card-title');
      title.dataset.libraryArtifact=item.id;
      if (item.cover) card.append(libraryPhotoButton(item.cover,item.name,event=>openLibraryCover(item,event.currentTarget),'library-cover'));
      else card.append(elem('div','暂无照片','library-cover library-no-photo'));
      const caption=elem('div','','library-card-caption');
      caption.append(title);
      const summary=[eraLabel(item),item.type].filter(Boolean).join(' · ');
      if (summary) caption.append(elem('p',summary));
      if (item.collection) caption.append(elem('p',item.collection,'muted'));
      if (item.photo_count) {
        const photos=item.only_labels ? '仅有展签照' : item.photo_count+' 张照片';
        caption.append(elem('p',photos+' · '+item.visits.length+' 次参观','muted'));
      }
      card.append(caption);
      list.append(card);
    }
    content.replaceChildren(list);
  }

  function libraryPhotoContext(record,visitId='') {
    const entry=record.records.find(item=>item.visit.id===visitId);
    const photos=(entry ? [entry] : record.records).flatMap(item=>item.photos);
    const cover=catalogData.items.find(item=>item.id===record.artifact.id)?.cover;
    const selected=photos.findIndex(photo=>photo.id===cover);
    if (selected>0) photos.unshift(...photos.splice(selected,1));
    return {photos,records:record.records,library:{id:record.artifact.id,visitId:entry?.visit.id || ''}};
  }

  function libraryVisitOf(photo,context) {
    return context.records?.find(entry=>entry.visit.id===photo.visit)?.visit || context.visit;
  }

  function renderLibraryArchive(record,restore=false) {
    const {artifact,records}=record;
    if (activeLibraryArchive?.id!==artifact.id) activeLibraryArchive={id:artifact.id,visitId:'',photoId:''};
    const view=activeLibraryArchive;
    const allPhotos=libraryPhotoContext(record);
    const context=view.visitId ? libraryPhotoContext(record,view.visitId) : allPhotos;
    view.visitId=context.library.visitId;
    const photo=context.photos.find(item=>item.id===view.photoId) || context.photos[0];
    view.photoId=photo?.id || '';
    $('libraryTitle').textContent=artifact.name;
    const actions=archiveActions(artifact,allPhotos);
    actions[1].disabled=!allPhotos.photos.length;
    $('libraryArchiveActions').replaceChildren(...actions);
    const content=$('libraryContent');
    const archive=archivePanel(artifact,allPhotos,{compact:true,overview:false});
    archive.querySelector('.archive-details').open=restore && Boolean(content.querySelector('.archive-details[open]'));
    const columns=elem('div','','library-archive-grid');
    const gallery=elem('section','','library-gallery');
    gallery.setAttribute('aria-label','文物照片');
    if (records.length>1) {
      const scope=elem('label','照片范围','library-photo-scope');
      const select=document.createElement('select');
      select.replaceChildren(new Option('全部参观（'+allPhotos.photos.length+' 张）',''),...records.map(entry=>
        new Option(visitName(entry.visit)+' · '+entry.visit.date,entry.visit.id)));
      select.value=view.visitId;
      select.onchange=()=>{
        view.visitId=select.value;
        renderLibraryArchive(record,true);
        content.querySelector('.library-photo-scope select').focus({preventScroll:true});
      };
      scope.append(select);
      gallery.append(scope);
    }
    if (photo) {
      const name=photoDisplayName(photo,context,artifact.name);
      const figure=elem('figure');
      figure.append(libraryPhotoButton(photo.id,name,event=>showViewer(photo,context,artifact,event.currentTarget),'library-hero-photo'));
      const labelOnly=context.photos.every(item=>item.role==='展签');
      figure.append(elem('figcaption',[name,labelOnly ? '仅有展签照' : photo.role!==name ? photo.role : ''].filter(Boolean).join(' · ')));
      gallery.append(figure);
      if (context.photos.length>1) {
        const thumbs=elem('div','','library-photo-strip');
        thumbs.setAttribute('aria-label','切换文物照片');
        for (const item of context.photos) {
          const thumb=button('',()=>{
            view.photoId=item.id;
            renderLibraryArchive(record,true);
            content.querySelector('.library-photo-strip [aria-pressed=true]').focus({preventScroll:true});
          });
          thumb.setAttribute('aria-label',photoDisplayName(item,context,artifact.name));
          thumb.setAttribute('aria-pressed',String(item.id===photo.id));
          thumb.append(libraryPhotoImage(item.id,1));
          thumbs.append(thumb);
        }
        gallery.append(thumbs);
      }
    } else gallery.append(elem('p','暂无关联照片。','empty'));
    const overview=elem('section','','library-archive-overview');
    const fields=catalogData.fields.filter(([key])=>key!=='description' && artifact[key] && catalogData.pinned.includes(key));
    if (fields.length) overview.append(elem('h2','基本资料'),archiveOverview(artifact,fields,'facts'));
    if (artifact.description) {
      overview.append(elem('h3','文物说明'),elem('p',artifact.description,'library-description'));
    }
    if (photo) {
      const source=libraryVisitOf(photo,context);
      const provenance=elem('div','','library-provenance');
      provenance.append(elem('h3','拍摄出处'),elem('p',visitName(source)+' · '+source.date,'muted'),
        libraryLink('查看这次参观','/visits?visit='+encodeURIComponent(source.id),()=>navigate(source.id)));
      overview.append(provenance);
    }
    columns.append(gallery);
    if (overview.childElementCount) columns.append(overview);
    else columns.classList.add('library-gallery-only');
    content.replaceChildren(columns,archive);
  }

  $('libraryBack').onclick=event=>{
    if (event.button || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    if (history.state?.fromLibrary) history.back();
    else {
      history.replaceState(null,'',libraryHref());
      openRoute();
    }
  };

  async function showLibrary(params,version,{restore=false,catalog=null,record=null}={}) {
    const id=params.get('artifact');
    if (!restore) {
      librarySearch=readLibrarySearch(params);
      $('libraryToolbar').hidden=true;
      $('libraryArchiveActions').hidden=true;
      $('libraryBack').hidden=!id;
      $('libraryBack').href=libraryHref();
      $('libraryTitle').textContent=id ? '文物档案' : '跨馆文物库';
      $('libraryContent').replaceChildren(elem('p','正在加载…','muted'));
    }
    const [data,archive]=await Promise.all([
      catalog || api('catalog'),id && (record || api('artifact',undefined,{id})),
    ]);
    if (version!==route) return;
    catalogData=data;
    librarySearch=readLibrarySearch(params);
    $('libraryToolbar').hidden=Boolean(id);
    $('libraryBack').hidden=!id;
    $('libraryBack').href=libraryHref();
    $('libraryArchiveActions').hidden=!id;
    if (id) renderLibraryArchive(archive,restore);
    else {
      $('libraryTitle').textContent='跨馆文物库';
      $('libraryQuery').value=librarySearch.query;
      $('librarySort').value=librarySearch.sort;
      renderLibraryResults();
    }
    if (!restore) {
      history.scrollRestoration='manual';
      window.scrollTo(0,id ? 0 : history.state?.libraryScroll || 0);
      if (!id && history.state?.libraryCard) {
        $('libraryContent').querySelector('[data-library-artifact="'+CSS.escape(history.state.libraryCard)+'"]')?.focus({preventScroll:true});
      }
    }
  }

  let libraryViewerOrigin;
  function showViewer(photo,context,preferred=null,trigger=document.activeElement) {
    const ids=new Set(photo.artifacts);
    const linked=(context.artifacts || catalogData.items).filter(item=>ids.has(item.id));
    const artifact=linked.find(item=>item.id===preferred?.id) || linked[0];
    const opening=!$('visitViewer').open;
    const changed=viewer?.photo.id!==photo.id || opening;
    viewer={photo,context,artifact};
    const title=artifact?.name || photoDisplayName(photo,context);
    $('viewerTitle').textContent=title;
    $('viewerMeta').textContent=[...new Set([photo.name,photo.role,photo.captured?.slice(0,10)]
      .filter(value=>value && value!==title))].join(' · ');
    const name=photoDisplayName(photo,context,artifact?.name);
    if (changed) loadViewerPhoto(photo.id,name);
    else $('zoomPhoto').alt=name;
    renderViewer();
    if (opening) {
      libraryViewerOrigin=context.library && {trigger,photo:photo.id,route};
      setViewerDetails(false);
      $('visitViewer').showModal();
      $('relatedPhotos').querySelector('[aria-pressed=true]')?.scrollIntoView({block:'nearest',inline:'nearest'});
    }
  }
  $('visitViewer').addEventListener('close',()=>{
    const origin=libraryViewerOrigin;
    libraryViewerOrigin=null;
    if (origin?.route!==route) return;
    const target=origin.trigger?.isConnected ? origin.trigger : $('libraryContent').querySelector(
      '[data-library-photo="'+CSS.escape(origin.photo)+'"]');
    (target || ($('libraryBack').hidden ? $('libraryQuery') : $('libraryBack'))).focus({preventScroll:true});
  });

  function setViewerDetails(open) {
    const editing=Boolean(archiveEdit?.inline);
    $('visitViewer').toggleAttribute('data-details-open',open);
    $('photoDetails').hidden=!open || editing;
    $('viewerArchiveEditor').hidden=!open || !editing;
    const toggle=$('togglePhotoDetails');
    toggle.textContent=open ? '收起档案' : editing ? '继续编辑' : '照片与档案';
    toggle.setAttribute('aria-expanded',String(open));
    $('editViewerArchive').hidden=open || editing || !viewer?.artifact;
    if ($('visitViewer').open) applyZoom();
  }
  $('editViewerArchive').onclick=()=>openArtifactEditor(viewer.artifact);
  $('togglePhotoDetails').onclick=()=>setViewerDetails(!$('visitViewer').hasAttribute('data-details-open'));

  function stepViewer(offset) {
    const {related,position,context,artifact}=viewer;
    const next=related[position+offset];
    if (next) showViewer(next,context,artifact);
  }
  $('previousVisitPhoto').onclick=()=>stepViewer(-1);
  $('nextVisitPhoto').onclick=()=>stepViewer(1);
  $('visitViewer').addEventListener('keydown',event=>{
    if (!['ArrowLeft','ArrowRight'].includes(event.key) || event.target.closest('input,textarea,select,[contenteditable]')) return;
    event.preventDefault();
    stepViewer(event.key==='ArrowLeft' ? -1 : 1);
  });

  function renderViewer() {
    const {photo,context,artifact}=viewer;
    const visit=libraryVisitOf(photo,context);
    const scene=sceneOf(photo,context);
    const info=$('photoDetails');
    const photoRecord=elem('section','','photo-record');
    const heading=elem('div','','heading');
    const actions=elem('div','','actions');
    actions.append(button('编辑照片',openPhotoEditor),button('关联文物',openRelations));
    heading.append(elem('h3','照片详情'),actions);
    photoRecord.append(heading,facts([
      ['照片名称',photo.name || artifact?.name || inheritedPhotoName(photo,context)],['照片角色',photo.role],['拍摄时间',photo.captured?.replace('T',' ')],
      ['场景分组',scene?.name],['场景分类',scene?.category],
      ['场景年代',scene && eraLabel(scene.era || {})],
      ['时间来源',photo.time_source],['原始文件名',photo.original],
      ['原图尺寸',photo.width+' × '+photo.height],['拍摄出处',visitName(visit)+' · '+visit.date],
    ]));
    for(const [label,value] of [['照片说明',photo.description],['备注',photo.meta.notes]]){
      if(value)photoRecord.append(elem('h3',label),elem('p',value,'notes'));
    }
    info.replaceChildren(photoRecord);
    const linked=catalogData.items.filter(item=>photo.artifacts.includes(item.id));
    const archiveRecord=elem('section','','photo-record');
    if(linked.length>1){
      const label=elem('label','查看关联文物');
      const picker=document.createElement('select');
      picker.replaceChildren(...linked.map(item=>new Option(item.name,item.id)));
      picker.value=artifact?.id ?? linked[0].id;
      picker.onchange=()=>{viewer.artifact=linked.find(item=>item.id===picker.value);renderViewer();};
      label.append(picker);
      archiveRecord.append(label);
    }
    if(artifact) archiveRecord.append(elem('h3','所属文物 · '+artifact.name),archivePanel(artifact,context));
    else if(!scene) archiveRecord.append(elem('p','本张照片暂无关联文物。','muted'));
    if(archiveRecord.children.length) info.append(archiveRecord);
    if(hasRecognition(photo) || context.draft?.groups.some(group=>group.anchor===photo.id)){
      const raw=elem('details');
      raw.append(elem('summary',scene?.category==='展览展牌'?'此图展牌文字':'此图展签文字'),recognitionPanel(photo));
      info.append(raw);
    }
    let related=context.photos;
    if (artifact) related=related.filter(item=>item.artifacts.includes(artifact.id));
    if (scene) related=related.filter(item=>{
      const candidate=sceneOf(item,context);
      return candidate?.name===scene.name && candidate.category===scene.category;
    });
    const position=related.findIndex(item=>item.id===photo.id);
    viewer.related=related;
    viewer.position=position;
    $('previousVisitPhoto').disabled=position<=0;
    $('nextVisitPhoto').disabled=position>=related.length-1;
    $('visitPhotoPosition').textContent=(position+1)+' / '+related.length;
    $('visitPhotoNavigation').hidden=related.length<2;
    $('relatedPhotos').hidden=related.length<2;
    $('relatedPhotos').setAttribute('aria-label',artifact || scene ? '同组照片' : '本次参观照片');
    $('relatedPhotos').replaceChildren(...related.map((item,index)=>{
      const thumbnail=button('',()=>showViewer(item,context,artifact));
      thumbnail.setAttribute('aria-pressed',String(item.id===photo.id));
      thumbnail.setAttribute('aria-label','查看第 '+(index+1)+' 张照片');
      const img=document.createElement('img');
      img.src=url('photo',{id:item.id,thumb:1});img.loading='lazy';img.alt='';
      thumbnail.append(img,elem('span',photoDisplayName(item,context,artifact?.name)));
      return thumbnail;
    }));
    $('relatedPhotos').querySelector('[aria-pressed=true]')?.scrollIntoView({block:'nearest',inline:'nearest'});
  }

  function openPhotoEditor() {
    const {photo,context,artifact}=viewer, fields=$('photoForm').elements;
    for(const key of ['name','role','description']) fields[key].value=photo[key] || '';
    fields.name.placeholder=artifact?.name || inheritedPhotoName(photo,context) || photo.original;
    fields.notes.value=photo.meta.notes || '';
    $('photoRoles').replaceChildren(...catalogData.photo_roles.map(role=>new Option(role)));
    const scene=sceneOf(photo,context);
    const editingScene=!photo.artifacts.length && !context.draft?.groups.some(group=>group.photos.includes(photo.id));
    for(const field of [fields.scene_category,fields.scene_name]){
      field.disabled=!editingScene;
      field.closest('label').hidden=!editingScene;
    }
    fields.scene_category.replaceChildren(new Option('选择分类',''),...catalogData.scene_categories.map(category=>new Option(category)));
    fields.scene_category.value=scene?.category || '';
    fields.scene_name.value=scene?.name || '';
    const eraEditor=$('sceneEraEditor');
    eraEditor.hidden=!editingScene;
    eraEditor.open=Boolean(scene?.era);
    for (const input of eraEditor.querySelectorAll('input')) {
      input.disabled=!editingScene;
      input.value=scene?.era?.[input.name.slice(6)] || '';
    }
    const choices=sceneGroups(context.photos.filter(item=>sceneOf(item,context)));
    function showSceneNames() {
      $('sceneNames').replaceChildren(...choices.filter(item=>item.category===fields.scene_category.value)
        .map(item=>new Option(item.name)));
    }
    fields.scene_category.onchange=showSceneNames;
    showSceneNames();
    $('photoEditError').textContent='';
    $('photoEditor').showModal();
  }
  $('photoForm').onsubmit=async event=>{
    event.preventDefault();
    try {
      const data=Object.fromEntries(new FormData(event.target));
      if ('scene_name' in data) {
        data.scene_era={};
        for (const input of $('sceneEraEditor').querySelectorAll('input')) {
          data.scene_era[input.name.slice(6)]=data[input.name];
          delete data[input.name];
        }
      }
      await api('save-photo',{id:viewer.photo.id,...data});
      $('photoEditor').close();
      await reloadArchive();
      if($('visitReview').open)renderReview();
    }catch(error){$('photoEditError').textContent=error.message;}
  };

  function openRelations() {
    const list=$('relationOptions');
    list.replaceChildren(...catalogData.items.map(item=>checkField('artifacts',item.id,
      [item.name,item.period,item.collection].filter(Boolean).join(' · '),viewer.photo.artifacts.includes(item.id))));
    if(!list.children.length)list.append(elem('p','可先确认一个分组以建立文物档案。','muted'));
    $('relationError').textContent='';
    $('relationEditor').showModal();
  }
  $('relationForm').onsubmit=async event=>{
    event.preventDefault();
    try {
      await api('set-links',{photo:viewer.photo.id,artifacts:new FormData(event.target).getAll('artifacts')});
      $('relationEditor').close();
      viewer.artifact=null;
      await reloadArchive();
      if($('visitReview').open) {
        review=structuredClone(current.draft);
        reviewedSelection.clear();
        renderReview();
      }
    }catch(error){$('relationError').textContent=error.message;}
  };

  function checkField(name,value,label,checked) {
    const wrapper=elem('label','','checkbox');
    const input=document.createElement('input');
    input.type='checkbox';input.name=name;input.value=value;input.checked=checked;
    wrapper.append(input,document.createTextNode(label));
    return wrapper;
  }
  function openPinned() {
    const options=$('pinnedOptions');
    options.replaceChildren();
    for (const [key,label] of catalogData.fields) {
      if (!catalogData.pinnable.includes(key)) continue;
      const option=checkField('fields',key,label,catalogData.pinned.includes(key));
      if (key==='description') {
        option.classList.add('pinned-description-option');
        options.prepend(option);
      } else {
        options.append(option);
      }
    }
    $('pinnedError').textContent='';
    $('pinnedEditor').showModal();
  }
  $('pinnedForm').onsubmit=async event=>{
    event.preventDefault();
    try {
      await api('set-pinned',{fields:new FormData(event.target).getAll('fields')});
      $('pinnedEditor').close();
      await reloadArchive();
    }catch(error){$('pinnedError').textContent=error.message;}
  };

  let zoom=1, panX=0, panY=0, dragging;
  const stage=$('photoStage');
  const viewerDialog=$('visitViewer');
  const zoomButtons=stage.parentElement.querySelectorAll('.viewer-zoom button');
  async function loadViewerPhoto(id,name) {
    const image=document.createElement('img');
    image.id='zoomPhoto';
    image.alt=name;
    image.hidden=true;
    $('zoomPhoto').replaceWith(image);
    const status=$('photoLoadStatus');
    status.textContent='正在加载图片…';
    zoomButtons.forEach(control=>{control.disabled=true;});
    fitPhoto();
    image.src=url('photo',{id});
    try {
      await image.decode();
    } catch {
      if (viewerDialog.open && $('zoomPhoto')===image) status.textContent='图片加载失败，请重新打开重试。';
      return;
    }
    if (!viewerDialog.open || $('zoomPhoto')!==image) return;
    image.hidden=false;
    status.textContent='';
    zoomButtons.forEach(control=>{control.disabled=false;});
    applyZoom();
  }
  viewerDialog.addEventListener('close',()=>{
    if (viewerDialog.open) return;
    const image=$('zoomPhoto');
    image.hidden=true;
    image.removeAttribute('src');
  });
  new ResizeObserver(()=>{if ($('visitViewer').open) applyZoom();}).observe(stage);
  function applyZoom() {
    const extra=Math.max(0,zoom-1);
    const image=$('zoomPhoto');
    const limitX=Math.max(0,(image.offsetWidth*zoom-stage.clientWidth)/2);
    const limitY=Math.max(0,(image.offsetHeight*zoom-stage.clientHeight)/2);
    panX=extra?Math.max(-limitX,Math.min(limitX,panX)):0;
    panY=extra?Math.max(-limitY,Math.min(limitY,panY)):0;
    image.style.transform='translate(-50%, -50%) translate('+panX+'px, '+panY+'px) scale('+zoom+')';
    stage.toggleAttribute('data-pannable',zoom>1);
    $('photoPercent').value=Math.round(zoom*100)+'%';
  }
  function fitPhoto(){zoom=1;panX=panY=0;applyZoom();}
  function scalePhoto(factor,point){
    const next=Math.max(.4,Math.min(6,zoom*factor));
    if(point && next!==zoom){
      const bounds=stage.getBoundingClientRect();
      const x=point.clientX-bounds.left-bounds.width/2, y=point.clientY-bounds.top-bounds.height/2;
      panX=x-(x-panX)*next/zoom;panY=y-(y-panY)*next/zoom;
    }
    zoom=next;applyZoom();
  }
  $('photoFit').onclick=fitPhoto;
  $('photoZoomIn').onclick=()=>scalePhoto(1.25);
  $('photoZoomOut').onclick=()=>scalePhoto(1/1.25);
  stage.addEventListener('wheel',event=>{
    if(!event.deltaY || $('zoomPhoto').hidden)return;
    event.preventDefault();scalePhoto(event.deltaY<0?1.15:1/1.15,event);
  },{passive:false});
  stage.onpointerdown=event=>{
    if(zoom<=1 || event.button!==0 || dragging)return;
    dragging={id:event.pointerId,x:event.clientX-panX,y:event.clientY-panY};
    stage.setPointerCapture(event.pointerId);
    stage.classList.add('dragging');
  };
  stage.onpointermove=event=>{
    if(dragging?.id!==event.pointerId)return;
    panX=event.clientX-dragging.x;panY=event.clientY-dragging.y;applyZoom();
  };
  stage.onlostpointercapture=()=>{dragging=null;stage.classList.remove('dragging');};

  let transfer, targetRequest=0;
  async function openTransfer(artifact,context) {
    const photos=context.photos.filter(photo=>photo.artifacts.includes(artifact.id));
    if (!photos.length) return;
    transfer={id:artifact.id,photos:photos.map(photo=>({photo,checked:photo.role!=='展签'}))};
    $('transferTitle').textContent='加入图鉴项目 · '+artifact.name;
    $('transferError').textContent='';
    $('transferStatus').textContent='';
    const project=$('transferForm').elements.project;
    try {
      const response=await fetch('/api/projects');
      const projects=await response.json();
      if(!response.ok)throw Error(projects.error || response.statusText);
      project.replaceChildren(new Option('选择项目',''),...projects.map(item=>new Option(item.name,item.id)));
      $('transferForm').elements.target.replaceChildren(new Option('请选择项目',''));
      $('transferForm').querySelector('[type=submit]').disabled=false;
      renderTransfer();
      $('transferDialog').showModal();
    } catch(error) { pageError(error); }
  }
  $('transferForm').elements.project.onchange=async()=>{
    const project=$('transferForm').elements.project.value;
    const target=$('transferForm').elements.target;
    const request=++targetRequest;
    target.replaceChildren(new Option(project?'正在读取文物…':'请选择项目',''));
    $('transferError').textContent='';
    if(!project)return;
    try {
      const rows=await api('targets',undefined,{project});
      if(request!==targetRequest)return;
      target.replaceChildren(new Option('选择文物条目',''),...rows.map(item=>new Option(item.id+' · '+item.name,item.id)));
    } catch(error) { if(request===targetRequest)$('transferError').textContent=error.message; }
  };
  function renderTransfer(){
    const list=$('transferPhotos');
    list.replaceChildren(...transfer.photos.map((row,index)=>{
      const {photo}=row;
      const item=elem('li','','source-row'), img=document.createElement('img');
      img.src=url('photo',{id:photo.id,thumb:1});img.alt='';
      const label=checkField('photo',photo.id,photo.name || photo.role || photo.original,row.checked);
      label.querySelector('input').onchange=event=>{row.checked=event.target.checked;};
      const controls=elem('div','','actions');
      for(const [offset,title] of [[-1,'上移'],[1,'下移']]){
        const move=button(title,()=>{
          [transfer.photos[index],transfer.photos[index+offset]]=[transfer.photos[index+offset],transfer.photos[index]];
          renderTransfer();
          list.children[index+offset].querySelector('button:not(:disabled)')?.focus();
        });
        move.disabled=!transfer.photos[index+offset];
        controls.append(move);
      }
      item.append(img,label,controls);
      return item;
    }));
  }
  $('transferForm').onsubmit=async event=>{
    event.preventDefault();
    const photos=transfer.photos.filter(row=>row.checked).map(row=>row.photo.id);
    if(!photos.length){$('transferError').textContent='请选择要加入的照片。';return;}
    const submit=event.submitter || event.target.querySelector('[type=submit]');
    submit.disabled=true;
    $('transferError').textContent='';
    $('transferStatus').textContent='正在校验原图并加入项目…';
    try {
      const fields=event.target.elements;
      const result=await api('to-project',{artifact:transfer.id,photos,project:fields.project.value,target:fields.target.value});
      $('transferStatus').textContent='已加入 '+result.new_images+' 张，跳过重复照片 '+result.duplicates+' 张。';
    }catch(error){$('transferStatus').textContent='';$('transferError').textContent=error.message;}
    finally{submit.disabled=false;}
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
        const jpegWarnings = job.files.filter(file => ['imported','reused'].includes(file.state) && file.error).length;
        const reused = job.files.filter(file => file.state === 'reused').length;
        const trashFailed = job.files.filter(file => file.trash.startsWith('回收失败')).length;
        const box = elem('details','','box import-job');
        box.dataset.job = job.id;
        box.open = opened.has(job.id) || ['running','queued'].includes(job.state);
        const label = job.state==='interrupted' ? '导入已中断' : job.state==='done' ? '导入已结束' : '正在导入';
        const jpegStatus=jpegWarnings?' · JPEG 准备失败 '+jpegWarnings:'';
        box.append(elem('summary',label+' · '+done+' / '+job.files.length+' 张 · 复用 '+reused+' · 失败 '+failed+jpegStatus+' · 回收失败 '+trashFailed));
        const progress = document.createElement('progress');
        progress.max = job.files.length;
        progress.value = done;
        progress.setAttribute('aria-label','本批照片导入进度');
        box.append(progress,elem('p',job.source,'muted'));
        if (job.error) box.append(elem('p',job.error,'error'));
        if (job.state==='interrupted' || failed && job.state==='done') {
          box.append(button('继续或重试失败项',async () => {
            if (job.trash && !confirm('继续入库后，将按本批设置把成功校验的源文件移入废纸篓。')) return;
            try { await api('resume',{job:job.id,auto_analysis:visitFeatures.localAnalysis ? undefined : false});refreshJobs(); } catch (error) { pageError(error); }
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
      const analysisChanged=data.analysis?.state!=='running' && (data.analysis?.state!==current.analysis?.state
        || data.analysis?.done!==current.analysis?.done);
      const researchChanged=JSON.stringify(data.research)!==JSON.stringify(current.research) ||
        data.artifacts.some(artifact=>JSON.stringify(artifact.research)!==JSON.stringify(current.artifacts.find(item=>item.id===artifact.id)?.research));
      const doubaoChanged=JSON.stringify(data.doubao_jobs)!==JSON.stringify(current.doubao_jobs);
      const doubaoScenesLoaded=doubaoChanged && data.doubao_jobs.some(job=>job.scene_photos
        && current.doubao_jobs?.find(item=>item.id===job.id)?.state!=='done');
      const doubaoReloaded=doubaoChanged && data.doubao_jobs.some(job=>{
        const old=current.doubao_jobs?.find(item=>item.id===job.id);
        return old?.state==='done' && job.version>old.version;
      });
      if (data.draft.revision>=current.draft.revision) {
        if (data.photos.length !== current.photos.length || analysisChanged || researchChanged
          || doubaoScenesLoaded || doubaoReloaded || data.draft.revision>current.draft.revision) showDetail(data);
        else {
          current.analysis=data.analysis;
          showAnalysisStatus();
          if(doubaoChanged){
            current.doubao_jobs=data.doubao_jobs;
            current.doubao_photo_states=data.doubao_photo_states;
            renderDoubaoJobs();
            if($('doubaoDialog').open && !$('doubaoSelection').hidden)renderDoubaoSelection();
          }
        }
      }
      if(doubaoChanged && doubaoOpen && $('doubaoDialog').open){
        const job=data.doubao_jobs?.find(item=>item.id===doubaoOpen.id);
        if(job && !doubaoReloading){
          if(job.state!==doubaoOpen.state || job.error!==doubaoOpen.error || job.version!==doubaoOpen.version){
            await openDoubaoJob(job.id,false);
          } else if(job.update_available!==doubaoOpen.update_available) {
            doubaoOpen.update_available=job.update_available;
            $('doubaoReloadStatus').textContent=job.update_available?'检测到新的 result.json':'';
          }
        }
      }
      if (id !== current?.visit.id) return;
      const lookup=descriptionLookup;
      if (researchChanged && $('descriptionResearch').open && lookup && !lookup.manual) {
        const research=lookup.groupId ? current.research?.[lookup.groupId]
          : current.artifacts.find(item=>item.id===lookup.artifactId)?.research;
        lookup.results=research?.results || [];
        renderDescriptionResults(research);
      }
      const researching=Object.values(current.research || {}).some(row=>row.state==='pending') ||
        current.artifacts.some(artifact=>artifact.research?.state==='pending');
      const waitingDoubao=(current.doubao_jobs || []).some(job=>job.state!=='done');
      if (active || current.analysis?.state==='running' || researching) importTimer=setTimeout(refreshJobs,researching && !active ? 1600 : 1000);
      else if(waitingDoubao)importTimer=setTimeout(refreshJobs,2500);
      else if(current.doubao_jobs?.length)importTimer=setTimeout(refreshJobs,5000);
    } catch (error) {
      if(id!==current?.visit.id)return;
      pageError(error);
      if(current.doubao_jobs?.length)importTimer=setTimeout(refreshJobs,5000);
    }
  }

  window.addEventListener('popstate',()=>{
    if (!$('visitLibrary').hidden) {
      if ($('libraryFilterDialog').open) $('libraryFilterDialog').close();
      if ($('visitViewer').open) $('visitViewer').close();
    }
    openRoute();
  });
  openRoute();
})();
