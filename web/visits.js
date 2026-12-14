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
  let galleryMode = 'objects', groupedMode = 'objects', groupSort = 'period-asc', galleryBusy = false;
  const thumbnailRange=$('visitThumbnailSize');
  const legacyThumbnailWidths={compact:148,standard:200,large:244};
  const thumbnailPreference='heritage-visit-thumbnail-size';
  let thumbnailSize=thumbnailRange.valueAsNumber;
  const archiveDisplayPreference='heritage-visit-archive-display';
  let archiveDisplay='always';
  try {
    const saved=localStorage.getItem(thumbnailPreference);
    const savedWidth=legacyThumbnailWidths[saved] ?? Number(saved);
    if (Number.isFinite(savedWidth) && savedWidth>0) {
      thumbnailRange.value=String(savedWidth);
      thumbnailSize=thumbnailRange.valueAsNumber;
    }
    if (localStorage.getItem(archiveDisplayPreference)==='compact') archiveDisplay='compact';
  } catch {}
  const checkedGroups = new Set();
  const visitGalleryQuery=$('visitGalleryQuery');
  let confirmableGroups=[], displayedConfirmableGroups=[], visitGalleryLoader, renderedVisitQuery='';
  let stopDirectoryTracking;
  let route = 0, importTimer, taskRefresh = 0;
  let visitImportJobs=[];
  const trackedImports=new Set();
  const visitName = visit => [visit.venue,visit.exhibition].filter(Boolean).join(' · ');
  const today = () => new Date().toLocaleDateString('sv-SE');
  const pageError = error => { $('pageError').textContent = error.message; };
  const pathVisit = () => new URLSearchParams(location.search).get('visit');
  const siteHeader=document.querySelector('.site-header');
  const visitHeading=document.querySelector('.visit-workbench');
  const sortMenu=$('visitGroupSort');
  const sortTrigger=sortMenu.querySelector('summary');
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
  async function openRoute() {
    const version = ++route;
    const params = new URLSearchParams(location.search);
    const id = params.get('visit');
    const library = !id && params.has('library');
    clearTimeout(importTimer);
    $('pageError').textContent = '';
    $('visitListStatus').textContent = '';
    $('galleryStatus').textContent = '';
    for (const id of ['importDialog','doubaoSceneReview','visitReview','doubaoDialog','deleteAiTaskDialog','visitTasks','deleteArtifactDialog']) {
      if ($(id).open) $(id).close();
    }
    $('libraryArchiveStatus').textContent='';
    $('visitTasksError').textContent='';
    $('visitTasksStatus').hidden=true;
    $('openVisitTasks').disabled=true;
    $('pickFolder').disabled=false;
    $('visitTaskNotice').hidden=true;
    visitImportJobs=[];
    trackedImports.clear();
    $('visitImportProgress').hidden=true;
    checkedGroups.clear();
    confirmableGroups=[];
    displayedConfirmableGroups=[];
    visitGalleryLoader?.disconnect();
    stopDirectoryTracking?.();
    stopDirectoryTracking=null;
    visitGalleryQuery.value='';
    $('visitGallerySearch').hidden=true;
    $('visitHome').hidden = Boolean(id || library);
    $('visitDetail').hidden = !id;
    $('visitLibrary').hidden = !library;
    for (const [tab,active] of [[$('visitNav'),!library],[$('galleryNav'),library]]) {
      if (active) tab.setAttribute('aria-current','page');
      else tab.removeAttribute('aria-current');
    }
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
          const card=elem('article','','box visit-list-card');
          card.dataset.visit=visit.id;
          const name=visitName(visit);
          const entry=button('',()=>navigate(visit.id),'visit-card');
          entry.append(elem('strong',name),elem('span',visit.date),
            elem('small',visit.photo_count+' 张照片 · '+visit.artifact_count+' 件文物 · '+visit.pending_count+' 张待整理'));
          const edit=button('编辑参观',()=>openVisitEditor(visit),'quiet visit-list-edit');
          edit.setAttribute('aria-label','编辑参观 · '+name);
          const remove=button('彻底删除',()=>openVisitDeletion(visit),'quiet danger');
          remove.setAttribute('aria-label','彻底删除参观 · '+name+' · '+visit.date);
          remove.setAttribute('aria-haspopup','dialog');
          const actions=elem('div','','actions visit-list-actions');
          actions.append(edit,remove);
          card.append(entry,actions);
          return card;
        }));
        if (!rows.length) list.append(elem('p','创建第一条参观记录后，即可导入你选好的照片。','empty'));
        return;
      }
      $('detailTitle').textContent = '加载参观记录…';
      for (const target of ['detailDate','visitNotes','importJobs','doubaoJobs','visitContent','visitBatchControls']) $(target).replaceChildren();
      $('browseVisitPhotos').hidden=true;
      $('visitStudy').hidden=true;
      $('visitBatchControls').hidden=true;
      sortMenu.open=false;
      sortMenu.hidden=true;
      const [data,catalog] = await Promise.all([api('detail',undefined,{id}),api('catalog')]);
      if (version !== route) return;
      catalogData = catalog;
      showDetail(data);
      syncImportTab();
      $('openVisitTasks').disabled=false;
      window.scrollTo(0,0);
      refreshJobs();
    } catch (error) { if (version === route) pageError(error); }
  }

  function showDetail(data,{preservePosition=false}={}) {
    current = data;
    $('detailTitle').textContent = visitName(data.visit);
    $('visitNotes').textContent = data.visit.notes;
    $('visitStudy').href='/study?'+new URLSearchParams({visit:data.visit.id});
    $('visitStudy').hidden=false;
    showAnalysisStatus();
    renderDoubaoJobs();
    renderDetail({preservePosition});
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

  function setGalleryMode(mode) {
    if (!current || galleryBusy || mode===galleryMode) return;
    galleryMode=mode;
    if (mode!=='photos') groupedMode=mode;
    renderDetail();
    window.scrollTo(0,0);
  }

  $('browseVisitPhotos').onclick=()=>setGalleryMode(galleryMode==='photos' ? groupedMode : 'photos');
  for (const option of sortMenu.querySelectorAll('[data-sort]')) {
    option.onclick=()=>{
      if (!current || galleryBusy) return;
      sortMenu.open=false;
      sortTrigger.focus({preventScroll:true});
      if (groupSort===option.dataset.sort) return;
      groupSort=option.dataset.sort;
      renderDetail();
      window.scrollTo(0,0);
    };
  }
  sortMenu.addEventListener('keydown',event=>{
    if (event.key!=='Escape' || !sortMenu.open) return;
    event.preventDefault();
    sortMenu.open=false;
    sortTrigger.focus();
  });
  document.addEventListener('pointerdown',event=>{
    if (sortMenu.open && !sortMenu.contains(event.target)) sortMenu.open=false;
  });

  function syncGalleryToolbar() {
    const browse=$('browseVisitPhotos');
    const photos=galleryMode==='photos';
    browse.hidden=!current.photos.length;
    browse.textContent=photos ? '返回'+(groupedMode==='history' ? '历史时期' : '文物分组') : current.photos.length+' 张照片';
    browse.setAttribute('aria-label',photos ? browse.textContent : '逐张看照片（'+current.photos.length+' 张）');
    $('detailDate').textContent=current.visit.date+(browse.hidden ? ' · 0 张照片' : ' · ');
    sortMenu.hidden=galleryMode!=='objects' || !current.photos.length;
    if (sortMenu.hidden) sortMenu.open=false;
    const descending=groupSort.endsWith('-desc');
    const criterion=groupSort.startsWith('capture-') ? '拍摄' : '时期';
    $('visitSortLabel').textContent=criterion+(descending ? ' ↓' : ' ↑');
    for (const option of sortMenu.querySelectorAll('[data-sort]')) {
      const active=option.dataset.sort===groupSort;
      option.setAttribute('aria-pressed',String(active));
      if (active) sortTrigger.setAttribute('aria-label','分组排序，当前'+option.getAttribute('aria-label'));
    }
  }

  function renderDetail({preservePosition=false}={}) {
    const container = $('visitContent');
    const batch = $('visitBatchControls');
    const previous=container.querySelector('.visit-layout');
    const sameMode=previous?.dataset.mode===galleryMode;
    const directoryScroll=sameMode ? previous.querySelector('.visit-jumps').scrollTop : 0;
    const scrollTop=window.scrollY;
    const previousHeights=new Map();
    let anchor, anchorTop, replacement;
    if (preservePosition && sameMode && scrollTop>0) {
      const gutter=parseFloat(getComputedStyle(document.documentElement).scrollPaddingTop) || 0;
      for (const node of previous.querySelectorAll('[data-gallery-anchor]')) {
        const bounds=node.getBoundingClientRect();
        previousHeights.set(node.dataset.galleryAnchor,bounds.height);
        if (!anchor && bounds.bottom>gutter && bounds.top<innerHeight) {
          anchor=node.dataset.galleryAnchor;
          anchorTop=bounds.top;
        }
      }
    }
    const expanded=new Set(sameMode ? [...container.querySelectorAll('.visit-group[data-group-ref] > .archive-panel > details[open]')]
      .map(detail=>detail.closest('.visit-group').dataset.groupRef) : []);
    visitGalleryLoader?.disconnect();
    stopDirectoryTracking?.();
    stopDirectoryTracking=null;
    const loader=visitGalleryLoader=window.createGalleryLoader();
    confirmableGroups=[];
    displayedConfirmableGroups=[];
    container.replaceChildren();
    batch.replaceChildren();
    batch.hidden=true;
    syncGalleryToolbar();
    $('visitGallerySearch').hidden=!current.photos.length;
    $('visitGalleryMatches').textContent='';
    if (!current.photos.length) {
      container.append(elem('p','选择「导入照片」，从本机目录复制原图到资料库。','empty'));
      return;
    }
    const layout = elem('div','','visit-layout');
    layout.dataset.mode=galleryMode;
    const sidebar = elem('aside','','box visit-directory');
    const content = elem('div','','visit-gallery');
    const width=$('pinnedEditor').open ? thumbnailRange.valueAsNumber : thumbnailSize;
    content.style.setProperty('--visit-thumbnail-width',width+'px');
    content.setAttribute('role','region');
    content.setAttribute('aria-label','参观图册');
    for (const [mode,label] of [['objects','按文物'],['photos','按拍摄顺序'],['history','按历史时期']]) {
      const control = button(label,() => {
        setGalleryMode(mode);
        container.querySelector('.view-mode[aria-pressed=true]')?.focus({preventScroll:true});
      },'view-mode');
      control.setAttribute('aria-pressed',String(galleryMode===mode));
      sidebar.append(control);
    }
    const jumps = elem('nav','','visit-jumps');
    jumps.setAttribute('aria-label','跳到图册分组');
    renderedVisitQuery=visitGalleryQuery.value;
    const search=window.gallerySearchMatcher(renderedVisitQuery);
    const destinations=[];
    function jumpTo(label,target,reveal=target) {
      const jump=elem('button',label);
      jump.type='button';
      destinations.push({jump,target,reveal});
      return jump;
    }
    if (galleryMode==='photos') {
      const captureContext={...current,showAllVisitPhotos:true};
      const groups = [];
      const matches=search ? new Set(searchVisitGroups(orderedVisitGroups(current.draft),search)
        .flatMap(group=>group.matchingPhotos.map(photo=>photo.id))) : null;
      for (const photo of orderedPhotos(current.photos)) {
        if (matches && !matches.has(photo.id)) continue;
        const label = photo.captured ? photo.captured.slice(0,13).replace('T',' · ')+'时' : '按导入顺序';
        if (groups.at(-1)?.[0]!==label) groups.push([label,[]]);
        groups.at(-1)[1].push(photo);
      }
      for (const [label,photos] of groups) {
        const section = elem('section','','gallery-section');
        section.dataset.galleryAnchor='capture:'+photos[0].id;
        if (anchor && photos.some(photo=>'capture:'+photo.id===anchor)) replacement=section;
        section.append(elem('h2',label),photoGrid(photos,captureContext,null,undefined,loader));
        jumps.append(jumpTo(label,()=>section));
        content.append(section);
      }
      if (matches) $('visitGalleryMatches').textContent=matches.size+' 张匹配照片';
    } else {
      const groups=orderedVisitGroups(current.draft);
      confirmableGroups=groups.filter(group=>group.draft?.name).map(group=>group.draft.id);
      const displayed=search ? searchVisitGroups(groups,search) : groups;
      displayedConfirmableGroups=displayed.filter(group=>group.draft?.name).map(group=>group.draft.id);
      if (search) $('visitGalleryMatches').textContent=displayed.length+' 个匹配分组';
      if (displayedConfirmableGroups.length || checkedGroups.size) {
        batch.append(batchConfirmControls(Boolean(search)));
        batch.hidden=false;
      }
      let previous, section;
      for (const group of displayed) {
        const key='group:'+group.ref;
        const makeCard=()=>{
          const card=group.loose ? loosePhotoSection(group,loader) : group.scene
            ? sceneGroupCard(group,loader) : visitGroupCard(group,loader);
          card.dataset.galleryAnchor=key;
          if (expanded.has(card.dataset.groupRef)) card.querySelector('.archive-details').open=true;
          return card;
        };
        const slot=elem('div','','visit-group-placeholder');
        slot.dataset.galleryAnchor=key;
        if (previousHeights.has(key)) slot.style.minHeight=previousHeights.get(key)+'px';
        if (galleryMode==='history' && !group.loose) {
          const period=group.fields.period || eraLabel(group.fields) || '年代待考';
          const label=[group.fields.scheme,period].filter(Boolean).join(' · ');
          if (label!==previous) {
            previous=label;
            section=elem('section','','gallery-section');
            section.append(elem('h2',label));
            content.append(section);
            const headingSection=section;
            jumps.append(jumpTo(label,()=>headingSection));
          }
          const deferred=deferGalleryNode(section,loader,slot,makeCard);
          if (key===anchor) replacement=deferred.show();
        } else {
          const deferred=deferGalleryNode(content,loader,slot,makeCard);
          if (key===anchor) replacement=deferred.show();
          const jump=jumpTo(group.title,()=>deferred.node,deferred.show);
          if (group.draft) jump.append(elem('small','待确认','status-chip'));
          jumps.append(jump);
        }
      }
    }
    if (search && !jumps.children.length) content.append(elem('p','没有找到匹配的文物或照片。','empty'));
    sidebar.append(jumps);
    layout.append(sidebar,content);
    container.append(layout);
    jumps.scrollTop=directoryScroll;
    syncBatchControls();
    if (replacement) window.scrollBy(0,replacement.getBoundingClientRect().top-anchorTop);
    else if (preservePosition && scrollTop) window.scrollTo(0,scrollTop);
    stopDirectoryTracking=destinations.length ? window.trackGalleryDirectory(jumps,content,destinations,visitHeading) : null;
  }

  window.bindGallerySearch($('visitGallerySearch'),visitGalleryQuery,submitted=>{
    if (!current) return;
    const changed=visitGalleryQuery.value!==renderedVisitQuery;
    if (changed) renderDetail();
    if (changed || submitted) window.scrollTo(0,0);
  });

  function deferGalleryNode(parent,loader,slot,render) {
    if (!loader.automatic) {
      const node=render();
      parent.append(node);
      return {node,show:()=>node};
    }
    slot.setAttribute('aria-hidden','true');
    parent.append(slot);
    const destination={node:slot,show:()=>{
      load();
      return destination.node;
    }};
    const load=loader.watch(slot,()=>{
      destination.node=render();
      slot.replaceWith(destination.node);
    });
    return destination;
  }

  function searchVisitGroups(groups,matches) {
    return groups.flatMap(group=>{
      const matchingPhotos=matches(group.title) ? group.photos
        : group.photos.filter(photo=>matches(photo.name,photo.original,photo.description));
      return matchingPhotos.length ? [{...group,matchingPhotos}] : [];
    });
  }

  function draftFields(group) {
    return {...current.suggested_eras?.[group.id],...group.fields};
  }

  function loosePhotoSection(group,loader) {
    const section=elem('section','','gallery-section');
    section.append(elem('h2',group.title),photoGrid(group.matchingPhotos || group.photos,current,null,undefined,loader));
    return section;
  }

  function sceneGroupCard(group,loader) {
    const {scene}=group;
    const section=elem('section','','box gallery-section scene-group');
    section.append(elem('h3',scene.name));
    const labels=[scene.category===scene.name?'':scene.category,eraLabel(scene.era || {})].filter(Boolean);
    if(labels.length)section.append(elem('p',labels.join(' · '),'muted'));
    section.append(photoGrid(group.matchingPhotos || scene.photos,current,null,scene.name,loader));
    return section;
  }

  function visitGroups(draftState) {
    const byId=new Map(current.photos.map(photo=>[photo.id,photo]));
    const confirmed=new Map();
    for (const photo of current.photos) {
      const [id]=photo.artifacts;
      if (!id) continue;
      if (!confirmed.has(id)) confirmed.set(id,[]);
      confirmed.get(id).push(photo);
    }
    return [
      ...draftState.groups.map(draft=>({ref:'draft:'+draft.id,draft,fields:draftFields(draft),title:draft.name || '未命名分组',
        photos:draft.photos.map(id=>byId.get(id)).filter(Boolean)})),
      ...current.artifacts.map(artifact=>({ref:'artifact:'+artifact.id,artifact,fields:artifact,
        title:artifact.name,photos:confirmed.get(artifact.id) || []})),
    ];
  }

  function orderedVisitGroups(draftState,{includeEmpty=false}={}) {
    const all=visitGroups(draftState);
    const groups=all.filter(group=>group.photos.length);
    const grouped=new Set(groups.flatMap(group=>group.photos.map(photo=>photo.id)));
    const loose=current.photos.filter(photo=>!grouped.has(photo.id));
    const scenes=sceneGroups(loose).map((scene,index)=>({
      ref:'scene:'+index,scene,title:scene.name,photos:scene.photos,fields:scene.era || {},
    }));
    const uncategorized=loose.filter(photo=>!photo.meta.scene);
    const other=[
      {ref:'environment',title:'参观现场',photos:uncategorized.filter(photo=>photo.role==='环境照')},
      {ref:'ungrouped',title:'未分组照片',photos:uncategorized.filter(photo=>photo.role!=='环境照')},
    ].filter(group=>group.photos.length).map(group=>({...group,loose:true,fields:{}}));
    let ordered;
    if (galleryMode==='photos') {
      const positions=new Map(orderedPhotos(current.photos).map((photo,index)=>[photo.id,index]));
      ordered=[...groups,...scenes,...other].map(group=>({
        ...group,position:Math.min(...group.photos.map(photo=>positions.get(photo.id))),
      })).sort((a,b)=>a.position-b.position);
    } else if (galleryMode==='history') {
      ordered=[...sortVisitGroups([...groups,...scenes]),...other];
    } else if (groupSort.startsWith('capture-')) {
      ordered=sortVisitGroups([...groups,...scenes,...other],groupSort);
    } else {
      ordered=[...sortVisitGroups(groups,groupSort),...sortVisitGroups(scenes),...other];
    }
    if (includeEmpty) ordered.push(...all.filter(group=>!group.photos.length));
    return ordered;
  }

  function sortVisitGroups(groups,order='period-asc') {
    const descending=order.endsWith('-desc');
    const byCapture=order.startsWith('capture-');
    const compare=(a,b,reverse=false)=>{
      if (a===b) return 0;
      if (a===Infinity || b===Infinity) return a-b;
      return reverse ? b-a : a-b;
    };
    return groups.map(group=>{
      const {fields,photos}=group;
      const year=Number(fields.start || fields.end) || catalogData.period_years?.[fields.period] || Infinity;
      const phase=['早期','中期','晚期'].indexOf(fields.phase?.replace(fields.period || '', ''));
      const captured=Math.min(Infinity,...photos.map(photo=>Date.parse(photo.captured)).filter(Number.isFinite));
      const position=Math.min(...photos.map(photo=>photo.position));
      return {...group,year,phase:phase<0 ? Infinity : phase,captured,position};
    }).sort((a,b)=>byCapture
      ? compare(a.captured,b.captured,descending) || compare(a.position,b.position,descending)
      : compare(a.year,b.year,descending) || (a.year!==Infinity && compare(a.phase,b.phase,descending)) ||
        compare(a.captured,b.captured) || compare(a.position,b.position));
  }

  function eraLabel(fields) {
    if (fields.period) return [fields.period,fields.phase].filter(Boolean).join(' · ');
    if (fields.era_raw) return fields.era_raw;
    return [...new Set([fields.start,fields.end].filter(Boolean))].map(value=>Number(value)<0
      ? '公元前'+Math.abs(Number(value))+'年' : value+'年').join('至');
  }

  function visitGroupCard(group,loader) {
    const {artifact,draft,fields,title,photos}=group;
    const card=elem('article','','box visit-group '+(artifact?'artifact-block':'suggested-group'));
    const ref=group.ref;
    card.dataset.groupRef=ref;
    const header=elem('div','','heading visit-group-header');
    const heading=elem('div','','visit-group-heading');
    const titleLine=elem('div','','visit-group-title-line');
    const name=elem('div','','visit-group-name');
    const actions=elem('div','','actions visit-group-actions');
    actions.setAttribute('role','group');
    actions.setAttribute('aria-label','文物操作');
    const pinned=archiveDisplay==='always' ? catalogData.fields.filter(([key])=>
      key!=='description' && fields[key] && catalogData.pinned.includes(key)) : [];
    const era=pinned.some(([key])=>key==='period')
      ? pinned.some(([key])=>key==='phase') ? '' : fields.phase
      : eraLabel(fields);
    const meta=elem('div','','group-meta muted');
    const headingText=elem('h3');
    const reviewLink=button(title,()=>openReview(ref),'visit-group-review');
    reviewLink.setAttribute('aria-label','管理分组「'+title+'」');
    reviewLink.setAttribute('aria-haspopup','dialog');
    headingText.append(reviewLink);
    name.append(headingText);
    titleLine.append(name);
    if (pinned.length) titleLine.append(archiveOverview(fields,pinned));
    heading.append(titleLine,meta);
    const count=group.matchingPhotos?.length;
    const photoCount=count && count<photos.length ? '匹配 '+count+' / '+photos.length+' 张' : photos.length+' 张';
    meta.append(elem('span',[era,photoCount].filter(Boolean).join(' · ')));
    if (draft) meta.append(elem('span','待确认','status-chip'));
    const updated=(artifact || draft).updated_at;
    if (updated) {
      const date=new Date(updated);
      const confirmed=artifact?.confirmed_at===updated;
      const time=elem('time',(confirmed ? '确认于 ' : '更新于 ')+date.toLocaleString('sv-SE').slice(0,16));
      time.dateTime=updated;
      meta.append(time);
    }
    if (draft) {
      if (visitFeatures.descriptionResearch && draft.name) {
        const research=current.research?.[draft.id];
        if (research?.state==='pending') meta.append(elem('span','正在查找资料'));
        const count=research?.results.length || 0;
        actions.append(button(count ? '候选资料（'+count+'）' : '查找资料',
          ()=>openDescriptionResearch(draftFields(draft),{draft})));
      }
      const confirmButton=button('确认分组',()=>openDraftEditor(draft,'confirm'));
      confirmButton.setAttribute('aria-haspopup','dialog');
      confirmButton.disabled=!draft.name;
      if (draft.name) {
        const check=document.createElement('input');
        check.type='checkbox';
        check.dataset.confirmGroup=draft.id;
        check.checked=checkedGroups.has(draft.id);
        check.setAttribute('aria-label','选择「'+title+'」参与批量确认');
        check.onchange=()=>{
          if (check.checked) checkedGroups.add(draft.id);
          else checkedGroups.delete(draft.id);
          syncBatchControls();
        };
        name.prepend(check);
      } else confirmButton.title='请先填写分组名称';
      actions.append(confirmButton,button('编辑档案',()=>openDraftEditor(draft)));
    } else {
      actions.append(...archiveActions(artifact,current));
    }
    header.append(heading,actions);
    card.append(header,photoGrid(group.matchingPhotos || photos,current,artifact || null,artifact?.name || draft?.name,loader),
      archivePanel(fields,current,{compact:true,draft,summaryLabel:'查看文物资料',
        previewDescription:archiveDisplay==='always' && catalogData.pinned.includes('description')}));
    return card;
  }

  function batchConfirmControls(searching) {
    const row=elem('div','','actions batch-confirm control-row');
    row.setAttribute('role','group');
    row.setAttribute('aria-label','批量核对');
    const label=elem('label','','checkbox');
    const all=document.createElement('input');
    all.type='checkbox';
    all.id='selectConfirmGroups';
    all.onchange=()=>{
      for (const id of displayedConfirmableGroups) {
        if (all.checked) checkedGroups.add(id);
        else checkedGroups.delete(id);
      }
      syncBatchControls();
    };
    label.append(all,document.createTextNode(searching ? '全选匹配分组' : '全选待确认分组'));
    const confirmButton=button('批量确认',()=>confirmVisitGroups([...checkedGroups]),'primary');
    confirmButton.id='batchConfirmGroups';
    row.append(label,confirmButton);
    return row;
  }

  function syncBatchControls() {
    const all=$('selectConfirmGroups');
    if (!all) return;
    const checks=[...$('visitContent').querySelectorAll('[data-confirm-group]')];
    const ids=new Set(confirmableGroups);
    for (const id of checkedGroups) if (!ids.has(id)) checkedGroups.delete(id);
    for (const check of checks) check.checked=checkedGroups.has(check.dataset.confirmGroup);
    const selected=displayedConfirmableGroups.filter(id=>checkedGroups.has(id)).length;
    all.disabled=galleryBusy || !displayedConfirmableGroups.length;
    all.checked=selected>0 && selected===displayedConfirmableGroups.length;
    all.indeterminate=selected>0 && !all.checked;
    const control=$('batchConfirmGroups');
    control.disabled=galleryBusy || !checkedGroups.size;
    control.textContent=checkedGroups.size ? '确认 '+checkedGroups.size+' 组' : '批量确认';
  }

  async function confirmVisitGroups(ids) {
    if (galleryBusy || !ids.length) return;
    const groups=current.draft.groups.filter(group=>ids.includes(group.id));
    if (groups.length===1) {
      openDraftEditor(groups[0],'confirm');
      return;
    }
    galleryBusy=true;
    $('visitContent').inert=true;
    $('visitBatchControls').inert=true;
    $('galleryStatus').textContent='';
    showAnalysisStatus();
    const id=current.visit.id;
    const revision=current.draft.revision;
    try {
      const catalog=await api('catalog');
      if (current?.visit.id!==id) return;
      catalogData=catalog;
      if (current.draft.revision!==revision) throw Error('分组已更新，请重新选择后确认。');
      const archiveNames=new Set(catalog.items.filter(item=>archiveAtMuseum(item,current.visit.venue))
        .map(item=>archiveNameKey(item.name)));
      const ambiguous=groups.find(group=>archiveNames.has(archiveNameKey(group.name)));
      if (ambiguous) {
        openDraftEditor(ambiguous,'confirm',true);
        return;
      }
      const data=await api('confirm-groups',{visit:id,revision,ids});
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
      $('visitBatchControls').inert=false;
      if (current) {
        syncBatchControls();
        showAnalysisStatus();
      }
    }
  }

  function orderedPhotos(photos) {
    const timed = photos.filter(photo=>photo.captured).sort((a,b)=>a.captured.localeCompare(b.captured));
    let index = 0;
    return photos.map(photo=>photo.captured ? timed[index++] : photo);
  }

  function photoGrid(photos,context,artifact=null,groupName=artifact?.name,loader=null) {
    const grid = elem('div','','photo-grid');
    for (const photo of photos) {
      if (loader) deferGalleryNode(grid,loader,elem('div','','visit-photo-placeholder'),
        ()=>photoCard(photo,context,artifact,groupName));
      else grid.append(photoCard(photo,context,artifact,groupName));
    }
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
      button('加入图鉴项目',()=>openTransfer(artifact,context))];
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

  function archivePanel(artifact,context,{compact=false,draft=null,summaryLabel='查看完整资料',previewDescription=false}={}) {
    const panel = elem('section','','archive-panel');
    const basics = elem('section','','archive-section');
    const heading = elem('div','','heading');
    heading.append(elem('h3','基本资料'));
    if (!compact && !draft) {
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
      details.append(elem('summary',summaryLabel),content);
      if (previewDescription && artifact.description) panel.append(elem('p',artifact.description,'archive-description-preview'));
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
    const narrative=elem('div','','archive-narrative notes');
    for (const text of description.split(/\r?\n(?:[ \t]*\r?\n)+/)) {
      const paragraph=elem('p');
      text.split(/\r?\n/).forEach((line,index)=>{
        if (index) paragraph.append('\n');
        const link=/^https:\/\/\S+$/.test(line) && referenceLink(line);
        paragraph.append(link || line);
      });
      narrative.append(paragraph);
    }
    return narrative;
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
      else if (!photo.analysis.text && photo.meta.doubao_label_text) controls.append(elem('small','来自 AI 整理','muted'));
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

  $('newVisit').onclick = () => openVisitEditor();
  $('visitForm').onsubmit = async event => {
    event.preventDefault();
    const submit = event.submitter;
    if (submit) submit.disabled = true;
    try {
      const data = Object.fromEntries(new FormData(event.target));
      const id=editingVisit;
      const saved = await api('save-visit',{...data,id});
      $('visitEditor').close();
      if (id) {
        await openRoute();
        $('visitList').querySelector('[data-visit="'+CSS.escape(id)+'"] .visit-list-edit')?.focus({preventScroll:true});
      } else navigate(saved.id);
    } catch (error) { $('visitFormError').textContent = error.message; }
    finally { if (submit) submit.disabled = false; }
  };

  const deleteVisitDialog=$('deleteVisitDialog');
  const confirmDeleteVisit=$('confirmDeleteVisit');
  const cancelDeleteVisit=$('cancelDeleteVisit');
  let visitDeletion;

  async function openVisitDeletion(visit) {
    const deletion=visitDeletion={id:visit.id};
    $('deleteVisitTarget').textContent=visit.date+' · '+visitName(visit);
    $('deleteVisitSummary').textContent='正在核对这次参观的内容…';
    $('deleteVisitEffects').hidden=false;
    $('deleteVisitError').textContent='';
    confirmDeleteVisit.textContent='确认彻底删除';
    confirmDeleteVisit.disabled=true;
    cancelDeleteVisit.textContent='取消';
    deleteVisitDialog.showModal();
    try {
      const plan=await api('visit-removal',undefined,{id:visit.id});
      if (visitDeletion!==deletion || !deleteVisitDialog.open) return;
      deletion.revision=plan.revision;
      const counts=[plan.photos+' 张照片'];
      if (plan.deleted) counts.push('已删除照片中的 '+plan.deleted+' 张');
      if (plan.archives) counts.push('仅本次参观使用的 '+plan.archives+' 份文物档案');
      if (plan.imports) counts.push(plan.imports+' 批导入记录');
      if (plan.jobs) counts.push(plan.jobs+' 批 AI 整理任务');
      $('deleteVisitSummary').textContent=counts.join(' · ')+'。本次清理涉及 '+plan.assets+' 份专用原图。';
      confirmDeleteVisit.disabled=false;
    } catch (error) {
      if (visitDeletion===deletion && deleteVisitDialog.open) {
        $('deleteVisitSummary').textContent='';
        $('deleteVisitError').textContent=error.message;
      }
    }
  }

  deleteVisitDialog.addEventListener('cancel',event=>{
    if (visitDeletion?.saving) event.preventDefault();
  });
  $('deleteVisitForm').onsubmit=async event=>{
    event.preventDefault();
    const deletion=visitDeletion;
    if (!deletion?.revision || confirmDeleteVisit.disabled) return;
    deletion.saving=true;
    confirmDeleteVisit.disabled=cancelDeleteVisit.disabled=true;
    $('deleteVisitError').textContent='';
    try {
      const result=await api('delete-visit',{id:deletion.id,revision:deletion.revision,confirm:true});
      if (result.pending) {
        await openRoute();
        $('deleteVisitEffects').hidden=true;
        $('deleteVisitSummary').textContent='参观记录已移除，还有 '+result.pending+' 项文件等待清理。';
        confirmDeleteVisit.textContent='重试清理';
        cancelDeleteVisit.textContent='关闭';
        return;
      }
      deleteVisitDialog.close();
      await openRoute();
      $('visitListStatus').textContent='已彻底删除所选参观记录。';
      $('newVisit').focus({preventScroll:true});
    } catch (error) {
      $('deleteVisitError').textContent=error.message;
    } finally {
      deletion.saving=false;
      confirmDeleteVisit.disabled=cancelDeleteVisit.disabled=false;
    }
  };

  let importDialogOrigin;
  $('importDialog').addEventListener('close',()=>{
    if ($('importDialog').open) return;
    if (importDialogOrigin?.version===route) window.scrollTo(0,importDialogOrigin.top);
    importDialogOrigin=null;
  });
  $('pickFolder').onclick = async () => {
    if (!current) return;
    const version=route, top=window.scrollY;
    $('pickFolder').disabled = true;
    try {
      const result = await api('choose',{});
      if (version!==route) return;
      $('pageError').textContent = '';
      if (result.cancelled) return;
      source = {...result,files:result.files.map(file => ({...file,selected:!file.error}))};
      $('importSource').textContent = source.directory;
      $('trashSources').checked = false;
      $('skipLocalAnalysis').checked = false;
      $('importError').textContent = '';
      renderSource();
      importDialogOrigin={version,top};
      $('importDialog').showModal();
      window.scrollTo(0,top);
    } catch (error) { if (version===route) pageError(error); }
    finally { if (version===route) $('pickFolder').disabled = false; }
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
    const version=route;
    const trash = $('trashSources').checked, count=sourceCount();
    if (trash && !confirm('复制并核验 '+count+' 张照片后，将成功入库的源文件移入废纸篓？\n'+source.directory)) return;
    $('startImport').disabled = true;
    try {
      const {job}=await api('import',{visit:current.visit.id,token:source.token,trash,
        auto_analysis:visitFeatures.localAnalysis && !$('skipLocalAnalysis').checked,
        files:source.files.filter(file => file.selected).map(file => file.id)});
      if (version!==route) return;
      $('importDialog').close();
      trackedImports.add(job);
      refreshJobs();
    } catch (error) { if (version===route) $('importError').textContent=error.message; }
    finally { if (version===route && $('importDialog').open) sourceCount(); }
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
    return '等待写回结果';
  }

  const importInProgress=job=>['queued','running'].includes(job.state);

  function visitTaskNotice() {
    const jobs=current.doubao_jobs || [];
    if (jobs.some(job=>job.update_available)) return '有新结果';
    if (visitImportJobs.some(job=>!importInProgress(job) && (job.state==='interrupted' || job.error || job.files.some(file=>
      file.error || file.state==='failed' || file.trash?.startsWith('回收失败'))))) return '待处理';
    return jobs.some(job=>job.state==='invalid') ? '待处理' : '';
  }

  function updateVisitTaskNotice() {
    const label=visitTaskNotice();
    const notice=$('visitTaskNotice');
    notice.textContent=label;
    notice.hidden=!label;
  }

  function showVisitTaskTab(tab) {
    for (const [name,control,panel] of [
      ['imports','showImportRecords','importJobs'],['ai','showAiRecords','doubaoJobs'],['deleted','showDeletedPhotos','deletedPhotos'],
    ]) {
      $(control).setAttribute('aria-pressed',String(name===tab));
      $(panel).hidden=name!==tab;
    }
    $('visitTasks').querySelector('.visit-task-panels').scrollTop=0;
    $('visitTasksError').textContent='';
    $('visitTasksStatus').hidden=true;
    if (tab==='imports') renderImportJobs();
    if (tab==='deleted') renderDeletedPhotos();
  }

  $('showImportRecords').onclick=()=>showVisitTaskTab('imports');
  $('showAiRecords').onclick=()=>showVisitTaskTab('ai');
  $('showDeletedPhotos').onclick=()=>showVisitTaskTab('deleted');
  function openVisitTasks(tab) {
    if (!current) return;
    showVisitTaskTab(tab);
    $('visitTasks').showModal();
  }
  $('openVisitTasks').onclick=()=>openVisitTasks('ai');
  $('viewImportProgressRecords').onclick=()=>openVisitTasks('imports');
  $('dismissImportProgress').onclick=()=>{
    $('visitImportProgress').hidden=true;
    $('openVisitTasks').focus({preventScroll:true});
  };

  async function renderDeletedPhotos() {
    const visit=current.visit.id;
    const section=$('deletedPhotos');
    section.replaceChildren(elem('p','正在读取…','muted'));
    try {
      const rows=await api('deleted-photos',undefined,{id:visit});
      if (current?.visit.id!==visit) return;
      section.replaceChildren(...rows.map(photo=>{
        const row=elem('div','','heading doubao-job');
        const title=elem('div','','doubao-job-summary');
        title.append(elem('strong',photo.name || photo.original),
          elem('p','删除于 '+new Date(photo.deleted_at).toLocaleString('sv-SE').slice(0,16)));
        const restore=button('恢复',async()=>{
          restore.disabled=true;
          $('visitTasksError').textContent='';
          try {
            await api('restore-photo',{visit,id:photo.id});
            if (current?.visit.id!==visit) return;
            await reloadArchive();
            if (current?.visit.id===visit) await renderDeletedPhotos();
          } catch (error) {
            if (current?.visit.id===visit) $('visitTasksError').textContent=error.message;
          } finally {
            restore.disabled=false;
          }
        });
        row.append(title,restore);
        return row;
      }));
      if (!rows.length) section.append(elem('p','暂无已删除的照片。','empty'));
    } catch (error) {
      if (current?.visit.id!==visit) return;
      section.replaceChildren();
      $('visitTasksError').textContent=error.message;
    }
  }

  const deleteAiDialog=$('deleteAiTaskDialog');
  const confirmDeleteAiTask=$('confirmDeleteAiTask'), cancelDeleteAiTask=$('cancelDeleteAiTask');
  let aiTaskDeletion;

  function openAiTaskDeletion(job,label) {
    aiTaskDeletion={job,visit:current.visit.id,route};
    $('deleteAiTaskTarget').replaceChildren(label,elem('br'),'任务 ID ',elem('code',job.id));
    $('deleteAiTaskError').textContent='';
    deleteAiDialog.showModal();
  }

  deleteAiDialog.addEventListener('cancel',event=>{
    if (confirmDeleteAiTask.disabled) event.preventDefault();
  });
  $('deleteAiTaskForm').onsubmit=async event=>{
    event.preventDefault();
    const deletion=aiTaskDeletion;
    if (!deletion || confirmDeleteAiTask.disabled) return;
    const {job,visit}=deletion;
    confirmDeleteAiTask.disabled=cancelDeleteAiTask.disabled=true;
    $('deleteAiTaskError').textContent='';
    try {
      const {pending}=await api('delete-doubao-job',{visit,job:job.id,state:job.state,version:job.version,confirm:true});
      if (deletion.route!==route) return;
      if (doubaoOpen?.id===job.id) {
        doubaoOpen=null;
        if ($('doubaoDialog').open) $('doubaoDialog').close();
      }
      await refreshJobs();
      if (deletion.route!==route) return;
      deleteAiDialog.close();
      const status=$('visitTasksStatus');
      status.textContent=pending ? '任务记录已删除。待清理的文件会自动重试。' : 'AI 整理任务已删除。';
      status.hidden=false;
      $('showAiRecords').focus({preventScroll:true});
    } catch (error) {
      if (deletion.route===route && deleteAiDialog.open) $('deleteAiTaskError').textContent=error.message;
    } finally {
      confirmDeleteAiTask.disabled=cancelDeleteAiTask.disabled=false;
    }
  };

  function renderDoubaoJobs() {
    const list=$('doubaoJobs');
    const jobs=current.doubao_jobs || [];
    $('showAiRecords').textContent='AI 整理记录'+(jobs.length ? '（'+jobs.length+'）' : '');
    const rows=jobs.map(job=>{
      const row=elem('div','','heading doubao-job');
      const date=new Date(job.created_at).toLocaleString('sv-SE').slice(0,16);
      const summary=elem('div','','doubao-job-summary');
      const title=date+' · '+job.count+' 张';
      const label=elem('strong',title);
      if(job.update_available)label.append(elem('small','有新结果','status-chip doubao-new-result'));
      const taskId=elem('p','任务 ID ');
      taskId.append(elem('code',job.id));
      summary.append(label,taskId,elem('p',doubaoStatus(job)));
      const actions=elem('div','','actions');
      const remove=button('删除任务',()=>openAiTaskDeletion(job,title),'quiet danger');
      remove.setAttribute('aria-haspopup','dialog');
      actions.append(button(job.state==='done'?'查看结果':'查看提示词',()=>openDoubaoJob(job.id)),remove);
      row.append(summary,actions);
      return row;
    });
    list.replaceChildren(...(rows.length ? rows : [elem('p','暂无 AI 整理记录。','empty')]));
    updateVisitTaskNotice();
  }

  const doubaoPhotoQuery=$('doubaoPhotoQuery');
  const doubaoPhotoList=$('doubaoPhotos');
  const showSelectedDoubao=$('showSelectedDoubao');
  let visibleDoubaoPhotos=[];
  let doubaoShowingSelected=false, doubaoFilterScroll=0;

  function filteredDoubaoPhotos(groups) {
    if (doubaoShowingSelected) return current.photos.filter(photo=>doubaoSelection.has(photo.id));
    const filter=$('doubaoPhotoFilter').value;
    const matches=window.gallerySearchMatcher(doubaoPhotoQuery.value);
    return current.photos.filter(photo=>{
      if (filter!=='all' && doubaoPhotoState(photo)!==filter) return false;
      if (!matches) return true;
      const group=groups.get(photo.id), scene=photo.meta.scene;
      const fields=group?.fields || scene?.era || {};
      return matches(photo.name,photo.original,photo.description,photo.meta.notes,recognitionText(photo),
        group?.title,scene?.name,scene?.category,...catalogData.fields.map(([key])=>fields[key]));
    });
  }

  function syncDoubaoSelection() {
    const pending=current.photos.filter(photo=>doubaoPhotoState(photo)==='todo').length;
    $('doubaoSelectionCount').textContent=doubaoCreating ? '正在准备 '+doubaoSelection.size+' 张照片…'
      : '已选择 '+doubaoSelection.size+' / '+current.photos.length+' 张'
        +(doubaoShowingSelected ? ' · 仅看已选'
          : doubaoPhotoQuery.value.trim() ? ' · 匹配 '+visibleDoubaoPhotos.length+' 张' : ' · 待整理 '+pending+' 张');
    $('createDoubaoJob').disabled=doubaoCreating || !doubaoSelection.size;
    const filtersDisabled=doubaoCreating || doubaoShowingSelected;
    $('selectPendingDoubao').disabled=filtersDisabled || !pending;
    $('selectAllDoubao').disabled=filtersDisabled || !visibleDoubaoPhotos.length;
    $('clearDoubao').disabled=doubaoCreating || !doubaoSelection.size;
    showSelectedDoubao.textContent=doubaoShowingSelected ? '返回筛选结果' : '定位已选';
    showSelectedDoubao.disabled=doubaoCreating || (!doubaoShowingSelected && !doubaoSelection.size);
    $('doubaoPhotoFilter').disabled=filtersDisabled;
    doubaoPhotoQuery.disabled=filtersDisabled;
    doubaoPhotoList.inert=doubaoCreating;
  }

  function renderDoubaoSelection() {
    const scroll=doubaoPhotoList.scrollTop;
    const groups=new Map(visitGroups(current.draft).flatMap(group=>group.photos.map(photo=>[photo.id,group])));
    visibleDoubaoPhotos=filteredDoubaoPhotos(groups);
    const rows=visibleDoubaoPhotos.map(photo=>{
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
        else {
          doubaoSelection.delete(photo.id);
          if (doubaoShowingSelected) {
            const next=(row.nextElementSibling || row.previousElementSibling)?.querySelector('input');
            row.remove();
            visibleDoubaoPhotos=visibleDoubaoPhotos.filter(item=>item.id!==photo.id);
            if (!visibleDoubaoPhotos.length) renderDoubaoSelection();
            else syncDoubaoSelection();
            (next || showSelectedDoubao).focus({preventScroll:true});
            return;
          }
        }
        syncDoubaoSelection();
      };
      const groupName=groups.get(photo.id)?.title || photo.meta.scene?.name;
      const caption=elem('span',photo.name || photo.original);
      const state=doubaoPhotoState(photo);
      const badge=elem('span',doubaoPhotoLabels[state],'status-chip doubao-photo-state');
      badge.dataset.state=state;
      caption.append(badge);
      const identity=[groupName,photo.name && photo.original].filter(value=>value && value!==(photo.name || photo.original));
      if (identity.length) caption.append(elem('small',identity.join(' · ')));
      caption.append(elem('small',[photo.captured?.replace('T',' '),photo.artifacts.length?'已归档':''].filter(Boolean).join(' · ')));
      label.append(selected,caption);
      row.append(image,label);
      return row;
    });
    if(!rows.length)rows.push(elem('li',doubaoShowingSelected ? '还没有选中的照片。'
      : doubaoPhotoQuery.value.trim() ? '没有找到匹配的照片。' : '当前状态下没有照片。','empty'));
    doubaoPhotoList.replaceChildren(...rows);
    doubaoPhotoList.scrollTop=scroll;
    syncDoubaoSelection();
  }

  $('prepareDoubao').onclick=()=>{
    if(!current?.photos.length || doubaoCreating)return;
    doubaoOpen=null;
    doubaoSelection.clear();
    doubaoShowingSelected=false;
    doubaoFilterScroll=0;
    doubaoPhotoQuery.value='';
    $('doubaoPhotoFilter').value=current.photos.some(photo=>doubaoPhotoState(photo)==='todo')?'todo':'all';
    $('doubaoError').textContent='';
    $('doubaoTitle').textContent='AI 整理';
    $('singleAiPhoto').hidden=true;
    $('doubaoPreparing').hidden=true;
    $('doubaoSelection').hidden=false;
    $('doubaoTask').hidden=true;
    $('doubaoAdoption').hidden=true;
    renderDoubaoSelection();
    doubaoPhotoList.scrollTop=0;
    $('doubaoDialog').showModal();
    refreshJobs();
  };
  window.bindGallerySearch($('doubaoPhotoSearch'),doubaoPhotoQuery,()=>{
    renderDoubaoSelection();
    doubaoPhotoList.scrollTop=0;
  });
  $('doubaoPhotoFilter').onchange=renderDoubaoSelection;
  $('selectPendingDoubao').onclick=()=>{
    doubaoSelection.clear();
    doubaoPhotoQuery.value='';
    $('doubaoPhotoFilter').value='todo';
    current.photos.filter(photo=>doubaoPhotoState(photo)==='todo').forEach(photo=>doubaoSelection.add(photo.id));
    renderDoubaoSelection();
  };
  $('selectAllDoubao').onclick=()=>{
    visibleDoubaoPhotos.forEach(photo=>doubaoSelection.add(photo.id));
    renderDoubaoSelection();
  };
  $('clearDoubao').onclick=()=>{
    doubaoSelection.clear();
    renderDoubaoSelection();
    if (doubaoShowingSelected) showSelectedDoubao.focus();
  };
  showSelectedDoubao.onclick=()=>{
    if (!doubaoShowingSelected) doubaoFilterScroll=doubaoPhotoList.scrollTop;
    doubaoShowingSelected=!doubaoShowingSelected;
    renderDoubaoSelection();
    doubaoPhotoList.scrollTop=doubaoShowingSelected ? 0 : doubaoFilterScroll;
  };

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

  let singleAiPromptRequest;
  async function openSingleAiPhoto(photo,context) {
    if (doubaoCreating || current?.visit.id!==photo.visit) return;
    doubaoOpen=null;
    $('doubaoTitle').textContent='AI识图';
    $('doubaoError').textContent='';
    for (const id of ['doubaoSelection','doubaoTask','doubaoAdoption','singleAiPromptLabel']) $(id).hidden=true;
    $('singleAiPhotoName').textContent=photoDisplayName(photo,context);
    $('singleAiPhoto').hidden=false;
    const dialog=$('doubaoDialog'), preparing=$('doubaoPreparing'), copyButton=$('copySingleAiPrompt');
    copyButton.disabled=true;
    preparing.textContent='正在生成提示词预览…';
    preparing.hidden=false;
    dialog.showModal();
    const request=api('ai-photo-prompt',undefined,{visit:photo.visit,photo:photo.id});
    singleAiPromptRequest=request;
    const active=()=>singleAiPromptRequest===request && dialog.open && !$('singleAiPhoto').hidden;
    try {
      const preview=await request;
      if (!active()) return;
      $('singleAiPromptPreview').value=preview.prompt;
      $('singleAiPromptLabel').hidden=false;
      copyButton.onclick=()=>createSinglePhotoJob(photo,preview.id);
      copyButton.disabled=false;
    } catch (error) {
      if (active()) $('doubaoError').textContent=error.message;
    } finally {
      if (active()) preparing.hidden=true;
    }
  }

  async function createSinglePhotoJob(photo,previewId) {
    if (doubaoCreating || current?.visit.id!==photo.visit) return;
    const visit=current.visit.id;
    const dialog=$('doubaoDialog');
    const preparing=$('doubaoPreparing'), copyButton=$('copySingleAiPrompt');
    doubaoCreating=true;
    copyButton.disabled=true;
    $('doubaoError').textContent='';
    preparing.textContent='正在创建任务…';
    preparing.hidden=false;
    const request=api('create-doubao-job',{visit,photos:[photo.id],review_photo:true,preview_id:previewId});
    const clipboard=copyPreparedPrompt(request);
    try {
      const job=await request;
      if (current?.visit.id!==visit) return;
      if (dialog.open) showDoubaoJob(job);
      refreshJobs();
      const copied=await clipboard;
      if (!dialog.open || doubaoOpen?.id!==job.id) return;
      if (copied) showAiPromptCopied();
      else await copyDoubaoPrompt();
    } catch (error) {
      if (current?.visit.id===visit && dialog.open) $('doubaoError').textContent=error.message;
    } finally {
      doubaoCreating=false;
      copyButton.disabled=false;
      preparing.hidden=true;
    }
  }

  function copyPreparedPrompt(request) {
    if (!navigator.clipboard?.write || typeof ClipboardItem!=='function') return false;
    const ready=request.then(job=>new Blob([job.prompt],{type:'text/plain'}));
    ready.catch(()=>{});
    try {
      return navigator.clipboard.write([new ClipboardItem({'text/plain':ready})]).then(()=>true,()=>false);
    } catch {
      return false;
    }
  }

  async function openDoubaoJob(id, reopen=true) {
    const visit=current.visit.id;
    try {
      const job=await api('doubao-job',undefined,{visit,id});
      if(current?.visit.id!==visit || (reopen && doubaoCreating))return;
      if(!reopen && (!$('doubaoDialog').open || doubaoOpen?.id!==id))return;
      showDoubaoJob(job);
      if(!$('doubaoDialog').open)$('doubaoDialog').showModal();
    } catch(error){
      if (current?.visit.id!==visit) return;
      if ($('visitTasks').open && !$('doubaoDialog').open) $('visitTasksError').textContent=error.message;
      else pageError(error);
    }
  }

  function showDoubaoJob(job) {
    doubaoOpen=job;
    $('doubaoTitle').textContent=job.review_photo?'AI识图':'AI 整理';
    $('singleAiPhoto').hidden=true;
    $('doubaoPreparing').hidden=true;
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

  function doubaoPhotoLookup(job) {
    const visitPhotos=new Map(current.photos.map(photo=>[photo.id,photo]));
    return new Map(job.photos.map(({id,photo,original})=>[id,{photo:visitPhotos.get(photo),original}]));
  }

  function doubaoPhotoPreviews(photos,byKey) {
    const grid=elem('div','','photo-grid doubao-result-photos');
    for (const {id,name} of photos) {
      const {photo,original=id}=byKey.get(id) || {};
      if (photo) grid.append(photoCard(photo,current,null,name || original));
      else grid.append(elem('p',original+' · 照片不可用','muted'));
    }
    return grid;
  }

  function renderDoubaoResult(job,resultVersion=null) {
    doubaoView={job,resultVersion};
    const result=$('doubaoResult');
    result.replaceChildren();
    if(job.state!=='done')return;
    const byKey=doubaoPhotoLookup(job);
    const referencePhotos=new Set(job.reference_photos);
    const pending=new Map(current.draft.groups.flatMap(group=>group.photos.map(id=>[id,'draft:'+group.id])));
    const savedNames=new Map([
      ...current.draft.groups.map(group=>['draft:'+group.id,group.name || '未命名分组']),
      ...current.artifacts.map(artifact=>[artifact.id,artifact.name]),
    ]);
    for(const [index,group] of job.result.groups.entries()){
      const details=elem('details');
      const related=group.photos.map(({id})=>byKey.get(id)?.photo).filter(Boolean);
      const archived=new Set(related.flatMap(photo=>photo.artifacts));
      const liveGroups=new Set(archived);
      const targets=new Set(archived);
      for (const {id} of group.photos) {
        const draft=pending.get(byKey.get(id)?.photo?.id);
        if (draft) {
          liveGroups.add(draft);
          if (job.review_photo || referencePhotos.has(id)) targets.add(draft);
        }
      }
      const adopted=new Set(Object.keys(group.adoptions || {}));
      const remaining=[...targets].some(id=>!adopted.has(id));
      const linked=group.candidate_reason ? [...liveGroups].filter(id=>adopted.has(id)) : [...liveGroups];
      const originalName=group.fields.name;
      const shownName=!resultVersion && linked.length===1 ? savedNames.get(linked[0]) || originalName : originalName;
      const allPhotosGrouped=related.length===group.photos.length
        && related.every(photo=>photo.artifacts.length || pending.has(photo.id));
      const destination=!resultVersion && group.candidate_reason && liveGroups.size===1 && allPhotosGrouped
        ? savedNames.get(liveGroups.values().next().value) : '';
      const placement=destination && destination!==shownName ? '照片现归入「'+destination+'」' : '';
      const label=resultVersion ? '历史结果' : adopted.size ? (remaining?'部分文物已采纳':'已采纳资料')
        : group.candidate_reason ? (placement && remaining?'资料待核对':'补充资料候选') : '已加入待确认';
      details.append(elem('summary',[shownName,placement,label].filter(Boolean).join(' · ')));
      if (shownName!==originalName) details.append(elem('p','AI 建议名称 · '+originalName,'muted'));
      if(group.candidate_reason)details.append(elem('p',group.candidate_reason,'muted'));
      details.append(doubaoPhotoPreviews(group.photos,byKey));
      details.append(facts(catalogData.fields.filter(([key])=>key!=='name').map(([key,title])=>[title,group.fields[key]]),'archive-facts'));
      if(group.candidate_reason){
        for(const photo of group.photos){
          const attributes=[['照片名称',photo.name],['角色',photo.role],['照片说明',photo.description],['展签文字',photo.label_text]];
          if(!attributes.some(([,value])=>value))continue;
          details.append(elem('h3',byKey.get(photo.id)?.original || photo.id),facts(attributes,'archive-facts'));
        }
      }
      if(group.conflicts)details.append(elem('h3','资料分歧'),elem('p',group.conflicts,'notes'));
      const row=elem('div','','doubao-result-row');
      const actions=elem('div','','actions');
      if (related.length) {
        const regroup=button('调整分组',()=>openReviewFromDoubao(related.map(photo=>photo.id),group.draft_id && 'draft:'+group.draft_id),'quiet');
        regroup.setAttribute('aria-haspopup','dialog');
        actions.append(regroup);
      }
      if(resultVersion && (archived.size || related.some(photo=>pending.has(photo.id)))){
        actions.append(button('回退到此版本',()=>openDoubaoAdoption(job.id,index,resultVersion)));
      } else if(!resultVersion && group.candidate_reason && remaining){
        const adopt=button('采纳结果',()=>openDoubaoAdoption(job.id,index));
        adopt.dataset.doubaoAdopt='';
        actions.append(adopt);
      }
      row.append(details);
      if (actions.childElementCount) row.append(actions);
      result.append(row);
    }
    const scenes=job.result.scenes || [];
    const sceneToolbar=elem('div','','heading doubao-scene-toolbar');
    let pendingGroups=0,pendingPhotos=0,ungroupedPhotos=0;
    if (scenes.length && !resultVersion) result.append(sceneToolbar);
    for(const [index,scene] of scenes.entries()){
      const details=elem('details');
      const entries=doubaoSceneEntries(scene,byKey,pending);
      const editable=entries.filter(entry=>!entry.locked);
      const confirmed=editable.filter(entry=>entry.confirmed).length;
      const batchable=editable.filter(entry=>!entry.confirmed && entry.photo.meta.scene).length;
      if (batchable) pendingGroups++;
      pendingPhotos+=batchable;
      ungroupedPhotos+=editable.length-confirmed-batchable;
      const status=resultVersion ? '历史结果' : !editable.length ? '无可核对照片'
        : confirmed===editable.length ? '已确认' : confirmed ? '部分已确认' : '待确认';
      const names=new Set(editable.map(({photo})=>photo.meta.scene?.name));
      const [destination]=names;
      const placement=!resultVersion && names.size===1 && destination && destination!==scene.name
        ? '照片现归入「'+destination+'」' : '';
      details.append(elem('summary',[scene.name,scene.category===scene.name?'':scene.category,placement,status].filter(Boolean).join(' · ')));
      if(scene.era){
        const names=new Map(catalogData.fields);
        details.append(facts(Object.keys(scene.era).map(key=>[names.get(key),archiveValue(scene.era,key)]),'archive-facts'));
      }
      details.append(doubaoPhotoPreviews(scene.photos,byKey));
      const photos=elem('ul');
      for(const photo of scene.photos){
        const lines=[photo.name || byKey.get(photo.id)?.original || photo.id,photo.description,scene.skipped?.[photo.id]];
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
      if (!resultVersion && editable.length) {
        const actions=elem('div','','actions');
        const reviewScene=button(confirmed===editable.length?'修正场景':'核对场景',()=>openDoubaoScene(index));
        reviewScene.setAttribute('aria-haspopup','dialog');
        actions.append(reviewScene);
        row.append(actions);
      }
      result.append(row);
    }
    if (scenes.length && !resultVersion) {
      const title=elem('div','','actions');
      const scope=elem('span',pendingPhotos?'待确认 '+pendingGroups+' 组 · '+pendingPhotos+' 张':'没有待批量确认的照片','muted');
      if (ungroupedPhotos) scope.textContent+=' · '+ungroupedPhotos+' 张未归入场景，请单独核对';
      title.append(elem('h3','场景照片'),scope);
      const status=elem('p');
      status.setAttribute('role','status');
      const confirmAll=button('批量确认场景',()=>confirmDoubaoScenes(confirmAll,status));
      confirmAll.disabled=!pendingPhotos;
      const actions=elem('div','','actions');
      actions.append(status,confirmAll);
      sceneToolbar.append(title,actions);
    }
    if(job.result.unassigned.length){
      const details=elem('details');
      details.append(elem('summary','未归组（'+job.result.unassigned.length+'）'),
        doubaoPhotoPreviews(job.result.unassigned.map(id=>({id})),byKey));
      result.append(details);
    }
  }

  function doubaoSceneEntries(scene,byKey,pending) {
    const confirmed=new Set(scene.reviewed || []);
    return scene.photos.map(suggested=>{
      const {photo,original=suggested.id}=byKey.get(suggested.id) || {};
      const locked=!photo || photo.artifacts.length>0 || pending.has(photo.id);
      return {suggested,photo,original,locked,confirmed:!locked && !!photo.meta.scene && confirmed.has(suggested.id)};
    });
  }

  async function confirmDoubaoScenes(control,status) {
    const view=doubaoView, visit=current.visit.id;
    const {job}=view;
    const group=job.result.groups.length;
    const position=rememberDoubaoResultPosition(group);
    const stillOpen=()=>current?.visit.id===visit && doubaoView===view && $('doubaoDialog').open;
    control.disabled=true;
    status.textContent='正在确认…';
    try {
      const saved=await api('confirm-doubao-scenes',{visit,job:job.id,version:job.version});
      if (!stillOpen()) return;
      showDetail(saved.detail);
      doubaoOpen={...job,result:saved.result};
      renderDoubaoResult(doubaoOpen);
      $('doubaoResult').querySelector('.doubao-scene-toolbar [role=status]').textContent=saved.confirmed_photos
        ? '已确认 '+saved.confirmed_groups+' 组 · '+saved.confirmed_photos+' 张' : '没有新增确认的照片';
      restoreDoubaoResultPosition({group,position});
    } catch (error) {
      if (stillOpen()){
        status.textContent=error.message;
        control.disabled=false;
      }
    }
  }

  const doubaoSceneDialog=$('doubaoSceneReview');
  const doubaoSceneForm=$('doubaoSceneForm');
  const doubaoSceneEraInputs=[...$('doubaoSceneEra').querySelectorAll('input')];
  let doubaoSceneEdit;

  function openDoubaoScene(index) {
    const view=doubaoView, scene=view.job.result.scenes[index];
    const pending=new Set(current.draft.groups.flatMap(group=>group.photos));
    const entries=doubaoSceneEntries(scene,doubaoPhotoLookup(view.job),pending);
    const editable=entries.filter(entry=>!entry.locked);
    if (!editable.length) {
      $('doubaoError').textContent='此场景已无可核对的照片。';
      return;
    }
    const currentScenes=editable.map(entry=>entry.photo.meta.scene);
    const first=currentScenes[0];
    const shared=first && currentScenes.every(item=>item?.name===first.name && item.category===first.category);
    const target=shared ? first : scene;
    const fields=doubaoSceneForm.elements;
    fields.category.replaceChildren(...catalogData.scene_categories.map(category=>new Option(category)));
    fields.category.value=target.category;
    fields.name.value=target.name;
    const existing=sceneGroups(current.photos);
    const setEra=era=>doubaoSceneEraInputs.forEach(input=>input.value=era?.[input.name] || '');
    function showSceneNames() {
      $('doubaoSceneNames').replaceChildren(...existing.filter(item=>item.category===fields.category.value)
        .map(item=>new Option(item.name)));
    }
    function useExistingEra() {
      const match=existing.find(item=>item.category===fields.category.value && item.name===fields.name.value.trim());
      if (match) setEra(match.era);
    }
    fields.category.onchange=()=>{showSceneNames();useExistingEra();};
    fields.name.onchange=useExistingEra;
    showSceneNames();
    setEra(target.era);
    $('doubaoSceneEra').open=Boolean(target.era);
    $('doubaoSceneSuggestion').textContent='AI 建议 · '+scene.name+' · '+scene.category;
    $('doubaoSceneError').textContent='';
    $('doubaoError').textContent='';
    $('saveDoubaoScene').textContent=editable.every(entry=>entry.confirmed)?'保存修正':'确认场景';
    doubaoSceneEdit={view,index,visit:current.visit.id,position:rememberDoubaoResultPosition(view.job.result.groups.length+index),
      saving:false,photos:[]};
    const list=$('doubaoScenePhotos');
    list.replaceChildren();
    for (const {suggested,photo,original,locked,confirmed} of entries) {
      const row=elem('section','','doubao-scene-photo');
      if (!photo) {
        row.append(elem('p',original+' · 照片不可用','muted'));
      } else {
        const image=photoCard(photo,current,null,suggested.name || original);
        row.append(image);
        const body=elem('div','','doubao-scene-photo-body');
        const saved=photo.meta.scene;
        if (locked) {
          body.append(elem('p','照片已有文物分组','muted'));
        } else {
          const label=elem('label','','checkbox');
          const checkbox=elem('input');
          checkbox.type='checkbox';
          checkbox.checked=shared || (saved ? saved.name===target.name && saved.category===target.category : !photo.meta.scene_manual);
          checkbox.onchange=syncDoubaoScene;
          label.append(checkbox,document.createTextNode('选择照片 · '+(photo.name || original)));
          body.append(label,elem('p',saved ? '当前场景 · '+saved.name+' · '+saved.category+(confirmed?' · 已确认':'') : '当前未归入场景','muted'));
          const currentValues={scene:saved || null,name:photo.name,description:photo.description,label_text:recognitionText(photo)};
          const edits=elem('details');
          edits.append(elem('summary','修改照片名称、说明与展牌文字'));
          const inputs=new Map();
          for (const [key,title,limit] of [['name','照片名称',500],['description','照片说明',12000],['label_text','展牌文字',120000]]) {
            const field=elem('label',title);
            const input=elem(key==='name'?'input':'textarea');
            input.maxLength=limit;
            input.value=currentValues[key];
            inputs.set(key,input);
            field.append(input);
            edits.append(field);
            if (suggested[key] && suggested[key]!==currentValues[key]) edits.append(elem('p','AI 建议 · '+suggested[key],'muted notes'));
          }
          body.append(edits);
          doubaoSceneEdit.photos.push({id:suggested.id,checkbox,current:currentValues,inputs});
        }
        row.append(body);
      }
      list.append(row);
    }
    syncDoubaoScene();
    doubaoSceneDialog.showModal();
  }

  function syncDoubaoScene() {
    const {photos,saving}=doubaoSceneEdit;
    const count=photos.filter(item=>item.checkbox.checked).length;
    $('doubaoSceneCount').textContent='已选 '+count+' 张照片';
    $('saveDoubaoScene').disabled=saving || !count;
    $('closeDoubaoScene').disabled=saving;
  }

  doubaoSceneDialog.addEventListener('cancel',event=>{
    if (doubaoSceneEdit?.saving) event.preventDefault();
  });
  doubaoSceneForm.onsubmit=async event=>{
    event.preventDefault();
    const edit=doubaoSceneEdit;
    if (!edit || edit.saving) return;
    if (edit.view!==doubaoView) {
      $('doubaoSceneError').textContent='AI 结果已更新，请返回结果后重新核对。';
      return;
    }
    const fields=doubaoSceneForm.elements;
    const photos=edit.photos.filter(item=>item.checkbox.checked).map(({id,current,inputs})=>({
      id,current,changes:Object.fromEntries([...inputs].filter(([key,input])=>input.value!==current[key])
        .map(([key,input])=>[key,input.value])),
    }));
    if (!photos.length) return;
    edit.saving=true;
    syncDoubaoScene();
    $('doubaoSceneError').textContent='';
    const {job}=edit.view;
    try {
      const saved=await api('review-doubao-scene',{visit:edit.visit,job:job.id,version:job.version,
        scene:edit.index,photos,name:fields.name.value,category:fields.category.value,
        era:Object.fromEntries(doubaoSceneEraInputs.map(input=>[input.name,input.value]))});
      if (edit!==doubaoSceneEdit || current?.visit.id!==edit.visit || !doubaoSceneDialog.open || doubaoView!==edit.view) return;
      showDetail(saved.detail);
      doubaoOpen={...job,result:saved.result};
      doubaoSceneDialog.close();
      renderDoubaoResult(doubaoOpen);
      restoreDoubaoResultPosition({group:job.result.groups.length+edit.index,position:edit.position});
    } catch (error) {
      if (edit===doubaoSceneEdit) $('doubaoSceneError').textContent=error.message;
    } finally {
      edit.saving=false;
      if (edit===doubaoSceneEdit) syncDoubaoScene();
    }
  };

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

  function doubaoResultSections() {
    return [...$('doubaoResult').querySelectorAll(':scope > details, :scope > .doubao-result-row > details')];
  }

  function rememberDoubaoResultPosition(group) {
    const dialog=$('doubaoDialog');
    const sections=doubaoResultSections();
    return {
      scrollTop:dialog.scrollTop,
      offset:sections[group].getBoundingClientRect().top-dialog.getBoundingClientRect().top,
      expanded:sections.map(section=>section.open),
    };
  }

  function restoreDoubaoResultPosition({group,position},{advance=false}={}) {
    const dialog=$('doubaoDialog');
    const sections=doubaoResultSections();
    sections.forEach((section,index)=>section.open=Boolean(position.expanded[index]));
    const entry=sections[group];
    dialog.scrollTop=entry
      ? dialog.scrollTop+entry.getBoundingClientRect().top-dialog.getBoundingClientRect().top-position.offset
      : position.scrollTop;
    if (advance) {
      for (const section of sections.slice(group)) {
        const action=section.parentElement.querySelector(':scope > .actions > [data-doubao-adopt]');
        if (!action) continue;
        if (section!==entry) {
          const bounds=dialog.getBoundingClientRect();
          const offset=section.getBoundingClientRect().top-bounds.top-16;
          const overflow=action.getBoundingClientRect().bottom-bounds.bottom+12;
          dialog.scrollTop+=Math.max(0,offset,overflow);
        }
        action.focus({preventScroll:true});
        return;
      }
    }
    entry?.querySelector('summary')?.focus({preventScroll:true});
  }

  async function openDoubaoAdoption(job,group,resultVersion=null) {
    const visit=current.visit.id;
    $('doubaoError').textContent='';
    try {
      const view=doubaoView;
      const position=$('doubaoAdoption').hidden ? rememberDoubaoResultPosition(group) : doubaoAdoption.position;
      const query={visit,job,group};
      if(resultVersion)query.result_version=resultVersion;
      const preview=await api('doubao-candidate',undefined,query);
      if(current?.visit.id!==visit || doubaoOpen?.id!==job || !$('doubaoDialog').open)return;
      if(doubaoView!==view || Number($('doubaoVersion').value)!==(resultVersion || doubaoOpen.version))return;
      doubaoAdoption={visit,job,group,view,resultVersion,position,targets:preview.targets,saving:false};
      $('doubaoTask').hidden=true;
      $('doubaoAdoption').hidden=false;
      $('doubaoAdoptionTitle').textContent=(resultVersion?'回退到第 '+resultVersion+' 版':'采纳 AI 结果')+' · '+preview.name;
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
    const count=$('doubaoChanges').querySelectorAll('[data-adoption-field]:checked').length
      + Number($('doubaoUseEditedSources').checked);
    $('doubaoAdoptionCount').textContent=count ? '已选 '+count+' 项' : '';
    $('doubaoAdoptionSave').disabled=!count || doubaoAdoption.saving;
  }

  function renderDoubaoAdoptionPhotos(target) {
    const {view,group}=doubaoAdoption;
    const byKey=doubaoPhotoLookup(view.job);
    const photos=view.job.result.groups[group].photos;
    const draftId=target?.id.startsWith('draft:') ? target.id.slice('draft:'.length) : null;
    const draft=draftId && current.draft.groups.find(item=>item.id===draftId);
    const related=target ? photos.filter(({id})=>{
      const photo=byKey.get(id)?.photo;
      return photo && (draftId ? draft?.photos.includes(photo.id) : photo.artifacts.includes(target.id));
    }) : photos;
    $('doubaoAdoptionPhotoList').replaceChildren(related.length ? doubaoPhotoPreviews(related,byKey)
      : elem('p','所选档案暂无可预览的候选照片。','muted'));
    const regroup=$('reviewDoubaoAdoptionPhotos');
    const available=related.map(({id})=>byKey.get(id)?.photo?.id).filter(Boolean);
    regroup.disabled=!available.length;
    regroup.onclick=()=>openReviewFromDoubao(available,target && (draftId ? target.id : 'artifact:'+target.id));
  }

  const archiveLongFields=['description','notes','context','provenance','inscription','inscription_reading'];

  function doubaoFieldInput(change) {
    const choices=change.field==='object_status' ? catalogData.object_statuses
      : change.photo && change.field==='role' ? catalogData.photo_roles.filter(role=>role!=='环境照') : null;
    const multiline=archiveLongFields.includes(change.field) || change.field==='label_text';
    const input=elem(choices?'select':multiline?'textarea':'input');
    input.dataset.adoptionValue='';
    input.setAttribute('aria-label','编辑'+change.label+(change.photo_name ? ' · '+change.photo_name : ''));
    const value=change.suggested ?? change.current;
    if (choices) input.append(new Option('未填写',''),...[...new Set([...choices,value].filter(Boolean))].map(item=>new Option(item)));
    else input.placeholder='未填写';
    if (multiline) input.rows=3;
    input.value=value;
    return input;
  }

  function showDoubaoFields(showAll) {
    const toggle=$('doubaoToggleFields');
    toggle.setAttribute('aria-pressed',String(showAll));
    toggle.textContent=showAll ? '只看变化' : '显示全部字段';
    for (const row of $('doubaoChanges').querySelectorAll('[data-no-suggestion]')) {
      row.hidden=!showAll && !row.querySelector('[data-adoption-field]').checked;
    }
  }

  function renderDoubaoChanges() {
    const target=doubaoTarget();
    const historical=Boolean(doubaoAdoption.resultVersion);
    const fields=target?.changes.filter(change=>change.field!=='sources') || [];
    const changes=$('doubaoChanges');
    changes.replaceChildren();
    const sources=$('doubaoSourceChanges'), sourceChoice=$('doubaoUseEditedSources');
    sources.open=false;
    sources.hidden=!target;
    sourceChoice.checked=false;
    $('doubaoSourceEditor').replaceChildren();
    if (target) $('doubaoSourceEditor').append(archiveSourceEditor(target.sources,()=>{
      sourceChoice.checked=true;
      syncDoubaoChanges();
    }));
    $('doubaoAdoptionTargetName').textContent=target ? (historical?'回退档案 · ':'更新档案 · ')+target.name : '';
    renderDoubaoAdoptionPhotos(target);
    $('doubaoCompareControls').hidden=!fields.length;
    if(fields.length){
      const table=elem('table','','doubao-change-list'), head=elem('thead'), body=elem('tbody');
      const headings=elem('tr');
      for(const name of ['选择字段','当前值','拟保存值']){
        const column=elem('th',name);
        column.scope='col';
        headings.append(column);
      }
      head.append(headings);
      for(const change of fields){
        const row=elem('tr'), field=elem('td'), label=elem('label','','checkbox');
        const check=document.createElement('input');
        check.dataset.adoptionField='';
        check.type='checkbox';
        check.value=change.id;
        const editor=doubaoFieldInput(change);
        const initial=editor.value;
        const hasSuggestion=change.suggested!==null;
        const reset=hasSuggestion ? button(historical?'恢复历史值':'恢复 AI 建议',()=>{
          editor.value=initial;
          editor.oninput();
        },'quiet doubao-reset-value') : null;
        if (reset) reset.hidden=true;
        if (!hasSuggestion) row.dataset.noSuggestion='';
        check.disabled=!hasSuggestion;
        editor.oninput=()=>{
          const differs=editor.value.trim()!==change.current;
          check.disabled=!differs;
          check.checked=differs;
          if (!hasSuggestion) row.hidden=false;
          if (reset) reset.hidden=editor.value===initial;
          syncDoubaoChanges();
        };
        const caption=elem('span',change.label);
        if(change.photo_name)caption.append(elem('small',change.photo_name));
        label.append(check,caption);
        field.append(label);
        const currentCell=elem('td'), editorCell=elem('td');
        currentCell.append(elem('p',change.current || '未填写',change.current ? 'notes' : 'muted'));
        editorCell.append(editor);
        if (reset) editorCell.append(reset);
        row.append(field,currentCell,editorCell);
        body.append(row);
      }
      table.append(head,body);
      changes.append(elem('p','编辑拟保存值会自动勾选对应字段。','muted doubao-edit-hint'),table);
      showDoubaoFields(!fields.some(change=>change.suggested!==null));
    } else {
      const message=target?(historical?'当前档案与该版本已有字段一致。':'当前资料与候选值一致。')
        : doubaoAdoption.targets.length?'请选择要更新的档案。':'这组照片目前没有可更新的文物档案。';
      changes.append(elem('p',message,'muted'));
    }
    syncDoubaoChanges();
  }

  $('doubaoAdoptionTarget').onchange=renderDoubaoChanges;
  $('doubaoToggleFields').onclick=()=>showDoubaoFields($('doubaoToggleFields').getAttribute('aria-pressed')!=='true');
  $('doubaoUseEditedSources').onchange=syncDoubaoChanges;
  $('doubaoChanges').onchange=syncDoubaoChanges;
  $('doubaoAdoptionBack').onclick=()=>{
    $('doubaoTask').hidden=false;
    $('doubaoAdoption').hidden=true;
    $('doubaoError').textContent='';
    restoreDoubaoResultPosition(doubaoAdoption);
  };
  for(const [id,checked] of [['doubaoSelectChanges',true],['doubaoClearChanges',false]]){
    $(id).onclick=()=>{
      $('doubaoChanges').querySelectorAll('[data-adoption-field]:enabled').forEach(input=>input.checked=checked);
      if (!checked) $('doubaoUseEditedSources').checked=false;
      syncDoubaoChanges();
    };
  }
  $('doubaoAdoption').onsubmit=async event=>{
    event.preventDefault();
    const adoption=doubaoAdoption, target=doubaoTarget();
    if(!target || adoption.saving)return;
    const selected=[...$('doubaoChanges').querySelectorAll('[data-adoption-field]:checked')];
    const changes=selected.map(input=>input.value);
    const edits=Object.fromEntries(selected.map(input=>[input.value,input.closest('tr').querySelector('[data-adoption-value]').value]));
    const sources=$('doubaoUseEditedSources').checked ? readArchiveSources($('doubaoSourceEditor')) : undefined;
    if(!changes.length && !sources)return;
    const form=event.target;
    adoption.saving=true;
    form.inert=true;
    $('doubaoError').textContent='';
    try {
      const {visit,job,group,resultVersion,view}=adoption;
      const previousDraft=current.draft;
      const saved=await api('adopt-doubao-result',{visit,job,group,result_version:resultVersion,target:target.id,version:target.version,
        changes,edits,sources});
      if(current?.visit.id!==visit)return;
      await reloadArchive();
      if (current?.visit.id===visit && $('visitReview').open) {
        if (JSON.stringify(review)===JSON.stringify(previousDraft)) setSavedReview();
        renderReview();
      }
      await openDoubaoJob(job,false);
      if(doubaoOpen?.id===job && $('doubaoDialog').open){
        if(resultVersion){
          $('doubaoVersion').value=resultVersion;
          renderDoubaoResult(view.job,resultVersion);
        }
        $('doubaoTaskStatus').textContent+=' · 本次'+(resultVersion?'回退 ':'更新 ')+saved.updated+' 项';
        restoreDoubaoResultPosition(adoption,{advance:!resultVersion});
      }
    } catch(error){$('doubaoError').textContent=error.message;}
    finally {adoption.saving=false;form.inert=false;}
  };

  function showAiPromptCopied() {
    $('doubaoCopyStatus').textContent='已复制，可粘贴到 AI 工具。';
  }

  async function copyDoubaoPrompt() {
    try {
      await navigator.clipboard.writeText($('doubaoPrompt').value);
      showAiPromptCopied();
    } catch {
      $('doubaoPrompt').select();
      $('doubaoCopyStatus').textContent='提示词已选中，可按系统复制快捷键。';
    }
  }
  $('copyDoubaoPrompt').onclick=copyDoubaoPrompt;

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

  $('showReview').onclick = () => {
    const selected=displayedConfirmableGroups.find(id=>checkedGroups.has(id)) || confirmableGroups.find(id=>checkedGroups.has(id));
    openReview(selected ? 'draft:'+selected : '');
  };
  const reviewSearch=$('reviewSearch');
  const reviewQuery=$('reviewQuery');
  const reviewSearchResults=$('reviewSearchResults');
  const reviewSearchMatches=$('reviewSearchMatches');
  const reviewSearchStatus=$('reviewSearchStatus');
  const reviewSelectionNav=$('reviewSelectionNav');
  const reviewSelectionJump=$('reviewSelectionJump');
  const clearReviewSelection=$('clearReviewSelection');
  const reviewCount=$('reviewCount');
  const reviewSelectedGroups=$('reviewSelectedGroups');
  const reviewSelectedLinks=$('reviewSelectedLinks');
  let reviewAiOrigin;
  let reviewSavedGroups='';

  function setSavedReview(draft=current.draft) {
    review=structuredClone(draft);
    reviewSavedGroups=JSON.stringify(review.groups);
  }

  function reviewHasChanges() {
    return JSON.stringify(review.groups)!==reviewSavedGroups;
  }

  function openReviewFromDoubao(photos,preferred) {
    if (!current || galleryBusy || $('visitReview').open) return;
    const selected=new Set(photos);
    const groups=orderedVisitGroups(current.draft).filter(group=>group.photos.some(photo=>selected.has(photo.id)));
    const source=groups.find(group=>group.ref===preferred) || groups[0];
    if (!source) return;
    const adoption=$('doubaoAdoption').hidden ? null : doubaoAdoption;
    reviewAiOrigin={route,detail:current,view:doubaoView,adoption};
    $('closeReview').textContent='返回 AI 结果';
    openReview(source.ref);
  }

  $('visitReview').addEventListener('cancel',event=>{
    if (reviewBusy || (reviewHasChanges() && !confirm('分组草稿还有未保存的改动。要放弃这些改动并关闭吗？'))) {
      event.preventDefault();
    }
  });
  $('visitReview').addEventListener('close',()=>{
    const origin=reviewAiOrigin;
    reviewAiOrigin=null;
    $('closeReview').textContent='关闭';
    if (!origin || origin.route!==route || current===origin.detail || !$('doubaoDialog').open) return;
    if (doubaoView!==origin.view) return;
    const {view,adoption}=origin;
    renderDoubaoResult(view.job,view.resultVersion);
    if (adoption && doubaoAdoption===adoption && !$('doubaoAdoption').hidden) {
      openDoubaoAdoption(view.job.id,adoption.group,view.resultVersion);
    }
  });

  function openReview(ref='') {
    if (!current || galleryBusy) return;
    setSavedReview();
    reviewedSelection.clear();
    reviewDestination='';
    closeGroupDestination();
    closeSelectedGroups();
    $('reviewError').textContent = '';
    reviewQuery.value='';
    reviewSearchResults.hidden=true;
    reviewSearchStatus.textContent='';
    renderReview();
    $('visitReview').showModal();
    $('reviewGroups').scrollTop=0;
    if (ref) focusReviewGroup(ref,{edit:false});
  }

  function focusReviewGroup(ref,{edit=true}={}) {
    const list=$('reviewGroups');
    const group=[...list.children].find(panel=>panel.dataset.groupId===ref);
    if (!group) return;
    (edit ? group.querySelector('input') || group : group).focus({preventScroll:true});
    list.scrollTop+=group.getBoundingClientRect().top-list.getBoundingClientRect().top;
  }

  const normalizeReviewName=value=>value.normalize('NFKC').trim().toLowerCase();
  function renderReviewSearch() {
    const query=normalizeReviewName(reviewQuery.value);
    if (!query) {
      reviewSearchMatches.replaceChildren();
      reviewSearchResults.hidden=true;
      reviewSearchStatus.textContent='';
      return;
    }
    const matches=[];
    for (const group of $('reviewGroups').children) {
      const {groupId,searchName,searchKind}=group.dataset;
      if (!searchName || !normalizeReviewName(searchName).includes(query)) continue;
      const row=elem('li');
      const control=button('',()=>{
        reviewSearchResults.hidden=true;
        focusReviewGroup(groupId,{edit:false});
        reviewSearchStatus.textContent='已定位到「'+searchName+'」。';
      });
      control.append(elem('span',searchName),elem('small',searchKind));
      row.append(control);
      matches.push(row);
    }
    reviewSearchMatches.replaceChildren(...matches);
    $('reviewSearchEmpty').hidden=Boolean(matches.length);
    reviewSearchResults.hidden=false;
    reviewSearchStatus.textContent=matches.length ? '找到 '+matches.length+' 个分组。' : '没有找到匹配的分组。';
  }

  reviewQuery.oninput=renderReviewSearch;
  reviewQuery.onfocus=()=>{ if (reviewSearchResults.hidden) renderReviewSearch(); };
  reviewQuery.onclick=()=>{ if (reviewSearchResults.hidden) renderReviewSearch(); };
  reviewSearch.onsubmit=event=>{
    event.preventDefault();
    if (reviewSearchResults.hidden) renderReviewSearch();
    reviewSearchMatches.querySelector('button')?.click();
  };
  reviewSearch.addEventListener('keydown',event=>{
    if (event.isComposing || reviewSearchResults.hidden) return;
    if (event.key==='Escape') {
      event.preventDefault();
      reviewQuery.focus();
      reviewSearchResults.hidden=true;
    } else if (['ArrowDown','ArrowUp'].includes(event.key)) {
      const choices=[...reviewSearchMatches.querySelectorAll('button')];
      const currentIndex=choices.indexOf(event.target);
      if (!choices.length || (currentIndex<0 && event.key==='ArrowUp')) return;
      event.preventDefault();
      const index=currentIndex+(event.key==='ArrowDown' ? 1 : -1);
      (index<0 ? reviewQuery : choices[Math.min(index,choices.length-1)]).focus();
    }
  });
  reviewSearch.addEventListener('focusout',event=>{
    if (event.relatedTarget && !reviewSearch.contains(event.relatedTarget)) reviewSearchResults.hidden=true;
  });
  $('visitReview').addEventListener('pointerdown',event=>{
    if (!reviewSearch.contains(event.target)) reviewSearchResults.hidden=true;
    if (!$('groupDestinationPicker').contains(event.target)) closeGroupDestination();
    if (!reviewSelectionNav.contains(event.target)) closeSelectedGroups();
  });

  function closeSelectedGroups(restoreFocus=false) {
    reviewSelectedGroups.hidden=true;
    reviewSelectionJump.setAttribute('aria-expanded','false');
    if (restoreFocus) reviewSelectionJump.focus();
  }

  function renderSelectedGroups(counts) {
    const links=[];
    for (const panel of $('reviewGroups').children) {
      const {groupId,searchKind,searchName,selectionName}=panel.dataset;
      if (!counts.has(groupId)) continue;
      const name=searchName || (searchKind==='待确认' ? '未命名分组' : selectionName);
      const row=elem('li');
      const link=button('',()=>{
        closeSelectedGroups();
        focusReviewGroup(groupId,{edit:false});
      });
      link.append(elem('span',name),elem('small',counts.get(groupId)+' 张'));
      row.append(link);
      links.push(row);
    }
    reviewSelectedLinks.replaceChildren(...links);
  }

  reviewSelectionJump.onclick=()=>{
    if (!reviewSelectedGroups.hidden) return closeSelectedGroups();
    reviewSelectedGroups.hidden=false;
    reviewSelectionJump.setAttribute('aria-expanded','true');
    updateReviewSelection();
    reviewSelectedLinks.querySelector('button')?.focus();
  };
  reviewSelectionNav.addEventListener('keydown',event=>{
    if (event.key!=='Escape' || reviewSelectedGroups.hidden) return;
    event.preventDefault();
    closeSelectedGroups(true);
  });
  reviewSelectionNav.addEventListener('focusout',event=>{
    if (event.relatedTarget && !reviewSelectionNav.contains(event.relatedTarget)) closeSelectedGroups();
  });

  const groupDestination=$('groupDestination');
  const destinationPanel=$('groupDestinationPanel');
  const destinationQuery=$('groupDestinationQuery');
  const destinationMatches=$('groupDestinationMatches');
  const pinyinOrder=new Intl.Collator('zh-u-co-pinyin',{numeric:true});
  let reviewDestination='', reviewDestinations=[];

  function groupChoices(){
    reviewDestinations=[
      ...review.groups.map((group,index)=>({id:'draft:'+group.id,name:group.name || '未命名分组 '+(index+1),kind:'待确认'})),
      ...current.artifacts.map(artifact=>({id:'artifact:'+artifact.id,name:artifact.name,kind:'已归档'})),
    ].sort((a,b)=>pinyinOrder.compare(a.name,b.name));
    reviewDestinations.unshift({id:'ungrouped',name:'移出所选分组',kind:''});
    const selected=reviewDestinations.find(option=>option.id===reviewDestination);
    if (!selected) reviewDestination='';
    $('groupDestinationLabel').textContent=selected?.name || '选择目标分组';
    if (!destinationPanel.hidden) renderGroupDestination();
  }

  function renderGroupDestination(){
    const name=destinationQuery.value.trim();
    const query=normalizeReviewName(name);
    const matches=reviewDestinations.filter(option=>normalizeReviewName(option.name).includes(query));
    destinationMatches.replaceChildren(...matches.map(option=>{
      const item=elem('li');
      const choice=button('',()=>{
        reviewDestination=option.id;
        $('groupDestinationLabel').textContent=option.name;
        closeGroupDestination(true);
        updateReviewSelection();
      });
      if (option.id===reviewDestination) choice.setAttribute('aria-current','true');
      choice.append(elem('span',option.name));
      if (option.kind) choice.append(elem('small',option.kind));
      item.append(choice);
      return item;
    }));
    if (query && !matches.some(option=>normalizeReviewName(option.name)===query)) {
      const item=elem('li');
      item.append(button('新建「'+name+'」',()=>{
        closeGroupDestination(true);
        addReviewGroup(name,'已新建「'+name+'」为目标分组。');
      },'destination-create'));
      destinationMatches.append(item);
    }
  }

  function closeGroupDestination(restoreFocus=false){
    if (destinationPanel.hidden) return;
    destinationPanel.hidden=true;
    groupDestination.setAttribute('aria-expanded','false');
    if (restoreFocus) groupDestination.focus();
  }

  groupDestination.onclick=()=>{
    if (!destinationPanel.hidden) return closeGroupDestination();
    destinationPanel.hidden=false;
    groupDestination.setAttribute('aria-expanded','true');
    destinationQuery.value='';
    renderGroupDestination();
    destinationQuery.focus();
  };
  destinationQuery.oninput=renderGroupDestination;
  $('groupDestinationPicker').addEventListener('focusout',event=>{
    if (event.relatedTarget && !event.currentTarget.contains(event.relatedTarget)) closeGroupDestination();
  });
  destinationPanel.addEventListener('keydown',event=>{
    if (event.isComposing) return;
    if (event.key==='Escape') {
      event.preventDefault();
      closeGroupDestination(true);
    } else if (event.target===destinationQuery && (event.key==='Enter' || event.key==='ArrowDown')) {
      event.preventDefault();
      const first=destinationMatches.querySelector('button');
      if (event.key==='Enter') first?.click();
      else first?.focus();
    } else if (event.key==='ArrowDown' || event.key==='ArrowUp') {
      const choices=[...destinationMatches.querySelectorAll('button')];
      const index=choices.indexOf(event.target);
      if (index<0) return;
      event.preventDefault();
      const next=index+(event.key==='ArrowDown'?1:-1);
      (next<0 ? destinationQuery : choices[Math.min(next,choices.length-1)]).focus();
    }
  });

  function updateReviewSelection(message='') {
    $('moveGroupPhotos').disabled = reviewBusy || !reviewedSelection.size || !reviewDestination;
    $('saveGroups').disabled=reviewBusy || !reviewHasChanges();
    const selection=[...reviewedSelection.values()];
    const sources=new Set(selection.map(item=>item.source));
    for (const control of $('reviewGroups').querySelectorAll('[data-split-source]')) {
      control.disabled=!sources.has(control.dataset.splitSource);
    }
    const count=new Set(selection.map(item=>item.photo)).size;
    const groups=new Map();
    for (const item of selection) groups.set(item.groupRef,(groups.get(item.groupRef) || 0)+1);
    for (const panel of $('reviewGroups').children) {
      const selected=groups.get(panel.dataset.groupId) || 0;
      const toggle=panel.querySelector('[data-review-group-size]');
      const allSelected=selected>0 && selected===Number(toggle.dataset.reviewGroupSize);
      toggle.textContent=allSelected ? '取消本组选择' : '选择整组';
      panel.querySelector('[data-clear-review-group]').hidden=!selected || allSelected;
    }
    reviewCount.textContent='已选 '+count+' 张照片 · '+groups.size+' 个分组';
    reviewSelectionJump.hidden=clearReviewSelection.hidden=!groups.size;
    if (!groups.size) closeSelectedGroups();
    else if (!reviewSelectedGroups.hidden) renderSelectedGroups(groups);
    $('reviewStatus').textContent=message;
  }

  clearReviewSelection.onclick=()=>{
    reviewedSelection.clear();
    for (const check of $('reviewGroups').querySelectorAll('.review-photo-actions input[type=checkbox]:checked')) {
      check.checked=false;
    }
    updateReviewSelection();
    reviewCount.focus({preventScroll:true});
  };

  function renderReview(message='') {
    const container=$('reviewGroups');
    const sections=orderedVisitGroups(review,{includeEmpty:true});
    container.replaceChildren();
    groupChoices();
    for (const group of sections) {
      const {draft,photos}=group;
      const panel=elem('section','','box review-group');
      panel.dataset.groupId=group.ref;
      panel.tabIndex=-1;
      const head=elem('div','','review-group-head control-row');
      const actions=elem('div','','actions review-group-actions control-row');
      panel.dataset.searchName=draft ? draft.name : group.loose ? '' : group.title;
      panel.dataset.searchKind=draft ? '待确认' : group.artifact ? '已归档' : '场景';
      panel.dataset.selectionName=group.title;
      const split=button('拆分所选',()=>splitReviewGroup(group.ref),'quiet');
      split.dataset.splitSource=group.ref;
      if (draft) {
        const name=document.createElement('input');
        name.value=draft.name;
        name.placeholder='文物或遗迹名称';
        name.setAttribute('aria-label','文物或遗迹名称');
        name.oninput=()=>{
          panel.dataset.searchName=draft.name=name.value;
          groupChoices();
          updateReviewSelection();
        };
        head.append(name);
        actions.append(button('确认归档',()=>confirmGroup(draft),'primary'),
          button('编辑档案',()=>openDraftEditor(draft)),
          split,
          button('删除分组',()=>openReviewDeletion(group),'quiet danger'));
        actions.firstChild.disabled=!photos.length;
      } else {
        const title=elem('div','','review-group-title');
        title.append(elem('h3',group.title));
        if (group.artifact) {
          title.append(elem('small','已归档','status-chip'));
          actions.append(button('编辑档案',()=>openArtifactEditor(group.artifact)),
            button('解除归档',()=>unarchiveGroup(group.artifact),'quiet'),split,
            button('删除分组',()=>openReviewDeletion(group),'quiet danger'));
        }
        head.append(title);
      }
      const selectionKey=photo=>JSON.stringify([group.ref,photo.id]);
      const source=group.scene ? 'scene' : group.loose ? 'ungrouped' : group.ref;
      const selectPhoto=photo=>reviewedSelection.set(selectionKey(photo),{photo:photo.id,source,groupRef:group.ref});
      const setGroupSelection=checked=>{
        if (checked) photos.forEach(selectPhoto);
        else photos.forEach(photo=>reviewedSelection.delete(selectionKey(photo)));
        for (const check of panel.querySelectorAll('.review-photo-actions input[type=checkbox]')) check.checked=checked;
        updateReviewSelection();
      };
      const toggle=button('选择整组',()=>setGroupSelection(
        photos.some(photo=>!reviewedSelection.has(selectionKey(photo)))),'quiet');
      toggle.disabled=!photos.length;
      toggle.dataset.reviewGroupSize=photos.length;
      const clear=button('取消本组选择',()=>{
        setGroupSelection(false);
        toggle.focus({preventScroll:true});
      },'quiet');
      clear.dataset.clearReviewGroup='';
      clear.hidden=true;
      actions.append(toggle,clear);
      head.append(actions);
      panel.append(head);
      const grid=elem('div','','photo-grid');
      for (const photo of photos) {
        const card=photoCard(photo,current,group.artifact,draft?.name || group.artifact?.name);
        const controls=elem('div','','review-photo-controls');
        controls.append(card.firstElementChild);
        const photoActions=elem('div','','review-photo-actions');
        controls.append(photoActions);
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
        photoActions.append(label);
        if (draft) photoActions.append(button(photo.id===draft.anchor ? '取消展签' : '设为展签',()=>{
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
      else panel.append(elem('p',group.artifact ? '本次参观暂无照片。可将照片移入此组，沿用已归档的文物档案。'
        : '此分组暂无照片。可将照片移入此组。','muted'));
      container.append(panel);
    }
    updateReviewSelection(message);
    if (!reviewSearchResults.hidden) renderReviewSearch();
  }

  function newDraftGroup(name='') {
    return {id:crypto.randomUUID(),name,anchor:'',photos:[],fields:{}};
  }

  function addReviewGroup(name='',message='') {
    const group=newDraftGroup(name);
    const list=$('reviewGroups');
    const scroll=list.scrollTop;
    review.groups.push(group);
    reviewDestination='draft:'+group.id;
    renderReview(message);
    list.scrollTop=scroll;
    return reviewDestination;
  }

  $('newGroup').onclick = () => focusReviewGroup(addReviewGroup());

  $('moveGroupPhotos').onclick = () => runReviewUpdate(async()=>{
    const target=reviewDestination;
    const moves=[...reviewedSelection.values()].map(({photo,source})=>({photo,source}));
    const count=new Set(moves.map(item=>item.photo)).size;
    const data=await api('move-photos',{visit:current.visit.id,...review,target,moves});
    showReviewResult(data,'已调整 '+count+' 张照片的归属并保存。');
  });

  async function splitReviewGroup(source) {
    const moves=[...reviewedSelection.values()].filter(move=>move.source===source).map(({photo,source})=>({photo,source}));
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

  async function unarchiveGroup(artifact) {
    if (!confirm('将「'+artifact.name+'」退回待确认？\n本组照片会一起退回，原文物档案仍可从文物图库查看。')) return;
    const returned=await runReviewUpdate(async()=>{
      const data=await api('unarchive-group',{visit:current.visit.id,...review,artifact:artifact.id});
      showReviewResult(data,'已退回待确认。再次归档时会默认关联原文物档案。');
      return data.returned_group;
    });
    if (returned) focusReviewGroup('draft:'+returned,{edit:false});
  }

  const reviewDeleteDialog=$('reviewDeleteDialog');
  const confirmReviewDelete=$('confirmReviewDelete');
  const cancelReviewDelete=$('cancelReviewDelete');
  let reviewDeletion;

  function openReviewDeletion(group) {
    if (reviewBusy || reviewDeleteDialog.open) return;
    reviewDeletion=group;
    $('reviewDeleteName').textContent='「'+group.title+'」';
    const count=group.photos.length;
    $('reviewDeletePhotos').textContent=count
      ? '本组 '+count+' 张照片将移到本次参观的「未分组照片」，原图会保留。'
      : '这个分组目前没有照片。';
    $('reviewDeleteArchive').textContent=group.artifact
      ? '文物档案会保留。该档案中的本次参观照片会移出，其他参观的照片会保留。'
      : group.draft.original_artifact
        ? '删除这个待确认分组及本组的资料草稿。原文物档案仍可在文物图库查看。'
        : '删除这个待确认分组、组名和本组的资料草稿。';
    $('reviewDeleteError').textContent='';
    const archive=group.artifact || catalogData.items.find(item=>item.id===group.draft?.original_artifact);
    renderDeleteVisitLinks(archive?.linked_visits || []);
    reviewDeleteDialog.showModal();
    if (archive) api('artifact',undefined,{id:archive.id}).then(result=>{
      if (reviewDeleteDialog.open && reviewDeletion===group) renderDeleteVisitLinks(result.artifact.linked_visits || []);
    }).catch(()=>{});
  }

  function renderDeleteVisitLinks(visits) {
    $('reviewDeleteVisitLinks').hidden=!visits.length;
    $('reviewDeleteVisitTitle').textContent='此档案关联的 '+visits.length+' 次参观';
    $('reviewDeleteVisits').replaceChildren(...visits.map(visit=>elem('li',
      visit.date+' · '+visitName(visit)+(visit.id===current?.visit.id ? '（本次参观）' : ''))));
  }
  reviewDeleteDialog.addEventListener('cancel',event=>{
    if (confirmReviewDelete.disabled) event.preventDefault();
  });
  $('reviewDeleteForm').onsubmit=async event=>{
    event.preventDefault();
    const group=reviewDeletion;
    if (!group || reviewBusy || confirmReviewDelete.disabled) return;
    const list=$('reviewGroups');
    const index=[...list.children].findIndex(panel=>panel.dataset.groupId===group.ref);
    confirmReviewDelete.disabled=cancelReviewDelete.disabled=true;
    try {
      const deleted=await runReviewUpdate(async()=>{
        const message='已删除分组，照片仍保留在本次参观。';
        if (group.artifact) {
          const data=await api('remove-archived-group',{visit:current.visit.id,...review,artifact:group.artifact.id});
          showReviewResult(data,message);
        } else {
          setSavedReview(await saveDraft({...review,groups:review.groups.filter(item=>item.id!==group.draft.id)}));
          reviewedSelection.clear();
          renderReview(message);
        }
        return true;
      },$('reviewDeleteError'));
      if (!deleted) return;
      reviewDeleteDialog.close();
      const next=list.children[Math.max(0,Math.min(index,list.children.length-1))];
      if (next) focusReviewGroup(next.dataset.groupId,{edit:false});
      else $('newGroup').focus({preventScroll:true});
    } finally {
      confirmReviewDelete.disabled=cancelReviewDelete.disabled=false;
    }
  };

  function showReviewResult(data,message) {
    showDetail(data);
    setSavedReview();
    reviewedSelection.clear();
    renderReview(message);
  }

  async function runReviewUpdate(action,errorOutput=$('reviewError')) {
    if (reviewBusy) return;
    reviewBusy=true;
    $('closeReview').disabled=true;
    $('reviewControls').inert=true;
    $('reviewGroups').inert=true;
    errorOutput.textContent='';
    try { return await action(); }
    catch (error) { errorOutput.textContent=error.message; }
    finally {
      reviewBusy=false;
      $('closeReview').disabled=false;
      $('reviewControls').inert=false;
      $('reviewGroups').inert=false;
      $('moveGroupPhotos').disabled = !reviewedSelection.size || !reviewDestination;
      $('saveGroups').disabled=!reviewHasChanges();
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
    setSavedReview(await saveDraft());
    renderReview('分组草稿已保存。');
  });
  function confirmGroup(group) {
    return runReviewUpdate(async()=>{
      setSavedReview(await saveDraft());
      renderReview();
      openDraftEditor(review.groups.find(item=>item.id===group.id),'confirm');
    });
  }

  function openDraftEditor(group,mode='draft',fromBatch=false) {
    const draft=$('visitReview').open ? review : current.draft;
    const fields=draftFields(group);
    const anchor=current.photos.find(photo=>photo.id===group.anchor);
    const description=fields.description ?? recognitionText(anchor).split('\n')
      .filter(line=>line.trim() && line.trim()!==group.name.trim()).join('\n');
    openArtifactEditor({...fields,name:group.name,description},
      {mode,id:group.id,draft,visit:current.visit.id,venue:current.visit.venue,
        photos:current.photos.filter(photo=>group.photos.includes(photo.id)),
        originalArtifact:group.original_artifact,fromBatch});
  }

  function archiveNameKey(name) {
    return name.normalize('NFKC').replace(/\s+/g,'').toLowerCase();
  }

  function archiveAtMuseum(artifact,venue) {
    return artifact.linked_visits?.some(visit=>archiveNameKey(visit.venue)===archiveNameKey(venue));
  }

  function fillArchiveDestinations(existing,artifact,group,items,selection) {
    const name=archiveNameKey(artifact.name);
    const matching=[];
    const others=[];
    for (const item of items) {
      (item.id===group.originalArtifact || (archiveNameKey(item.name)===name && archiveAtMuseum(item,group.venue))
        ? matching : others).push(item);
    }
    matching.sort((a,b)=>Number(archiveNameKey(b.name)===name)-Number(archiveNameKey(a.name)===name)
      || Number(Boolean(b.latest_visit_date))-Number(Boolean(a.latest_visit_date))
      || Number(b.id===group.originalArtifact)-Number(a.id===group.originalArtifact)
      || (b.latest_visit_date || '').localeCompare(a.latest_visit_date || ''));
    const option=item=>new Option([
      item.name,item.period,item.collection,item.catalog,item.site,
      item.latest_visit_date ? '最近参观 '+item.latest_visit_date : '暂无关联照片',
      item.id===group.originalArtifact ? '本组原档案' : '',
    ].filter(Boolean).join(' · '),item.id);
    existing.replaceChildren(new Option('单独保存为新档案','new'));
    for (const [label,choices] of [['同馆同名或原档案',matching],['其他已有档案',others]]) {
      if (!choices.length) continue;
      const section=document.createElement('optgroup');
      section.label=label;
      section.append(...choices.map(option));
      existing.append(section);
    }
    existing.value=selection ?? matching[0]?.id ?? 'new';
    if (existing.selectedIndex<0) existing.value='new';
    $('archiveDestinationHint').textContent=group.fromBatch
      ? '其他选中的分组仍待确认。'
      : matching.length
        ? '找到 '+matching.length+' 份同馆同名或此前使用过的档案。'
        : '可单独保存，也可选一份已有档案对照。';
  }

  function readArchiveForm() {
    const form=$('artifactForm');
    const fields=Object.fromEntries(new FormData(form));
    delete fields.existing;
    fields.sources=readArchiveSources(form);
    return fields;
  }

  function readArchiveSources(container) {
    return [...container.querySelectorAll('.archive-source-row')].map(row=>({
      title:row.querySelector('[data-source-value=title]').value.trim(),
      url:row.querySelector('[data-source-value=url]').value.trim(),
      fields:[...row.querySelectorAll('input:checked')].map(input=>input.value),
    })).filter(source=>source.title || source.url);
  }

  function syncMergeApproval(editor) {
    $('saveArtifactEdit').disabled=editor.saving || Boolean(editor.mergeTarget
      && (editor.photoComparison?.loading || !$('confirmSameArtifact').checked));
  }

  function renderArchivePhotos(editor,target) {
    if (!target) {
      editor.photoComparison=null;
      return;
    }
    if (editor.photoComparison?.id===target.id) return;
    const loading=editor.photoComparison={id:target.id,loading:true};
    $('confirmSameArtifact').checked=false;
    const {group}=editor;
    const currentContext={...current,photos:group.photos,draft:group.draft,readOnly:true};
    $('archiveCurrentVisit').textContent=current.visit.date+' · '+visitName(current.visit)+' · '+group.photos.length+' 张';
    $('archiveCurrentPhotos').replaceChildren(photoGrid(group.photos,currentContext,null,editor.artifact.name));
    const previous=$('archivePreviousPhotos');
    const visitSummary=$('archivePreviousVisit');
    const picker=$('archivePhotoVisit');
    visitSummary.hidden=true;
    $('archivePhotoVisitLabel').hidden=true;
    picker.replaceChildren();
    picker.onchange=null;
    previous.replaceChildren(elem('p','正在加载已有档案照片…','muted'));
    api('artifact',undefined,{id:target.id}).then(record=>{
      if (archiveEdit!==editor || editor.photoComparison!==loading) return;
      const records=[...record.records].sort((a,b)=>Number(a.visit.id===group.visit)-Number(b.visit.id===group.visit)
        || b.visit.date.localeCompare(a.visit.date));
      if (!records.length) {
        previous.replaceChildren(elem('p','这份档案暂无关联照片。','muted'));
        return;
      }
      const summary=({visit,photos})=>visit.date+' · '+visitName(visit)+' · '+photos.length+' 张';
      const showPhotos=visitId=>{
        const context={...libraryPhotoContext(record,visitId),readOnly:true};
        previous.replaceChildren(photoGrid(context.photos,context,record.artifact));
      };
      if (records.length===1) {
        visitSummary.textContent=summary(records[0]);
        visitSummary.hidden=false;
        showPhotos(records[0].visit.id);
        return;
      }
      picker.replaceChildren(...records.map(entry=>new Option(summary(entry),entry.visit.id)));
      $('archivePhotoVisitLabel').hidden=false;
      picker.onchange=()=>showPhotos(picker.value);
      picker.onchange();
    }).catch(()=>{
      if (archiveEdit!==editor || editor.photoComparison!==loading) return;
      previous.replaceChildren(elem('p','已有档案照片加载失败。','error'),button('重新加载',()=>{
        editor.photoComparison=null;
        renderArchivePhotos(editor,target);
        syncMergeApproval(editor);
      }));
    }).finally(()=>{
      if (archiveEdit!==editor || editor.photoComparison!==loading) return;
      loading.loading=false;
      syncMergeApproval(editor);
    });
  }

  function renderArchiveComparison(container,draft,existing,selected) {
    const difference=elem('table','','archive-comparison-table');
    const head=difference.createTHead().insertRow();
    for (const label of ['差异字段','已有档案 · '+existing.name,'本次分组 · '+draft.name]) {
      const heading=elem('th',label);
      heading.scope='col';
      head.append(heading);
    }
    const body=difference.createTBody();
    function addRow(key,label,before,after,same) {
      const row=body.insertRow();
      row.hidden=same;
      if (same) row.dataset.sameField='';
      const title=elem('th',label);
      title.scope='row';
      row.append(title);
      row.insertCell().append(before || elem('span','未填写','muted'));
      const incoming=row.insertCell();
      const check=document.createElement('input');
      check.type='checkbox';
      check.checked=selected.has(key);
      check.onchange=()=>{
        if (check.checked) {
          selected.add(key);
          delete row.dataset.sameField;
        } else selected.delete(key);
      };
      if (key==='sources') {
        incoming.append(after || elem('span','未填写','muted'));
        check.disabled=!draft.sources.length;
      } else {
        const field=$('artifactForm').elements.namedItem(key);
        const input=field.cloneNode(true);
        input.removeAttribute('name');
        input.removeAttribute('required');
        input.classList.add('archive-compare-input');
        input.setAttribute('aria-label','编辑本次「'+label+'」');
        input.value=field.value;
        input.oninput=()=>{
          field.value=input.value;
          selected.add(key);
          check.checked=true;
          delete row.dataset.sameField;
        };
        incoming.append(input);
      }
      const choice=elem('label','','checkbox');
      choice.append(check,document.createTextNode(key==='sources' ? '并入本次资料出处' : '采用右侧「'+label+'」'));
      incoming.append(choice);
    }
    for (const [key,label] of catalogData.fields) {
      const same=String(existing[key] || '').trim()===String(draft[key] || '').trim();
      addRow(key,label,archiveValue(existing,key),null,same && !selected.has(key));
    }
    const stored=existing.sources || [];
    if (JSON.stringify(stored)!==JSON.stringify(draft.sources)) {
      addRow('sources','资料出处',stored.length ? sourceList(stored) : '',
        draft.sources.length ? sourceList(draft.sources) : '',false);
    }
    const visible=[...body.rows].some(row=>!row.hidden);
    let showAll=false;
    const toggle=button('显示全部字段',()=>{
      showAll=!showAll;
      toggle.textContent=showAll ? '只看差异' : '显示全部字段';
      for (const row of body.querySelectorAll('[data-same-field]')) row.hidden=!showAll;
      difference.hidden=!body.querySelector('tr:not([hidden])');
    });
    const heading=elem('div','','heading');
    heading.append(elem('h3','档案字段对照'),toggle);
    const guidance=visible
      ? '勾选采用右侧值，未勾选时沿用已有值。编辑右侧值会同时勾选该字段。'
      : '两份档案的字段一致，可展开后编辑。';
    difference.hidden=!visible;
    container.replaceChildren(heading,elem('p',guidance,'muted'),difference);
  }

  function archiveSourceEditor(sources=[],onChange) {
    const section=elem('section','','archive-field-section archive-source-editor');
    if (onChange) section.addEventListener('input',onChange);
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
      row.append(grid,supported,button('移除此出处',()=>{
        row.remove();
        onChange?.();
      },'quiet'));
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
    archiveEdit={artifact,group,inline,items:catalogData.items,selectedFields:new Set()};
    const editor=archiveEdit;
    const confirming=group?.mode==='confirm';
    $('archiveEditTitle').textContent=confirming ? '确认归档' : group ? '编辑文物档案 · 待确认' : '编辑文物档案';
    $('archiveEditError').textContent='';
    const visitCount=artifact.linked_visits?.length || 0;
    $('sharedArchiveNotice').hidden=Boolean(group) || visitCount<2;
    $('sharedArchiveNotice').textContent='此档案由 '+visitCount+' 次参观共用，保存后各次参观都会显示更新。';
    const existing=$('artifactForm').elements.existing;
    if (confirming) fillArchiveDestinations(existing,artifact,group,editor.items);
    else existing.replaceChildren();
    const fields=$('archiveEditFields');
    const periodChoices=document.createElement('select');
    periodChoices.setAttribute('aria-label','选择历史时期');
    const editorFields=new Map(catalogData.fields.map(([key,label])=>{
      const multiline=archiveLongFields.includes(key);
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
    const syncArchiveDestination=()=>{
      const target=confirming ? editor.items.find(item=>item.id===existing.value) : null;
      editor.mergeTarget=target;
      $('archiveDestination').hidden=!confirming;
      $('archiveComparison').hidden=!target;
      fields.hidden=Boolean(target);
      fields.querySelector('[name=name]').required=!fields.hidden;
      $('saveArchiveSeparately').hidden=!target;
      $('confirmSameArtifactLabel').hidden=!target;
      $('saveArtifactEdit').textContent=target ? '合并到已有档案' : confirming ? '确认单独保存' : '确认保存';
      renderArchivePhotos(editor,target);
      if (target) {
        renderArchiveComparison($('archiveFieldComparison'),readArchiveForm(),target,editor.selectedFields);
      }
      syncMergeApproval(editor);
    };
    existing.onchange=()=>{
      editor.destinationChanged=true;
      editor.selectedFields.clear();
      syncArchiveDestination();
      $('archiveComparison').scrollTop=0;
    };
    $('saveArchiveSeparately').onclick=()=>{
      existing.value='new';
      existing.onchange();
      $('saveArtifactEdit').focus();
    };
    $('confirmSameArtifact').onchange=()=>syncMergeApproval(editor);
    syncArchiveDestination();
    if (inline) {
      $('viewerArchiveEditor').append($('artifactForm'));
      setViewerDetails(true);
      $('archiveEditTitle').focus({preventScroll:true});
    } else {
      $('artifactEditor').showModal();
    }
    api('catalog').then(data=>{
      if (archiveEdit!==editor || !(inline ? $('visitViewer').open : $('artifactEditor').open)) return;
      if (confirming && !editor.saving && !editor.destinationChanged && !editor.selectedFields.size) {
        editor.items=data.items;
        fillArchiveDestinations(existing,artifact,group,editor.items);
        syncArchiveDestination();
      }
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
    const fields=readArchiveForm();
    const {artifact,group,mergeTarget}=edit;
    if (mergeTarget && (edit.photoComparison?.loading || !$('confirmSameArtifact').checked)) return;
    edit.saving=true;
    $('saveArtifactEdit').disabled=true;
    $('cancelArtifactEdit').disabled=true;
    $('archiveEditFields').inert=true;
    $('archiveComparison').inert=true;
    $('archiveDestination').inert=true;
    $('saveArchiveSeparately').disabled=true;
    $('confirmSameArtifact').disabled=true;
    $('closeVisitViewer').disabled=edit.inline;
    try {
      if(group?.mode==='draft') {
        const groups=group.draft.groups.map(item=>item.id===group.id ? {...item,name:fields.name,fields} : item);
        const saved=await saveDraft({...group.draft,groups});
        if ($('visitReview').open) {
          setSavedReview(saved);
          renderReview('档案草稿已保存。');
        }
      } else {
        if (group) {
          const confirmation={visit:group.visit,group:group.id,revision:group.draft.revision,
            artifact:mergeTarget?.id || '',fields};
          if (mergeTarget) confirmation.merge={fields:[...edit.selectedFields],updated_at:mergeTarget.updated_at};
          await api('confirm',confirmation);
        } else await api('save-artifact',{id:artifact.id,fields});
        await reloadArchive();
        if ($('visitReview').open) {
          if (group) {
            setSavedReview();
            reviewedSelection.clear();
          }
          const targetName=edit.selectedFields.has('name') ? fields.name : mergeTarget?.name;
          renderReview(mergeTarget ? '本次分组已合并到「'+targetName+'」的已有档案。'
            : group ? '本组已单独归档。' : '文物档案已保存。');
        } else if (group) {
          $('galleryStatus').textContent=mergeTarget ? '已合并到已有档案。' : '本组已单独归档。';
        }
      }
      if (archiveEdit===edit) closeArtifactEditor(true);
    } catch(error){$('archiveEditError').textContent=error.message;}
    finally{
      edit.saving=false;
      syncMergeApproval(edit);
      $('cancelArtifactEdit').disabled=false;
      $('archiveEditFields').inert=false;
      $('archiveComparison').inert=false;
      $('archiveDestination').inert=false;
      $('saveArchiveSeparately').disabled=false;
      $('confirmSameArtifact').disabled=false;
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
    return {filters,query:(params.get('q') || '').slice(0,160),sort:params.get('sort')==='era' ? 'era' : 'recent',
      noPhotos:params.get('no_photos')==='1'};
  }

  function libraryHref(id='') {
    const {query,sort,filters,noPhotos}=librarySearch;
    const params=new URLSearchParams({library:'1'});
    if (id) params.set('artifact',id);
    if (query.trim()) params.set('q',query.trim());
    if (sort==='era') params.set('sort',sort);
    if (noPhotos) params.set('no_photos','1');
    for (const [key,values] of filters) for (const value of values) params.append(key,value);
    return '/visits?'+params;
  }

  function libraryMatches(filters) {
    const terms=librarySearch.query.trim().toLowerCase().split(/\s+/).filter(Boolean);
    const active=[...filters].filter(([,values])=>values.size);
    return catalogData.items.filter(item=>{
      if (librarySearch.noPhotos && item.photo_count) return false;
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
  $('libraryNoPhotos').onclick=()=>{
    librarySearch.noPhotos=!librarySearch.noPhotos;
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
    $('libraryNoPhotos').setAttribute('aria-pressed',String(librarySearch.noPhotos));
    const filtered=chips.length || librarySearch.query.trim() || librarySearch.noPhotos;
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

  const deleteArtifactDialog=$('deleteArtifactDialog');
  const confirmDeleteArtifact=$('confirmDeleteArtifact');
  const cancelDeleteArtifact=$('cancelDeleteArtifact');
  let artifactDeletion;

  function openArtifactDeletion(artifact) {
    artifactDeletion={artifact,saving:false};
    $('deleteArtifactTarget').textContent='「'+artifact.name+'」';
    const visits=artifact.linked_visits;
    const visitList=$('deleteArtifactVisits');
    visitList.replaceChildren(...visits.map(visit=>elem('li',visit.date+' · '+visitName(visit))));
    visitList.hidden=!visits.length;
    $('deleteArtifactEffects').textContent=visits.length
      ? '这份档案将永久删除，并解除它与下列参观的关联。'
      : '这份档案的资料将永久删除。';
    $('deleteArtifactError').textContent=artifact.delete_blocker || '';
    confirmDeleteArtifact.disabled=Boolean(artifact.delete_blocker);
    deleteArtifactDialog.showModal();
  }

  deleteArtifactDialog.addEventListener('cancel',event=>{
    if (artifactDeletion?.saving) event.preventDefault();
  });
  $('deleteArtifactForm').onsubmit=async event=>{
    event.preventDefault();
    const deletion=artifactDeletion;
    if (!deletion || confirmDeleteArtifact.disabled) return;
    const {artifact}=deletion, version=route;
    deletion.saving=true;
    confirmDeleteArtifact.disabled=cancelDeleteArtifact.disabled=true;
    $('deleteArtifactError').textContent='';
    try {
      const visits=artifact.linked_visits.map(visit=>visit.id).sort();
      await api('delete-artifact',{id:artifact.id,updated_at:artifact.updated_at,visits,confirm:true});
      if (route!==version) return;
      deleteArtifactDialog.close();
      history.replaceState(null,'',libraryHref());
      await openRoute();
      if (route===version+1) {
        $('libraryArchiveStatus').textContent='已删除档案「'+artifact.name+'」。';
        $('libraryQuery').focus({preventScroll:true});
      }
    } catch (error) {
      if (route===version) $('deleteArtifactError').textContent=error.message;
    } finally {
      deletion.saving=false;
      if (artifactDeletion===deletion) {
        confirmDeleteArtifact.disabled=Boolean(artifact.delete_blocker);
        cancelDeleteArtifact.disabled=false;
      }
    }
  };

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
    if (!allPhotos.photos.length) {
      const remove=button('删除档案',()=>openArtifactDeletion(artifact),'quiet danger');
      remove.setAttribute('aria-haspopup','dialog');
      actions.push(remove);
    }
    $('libraryArchiveActions').replaceChildren(...actions);
    const content=$('libraryContent');
    const archive=archivePanel(artifact,allPhotos,{compact:true});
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

  function renderLibraryBreadcrumb(id,name='') {
    const back=$('libraryBack'), currentCrumb=$('libraryArchiveCrumb');
    back.hidden=!id;
    back.href=libraryHref();
    $('libraryIndexCrumb').hidden=Boolean(id);
    currentCrumb.hidden=!name;
    currentCrumb.firstElementChild.textContent=name;
  }

  async function showLibrary(params,version,{restore=false,catalog=null,record=null}={}) {
    const id=params.get('artifact');
    if (!restore) {
      librarySearch=readLibrarySearch(params);
      $('libraryToolbar').hidden=true;
      $('libraryArchiveActions').hidden=true;
      renderLibraryBreadcrumb(id);
      $('libraryTitle').textContent='文物档案';
      $('libraryContent').replaceChildren(elem('p','正在加载…','muted'));
    }
    const [data,archive]=await Promise.all([
      catalog || api('catalog'),id && (record || api('artifact',undefined,{id})),
    ]);
    if (version!==route) return;
    catalogData=data;
    librarySearch=readLibrarySearch(params);
    $('libraryToolbar').hidden=Boolean(id);
    renderLibraryBreadcrumb(id,archive?.artifact?.name);
    $('libraryArchiveActions').hidden=!id;
    if (id) renderLibraryArchive(archive,restore);
    else {
      $('libraryTitle').textContent='文物档案';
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
  const albumViewer=window.createAlbumPhotoViewer($('visitViewer'),$('visitPhotoInfoPanel'),$('openVisitPhotoInfo'));
  function viewerScope(photo,context,artifact) {
    if (context.showAllVisitPhotos) return {capture:true};
    if (artifact) return {artifactId:artifact.id};
    const scene=sceneOf(photo,context);
    if (scene) return {scene};
    return null;
  }

  function showViewer(photo,context,preferred=null,trigger=document.activeElement) {
    const [artifactId]=photo.artifacts;
    const artifact=(context.artifacts || catalogData.items).find(item=>item.id===artifactId)
      || (preferred?.id===artifactId ? preferred : null);
    const opening=!$('visitViewer').open;
    const changed=viewer?.photo.id!==photo.id || opening;
    const scope=opening ? viewerScope(photo,context,artifact) : viewer.scope;
    viewer={photo,context,artifact,scope};
    $('reviewPhotoWithDoubao').hidden=context.readOnly || context.library || current?.visit.id!==photo.visit || $('doubaoDialog').open;
    $('togglePhotoDetails').hidden=Boolean(context.readOnly);
    $('removeVisitPreviewPhoto').hidden=Boolean(context.readOnly);
    const title=artifact?.name || photoDisplayName(photo,context);
    $('viewerTitle').textContent=title;
    $('viewerMeta').textContent=[...new Set([photo.name,photo.role,photo.captured?.slice(0,10)]
      .filter(value=>value && value!==title))].join(' · ');
    const name=photoDisplayName(photo,context,artifact?.name);
    albumViewer.info.setSource(url('photo-info',{id:photo.id}));
    if (changed) albumViewer.load(url('photo',{id:photo.id}),name);
    else $('zoomPhoto').alt=name;
    renderViewer();
    if (opening) {
      libraryViewerOrigin=context.library && {trigger,photo:photo.id,route};
      setViewerDetails(false);
      $('visitViewer').showModal();
      albumViewer.revealSelection();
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
    albumViewer.info.close();
    const editing=Boolean(archiveEdit?.inline);
    $('visitViewer').toggleAttribute('data-details-open',open);
    $('photoDetails').hidden=!open || editing;
    $('viewerArchiveEditor').hidden=!open || !editing;
    const toggle=$('togglePhotoDetails');
    toggle.textContent=open ? '收起档案' : editing ? '继续编辑' : '照片与档案';
    toggle.setAttribute('aria-expanded',String(open));
    $('editViewerArchive').hidden=open || editing || !viewer?.artifact || viewer.context.readOnly;
    if ($('visitViewer').open) albumViewer.applyZoom();
  }
  $('editViewerArchive').onclick=()=>openArtifactEditor(viewer.artifact);
  $('reviewPhotoWithDoubao').onclick=()=>openSingleAiPhoto(viewer.photo,viewer.context);
  $('togglePhotoDetails').onclick=()=>setViewerDetails(
    $('visitViewer').hasAttribute('data-photo-info-open') || !$('visitViewer').hasAttribute('data-details-open'));
  $('removeVisitPreviewPhoto').onclick=()=>{
    const {photo}=viewer;
    const version=route;
    window.confirmPreviewPhotoRemoval({
      message:'可以在该参观的「任务记录 → 已删除照片」中恢复。',
      remove:()=>api('delete-photo',{id:photo.id,visit:photo.visit}),
      onRemoved:async()=>{
        if (version!==route) return;
        const previousReview=$('visitReview').open ? review : null;
        $('visitViewer').close();
        try {
          await reloadArchive();
          if (version!==route) return;
          if (previousReview && $('visitReview').open) {
            setSavedReview();
            if (review.revision===previousReview.revision+1) {
              review.groups=previousReview.groups.map(group=>({...group,
                photos:group.photos.filter(id=>id!==photo.id),anchor:group.anchor===photo.id ? '' : group.anchor,
              }));
            }
            reviewedSelection.clear();
            renderReview('已删除照片。');
          } else if (current) $('galleryStatus').textContent='已删除照片，可在任务记录中恢复。';
        } catch (error) {
          pageError(error);
        }
      },
    });
  };

  function renderViewer() {
    const {photo,context,artifact,scope}=viewer;
    const draft=context.draft?.groups.find(group=>group.photos.includes(photo.id));
    const visit=libraryVisitOf(photo,context);
    const scene=sceneOf(photo,context);
    const info=$('photoDetails');
    const photoRecord=elem('section','','photo-record');
    const heading=elem('div','','heading');
    const actions=elem('div','','actions');
    actions.append(button('编辑照片',openPhotoEditor),button('更改分组',openRelations));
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
    const archiveRecord=elem('section','','photo-record');
    if(artifact) archiveRecord.append(elem('h3','所属文物 · '+artifact.name),archivePanel(artifact,context));
    else if(draft) archiveRecord.append(elem('h3','所属分组 · '+(draft.name || '未命名分组')),
      archivePanel({...context.suggested_eras?.[draft.id],...draft.fields},context,{draft}));
    else if(!scene) archiveRecord.append(elem('p','本张照片尚未分组。','muted'));
    if(archiveRecord.children.length) info.append(archiveRecord);
    if(hasRecognition(photo) || context.draft?.groups.some(group=>group.anchor===photo.id)){
      const raw=elem('details');
      raw.append(elem('summary',scene?.category==='展览展牌'?'此图展牌文字':'此图展签文字'),recognitionPanel(photo));
      info.append(raw);
    }
    let related=scope?.capture ? orderedPhotos(context.photos) : context.photos;
    if (scope?.artifactId) related=related.filter(item=>item.artifacts.includes(scope.artifactId));
    if (scope?.scene) related=related.filter(item=>{
      const candidate=sceneOf(item,context);
      return candidate?.name===scope.scene.name && candidate.category===scope.scene.category;
    });
    let position=related.findIndex(item=>item.id===photo.id);
    if (position<0 && scope) {
      viewer.scope=null;
      related=context.photos;
      position=related.findIndex(item=>item.id===photo.id);
    }
    albumViewer.setNavigation(related,position,{
      label:viewer.scope && !viewer.scope.capture ? '同组照片' : '本次参观照片',
      thumbnail:item=>url('photo',{id:item.id,thumb:1}),
      name:item=>photoDisplayName(item,context,artifact?.name),
      onSelect:index=>showViewer(related[index],context,artifact),
    });
  }

  function openPhotoEditor() {
    const {photo,context,artifact}=viewer, fields=$('photoForm').elements;
    for(const key of ['name','role','description']) fields[key].value=photo[key] || '';
    fields.name.placeholder=artifact?.name || inheritedPhotoName(photo,context) || photo.original;
    fields.notes.value=photo.meta.notes || '';
    const scene=sceneOf(photo,context);
    const editingScene=!photo.artifacts.length && !context.draft?.groups.some(group=>group.photos.includes(photo.id));
    $('photoRoles').replaceChildren(...catalogData.photo_roles
      .filter(role=>editingScene || role!=='环境照').map(role=>new Option(role)));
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
    const picker=$('relationOptions');
    const placeholder=new Option('选择目标分组','');
    placeholder.disabled=true;
    picker.replaceChildren(placeholder,new Option('未分组照片','ungrouped'),...catalogData.items.map(item=>
      new Option([item.name,item.period,item.collection].filter(Boolean).join(' · '),item.id)));
    picker.value=viewer.photo.artifacts[0] || '';
    $('relationError').textContent='';
    $('relationEditor').showModal();
  }
  $('relationForm').onsubmit=async event=>{
    event.preventDefault();
    try {
      const target=$('relationOptions').value;
      await api('set-links',{photo:viewer.photo.id,artifacts:target==='ungrouped' ? [] : [target]});
      $('relationEditor').close();
      viewer.artifact=null;
      await reloadArchive();
      if($('visitReview').open) {
        setSavedReview();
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
  const pinnedEditor=$('pinnedEditor');
  const pinnedForm=$('pinnedForm');
  const thumbnailPreview=$('visitThumbnailPreview');
  let thumbnailAnchor;

  function visibleVisitPhoto(gallery) {
    const top=parseFloat(getComputedStyle(document.documentElement).scrollPaddingTop) || 0;
    return [...gallery.querySelectorAll('.photo-card')].find(card=>{
      const bounds=card.getBoundingClientRect();
      return bounds.bottom>top && bounds.top<innerHeight;
    }) || gallery.querySelector('.photo-card');
  }

  function updateThumbnailPreview() {
    const width=thumbnailRange.valueAsNumber;
    $('visitThumbnailValue').textContent=width+' px';
    thumbnailRange.setAttribute('aria-valuetext',width+' 像素');
    thumbnailPreview.style.setProperty('--visit-thumbnail-width',width+'px');
    applyVisitThumbnailSize(width);
  }

  function openPinned() {
    if (!catalogData) return;
    $('visitArchiveDisplay').value=archiveDisplay;
    thumbnailRange.value=String(thumbnailSize);
    const gallery=$('visitContent').querySelector('.visit-gallery');
    thumbnailAnchor=current && gallery ? visibleVisitPhoto(gallery) : null;
    const sample=thumbnailAnchor?.querySelector('img');
    thumbnailPreview.hidden=!sample;
    $('visitThumbnailHint').hidden=!sample;
    pinnedEditor.toggleAttribute('data-gallery-preview',Boolean(sample));
    const previewImage=thumbnailPreview.querySelector('img');
    if (sample) previewImage.src=sample.src;
    else previewImage.removeAttribute('src');
    updateThumbnailPreview();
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
    pinnedEditor.showModal();
  }
  thumbnailRange.oninput=updateThumbnailPreview;
  pinnedEditor.addEventListener('cancel',event=>{
    if (pinnedForm.inert) event.preventDefault();
  });
  pinnedEditor.addEventListener('close',()=>{
    if (pinnedEditor.open) return;
    applyVisitThumbnailSize(thumbnailSize);
    thumbnailAnchor=null;
  });
  $('visitDisplaySettings').onclick=openPinned;
  $('libraryDisplaySettings').onclick=openPinned;
  pinnedForm.onsubmit=async event=>{
    event.preventDefault();
    if (pinnedForm.inert) return;
    const display=$('visitArchiveDisplay').value, size=thumbnailRange.valueAsNumber;
    const fields=new FormData(pinnedForm).getAll('fields');
    pinnedForm.inert=true;
    const submit=event.submitter;
    if (submit) submit.disabled=true;
    $('pinnedError').textContent='';
    try {
      const fieldsChanged=fields.length!==catalogData.pinned.length || fields.some(field=>!catalogData.pinned.includes(field));
      if (fieldsChanged) await api('set-pinned',{fields});
      const displayChanged=archiveDisplay!==display;
      archiveDisplay=display;
      thumbnailSize=size;
      try {
        localStorage.setItem(archiveDisplayPreference,archiveDisplay);
        localStorage.setItem(thumbnailPreference,thumbnailSize);
      } catch {}
      pinnedEditor.close();
      if (fieldsChanged) await reloadArchive();
      else if (current && displayChanged) renderDetail();
    }catch(error){
      if (pinnedEditor.open) $('pinnedError').textContent=error.message;
      else pageError(error);
    }finally{
      pinnedForm.inert=false;
      if (submit) submit.disabled=false;
    }
  };

  function applyVisitThumbnailSize(size) {
    const gallery=$('visitContent').querySelector('.visit-gallery');
    const width=size+'px';
    if (!current || !gallery || gallery.style.getPropertyValue('--visit-thumbnail-width')===width) return;
    const visible=window.scrollY>0 && (thumbnailAnchor?.isConnected ? thumbnailAnchor : visibleVisitPhoto(gallery));
    const before=visible ? visible.getBoundingClientRect().top : 0;
    gallery.style.setProperty('--visit-thumbnail-width',width);
    if (visible) window.scrollBy(0,visible.getBoundingClientRect().top-before);
  }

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

  function syncImportTab() {
    $('showImportRecords').textContent='导入记录'+(visitImportJobs.length ? '（'+visitImportJobs.length+'）' : '');
    if ($('visitTasks').open && !$('importJobs').hidden) renderImportJobs();
    updateVisitTaskNotice();
  }

  function renderImportJobs() {
    const section = $('importJobs');
    const panel=$('visitTasks').querySelector('.visit-task-panels');
    const scroll=panel.scrollTop;
    const opened = new Map([...section.querySelectorAll('details')].map(node => [node.dataset.job,node.open]));
    const rows=visitImportJobs.map(job => {
      const done = job.files.filter(file => file.state !== 'pending').length;
      const failed = job.files.filter(file => file.state === 'failed').length;
      const jpegWarnings = job.files.filter(file => ['imported','reused'].includes(file.state) && file.error).length;
      const reused = job.files.filter(file => file.state === 'reused').length;
      const trashFailed = job.files.filter(file => file.trash.startsWith('回收失败')).length;
      const box = elem('details','','box import-job');
      box.dataset.job = job.id;
      box.open = opened.get(job.id) ?? importInProgress(job);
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
          const version=route;
          if (job.trash && !confirm('继续入库后，将按本批设置把成功校验的源文件移入废纸篓。')) return;
          try {
            await api('resume',{job:job.id,auto_analysis:visitFeatures.localAnalysis ? undefined : false});
            if (version!==route) return;
            trackedImports.add(job.id);
            refreshJobs();
          } catch (error) { if (version===route) $('visitTasksError').textContent=error.message; }
        }));
      }
      const detail = elem('ul');
      for (const row of job.files) {
        if (row.error || row.trash) detail.append(elem('li',[row.name,row.error,row.trash==='pending'?'回收状态待核对':row.trash].filter(Boolean).join(' · ')));
      }
      if (detail.children.length) box.append(detail);
      return box;
    });
    section.replaceChildren(...(rows.length ? rows : [elem('p','暂无导入记录。','empty')]));
    panel.scrollTop=scroll;
  }

  function showImportProgress(jobs,active) {
    const batch=jobs.filter(job=>trackedImports.has(job.id));
    if (!batch.length) return;
    const files=batch.flatMap(job=>job.files);
    const done=files.filter(file=>file.state!=='pending').length;
    const saved=files.filter(file=>['imported','reused'].includes(file.state)).length;
    const issues=batch.some(job=>job.state==='interrupted' || job.error) || files.some(file=>
      file.state==='failed' || file.error || file.trash?.startsWith('回收失败'));
    const text=active ? '正在导入 '+done+' / '+files.length+' 张'
      : (issues ? '导入结束，有待处理项' : '导入完成')+' · 入库 '+saved+' / '+files.length+' 张';
    if ($('visitImportProgressText').textContent!==text) $('visitImportProgressText').textContent=text;
    const bar=$('visitImportProgressBar');
    bar.max=Math.max(files.length,1);
    bar.value=done;
    bar.hidden=!active;
    $('dismissImportProgress').hidden=active;
    $('visitImportProgress').hidden=false;
  }

  async function refreshJobs() {
    clearTimeout(importTimer);
    if (!current) return;
    const id = current.visit.id;
    const version=route;
    const request = ++taskRefresh;
    const activeRequest=()=>version===route && request===taskRefresh && id===current?.visit.id;
    try {
      const jobs = await api('imports',undefined,{id});
      if (!activeRequest()) return;
      const active = jobs.filter(importInProgress);
      for (const job of active) trackedImports.add(job.id);
      if (JSON.stringify(jobs)!==JSON.stringify(visitImportJobs)) {
        visitImportJobs=jobs;
        syncImportTab();
      }
      showImportProgress(jobs,active.length>0);
      if (active.length) {
        importTimer=setTimeout(refreshJobs,1000);
        return;
      }
      const importFinished=trackedImports.size>0;
      const data = await api('detail',undefined,{id});
      if (!activeRequest()) return;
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
          || doubaoScenesLoaded || doubaoReloaded || data.draft.revision>current.draft.revision) {
          showDetail(data,{preservePosition:importFinished});
        }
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
      if (importFinished) trackedImports.clear();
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
      if (!activeRequest()) return;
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
      if (current.analysis?.state==='running' || researching) importTimer=setTimeout(refreshJobs,researching ? 1600 : 1000);
      else if(waitingDoubao)importTimer=setTimeout(refreshJobs,2500);
      else if(current.doubao_jobs?.length)importTimer=setTimeout(refreshJobs,5000);
    } catch (error) {
      if (!activeRequest()) return;
      if (trackedImports.size) {
        const status=$('visitImportProgressText');
        const text='暂时无法同步导入状态，正在重试';
        if (status.textContent!==text) status.textContent=text;
        $('visitImportProgress').hidden=false;
        $('dismissImportProgress').hidden=true;
        $('visitImportProgressBar').hidden=true;
        importTimer=setTimeout(refreshJobs,2000);
        return;
      }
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
