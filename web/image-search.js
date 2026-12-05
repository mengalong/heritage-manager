const searchLabels = {
  queued:'等待搜索', searching:'正在搜索', review:'待审核',
  missing:'未找到匹配图片', failed:'搜索或下载遇到问题',
  skipped:'已跳过', imported:'已入库',
};
let searchQueue = null, searchTimer, searchRequest = 0, searchStarting = false;
let searchReview = null, searchReviewBusy = false;
let searchReviewRequest = 0;
let searchQueueProject = null, searchSelectionScope = '';
const searchSelection = new Set();

function defaultSearchTargets() {
  return visibleItems().filter(item => item.status === '正常' && !item.photos.length);
}

function selectableArtworks() {
  return records.filter(item => !item.status.startsWith('目录冲突'));
}

function artworkSummary(item) {
  const line = txt('span',item.name);
  const images = item.photos.length ? '已有 ' + item.photos.length + ' 张图' : '无图';
  line.append(txt('small',[item.id,item.chapter,images].filter(Boolean).join(' · ')));
  return line;
}

function updateSearchStart() {
  const count = searchSelection.size;
  const suffix = count > 100 ? '。单次最多 100 件，请减少选择。' : '';
  $('imageSearchScope').textContent = '已选择 ' + count + ' 件' + suffix;
  $('imageSearchClearSelection').disabled = !count;
  $('imageSearchStart').disabled = searchStarting || !searchQueue || searchQueue.running || !count || count > 100;
  $('imageSearchEnrich').disabled = searchStarting || !searchQueue || searchQueue.running
    || !searchQueue.rows.some(row => row.state === 'review');
}

function renderSearchTargets() {
  const list = $('imageSearchTargets');
  const scrollTop = list.scrollTop;
  const byId = new Map(selectableArtworks().map(item => [item.id,item]));
  list.replaceChildren();
  for (const id of searchSelection) {
    const item = byId.get(id);
    if (!item) {
      searchSelection.delete(id);
      continue;
    }
    const row = txt('li','','search-target');
    const remove = btn('移除',() => {
      searchSelection.delete(id);
      renderSearchTargets();
      const checkbox = [...$('imageSearchChoices').querySelectorAll('input')].find(control => control.value === id);
      if (checkbox) checkbox.checked = false;
    });
    remove.setAttribute('aria-label','从待搜索名单移除「' + item.name + '」');
    row.append(artworkSummary(item),remove);
    list.append(row);
  }
  if (!list.children.length) list.append(txt('li','请在旁边勾选要搜图的文物。','foot'));
  list.scrollTop = scrollTop;
  updateSearchStart();
}

function renderSearchChoices() {
  const list = $('imageSearchChoices');
  const query = $('imageSearchPickerQuery').value.trim().toLowerCase();
  const matches = selectableArtworks().filter(item =>
    [item.name,item.id,item.chapter,item.group].join(' ').toLowerCase().includes(query));
  const withoutPhotos = matches.filter(item => !item.photos.length);
  const withPhotos = matches.filter(item => item.photos.length);
  const filters = $('imageSearchPickerFilters');
  const filter = filters.querySelector('[aria-pressed="true"]').dataset.photoFilter;
  const counts = {all:matches.length,no:withoutPhotos.length,yes:withPhotos.length};
  for (const button of filters.querySelectorAll('button')) {
    button.querySelector('span').textContent = counts[button.dataset.photoFilter];
  }
  const order = $('imageSearchPickerOrder');
  order.disabled = filter === 'no';
  const direction = order.value === 'desc' ? -1 : 1;
  withPhotos.sort((a,b) => direction * (a.photos.length - b.photos.length));

  list.replaceChildren();
  for (const [status,title,items] of [['no','无图',withoutPhotos],['yes','有图',withPhotos]]) {
    if (!items.length || (filter !== 'all' && filter !== status)) continue;
    if (filter === 'all') {
      const heading = txt('li','','search-picker-heading');
      heading.append(txt('h4',title + '（' + items.length + '）'));
      list.append(heading);
    }
    for (const item of items) {
      const row = txt('li','');
      const label = document.createElement('label');
      const checkbox = document.createElement('input');
      checkbox.type = 'checkbox';
      checkbox.value = item.id;
      checkbox.checked = searchSelection.has(item.id);
      checkbox.onchange = () => {
        if (checkbox.checked) searchSelection.add(item.id);
        else searchSelection.delete(item.id);
        renderSearchTargets();
      };
      label.append(checkbox,artworkSummary(item));
      row.append(label);
      list.append(row);
    }
  }
  if (!list.children.length) list.append(txt('li','未找到符合条件的文物。','foot'));
  list.scrollTop = 0;
}

function resetSearchSelection(useDefaults) {
  searchSelection.clear();
  if (useDefaults) for (const item of defaultSearchTargets()) searchSelection.add(item.id);
  renderSearchTargets();
  renderSearchChoices();
}

function showSearchProgress() {
  const summary = $('batchSearchStatus');
  const bar = $('imageSearchProgressBar');
  const progress = $('imageSearchProgress');
  summary.hidden = bar.hidden = !searchQueue?.total;
  if (bar.hidden) {
    summary.textContent = progress.textContent = '';
    return;
  }
  const {running,done,total,rows} = searchQueue;
  const active = rows.find(row => row.state === 'searching');
  const enrich = searchQueue.kind === 'enrich';
  const task = enrich ? '补齐候选详情' : '批量搜图';
  const message = running ? task + '进度 ' + done + ' / ' + total + ' 件'
    : enrich ? '本批详情已处理 ' + done + ' / ' + total + ' 件'
    : '本批搜图已处理 ' + done + ' / ' + total + ' 件';
  const detail = active ? ' · 正在' + (enrich ? '补齐' : '搜索') + '「' + active.name + '」'
    : enrich && !running ? ' · 补填 ' + searchQueue.fields_added + ' 个字段，调整 ' + searchQueue.titles_changed + ' 个图名' : '';
  const status = message + detail;
  bar.max = total;
  bar.value = done;
  if (progress.textContent !== status) progress.textContent = status;
  if (summary.textContent !== status) summary.textContent = status;
}

function drawSearchQueue() {
  showSearchProgress();
  const pending = searchQueue?.rows.filter(row => row.pending ?? (row.state === 'review')).length || 0;
  $('projectSearchCount').textContent = pending ? ' · ' + pending + ' 件待审核' : '';
  if ($('imageSearchPage').hidden) return;
  updateSearchStart();
  const list = $('imageSearchQueue');
  list.replaceChildren();
  if (!searchQueue) return;
  const {running,rows,error} = searchQueue;
  if (error) $('imageSearchError').textContent = error;
  if (!rows.length) {
    list.append(txt('p','当前项目还没有搜图任务。','empty'));
    return;
  }
  const groups = {'待审核':[], '进行中':[], '已结束':[]};
  const selectableIds = new Set(selectableArtworks().map(item => item.id));
  for (const row of rows) {
    const card = txt('div','','search-row');
    card.dataset.artifactId = row.id;
    card.append(txt('strong',row.id + ' · ' + row.name));
    const label = searchQueue.kind==='enrich' && row.state==='searching' ? '正在补齐资料' : searchLabels[row.state] || row.state;
    card.append(txt('p',row.count ? label + ' · ' + row.count + ' 张' : label,'tag'));
    if (row.warnings.length) {
      const details = document.createElement('details');
      details.append(txt('summary','查看来源或下载提示'));
      for (const warning of row.warnings) details.append(txt('p',warning));
      card.append(details);
    }
    if (row.state === 'review') card.append(btn('审核图片',() => openSearchReview(row),'primary'));
    if (['review','missing','failed','skipped','imported'].includes(row.state) && selectableIds.has(row.id)) {
      const retry = document.createElement('form');
      retry.className = 'control-row';
      const keyword = document.createElement('input');
      keyword.placeholder = '重搜可填写外文名或别名';
      keyword.maxLength = 160;
      keyword.setAttribute('aria-label',row.name + '的重搜关键词');
      const submit = txt('button','重新搜索');
      submit.disabled = keyword.disabled = running || searchStarting;
      retry.append(keyword,submit);
      retry.onsubmit = event => {
        event.preventDefault();
        startSearch([row.id],keyword.value);
      };
      card.append(retry);
    }
    const group = row.state === 'review' ? '待审核'
      : ['queued','searching'].includes(row.state) ? '进行中' : '已结束';
    groups[group].push(card);
  }
  for (const [name,cards] of Object.entries(groups)) {
    if (!cards.length) continue;
    const section = txt('section','','search-task-group');
    section.append(txt('h3',name + '（' + cards.length + '）'),...cards);
    list.append(section);
  }
}

async function refreshSearchQueue() {
  clearTimeout(searchTimer);
  const version = ++searchRequest;
  const project = pid();
  if (searchQueueProject !== project) {
    if (!$('imageSearchReviewPage').hidden) setSearchView('tasks');
    setSearchSettings(false);
    searchQueueProject = project;
    searchQueue = null;
    drawSearchQueue();
  }
  if (!project) return;
  try {
    const queue = await api(query('search-queue'));
    if (version !== searchRequest || project !== pid()) return;
    searchQueue = queue;
    drawSearchQueue();
  } catch (error) {
    if (version === searchRequest) $('imageSearchError').textContent = error.message;
  } finally {
    if (version === searchRequest && project === pid() && searchQueue?.running) {
      searchTimer = setTimeout(refreshSearchQueue,1500);
    }
  }
}

async function startSearch(ids,keyword='') {
  const limit = $('imageSearchLimit');
  if (!ids.length || ids.length > 100 || searchStarting || searchQueue?.running || !limit.reportValidity()) return;
  searchStarting = true;
  drawSearchQueue();
  $('imageSearchError').textContent = '';
  try {
    await post('search-start',{ids,limit:limit.valueAsNumber,keyword});
    await refreshSearchQueue();
  } catch (error) {
    $('imageSearchError').textContent = error.message;
  } finally {
    searchStarting = false;
    drawSearchQueue();
  }
}

async function enrichCandidates() {
  if (searchStarting || searchQueue?.running) return;
  searchStarting = true;
  drawSearchQueue();
  $('imageSearchError').textContent = '';
  try {
    await post('search-enrich',{});
    await refreshSearchQueue();
  } catch (error) {
    $('imageSearchError').textContent = error.message;
  } finally {
    searchStarting = false;
    drawSearchQueue();
  }
}

async function openSearchReview(row) {
  const request = ++searchReviewRequest;
  const project = pid();
  try {
    const draft = await api(query('search-draft',{id:row.id}));
    if (request !== searchReviewRequest || project !== pid() || $('imageSearchPage').hidden) return;
    const original = draft.candidates.map(candidate => ({...candidate,changes:{}}));
    searchReview = {row,revision:draft.revision,original,selected:[...original]};
    $('imageSearchReviewTitle').textContent = '审核 · ' + row.name;
    $('imageSearchReviewError').textContent = '';
    renderSearchReview();
    setSearchView('review');
  } catch (error) {
    if (request === searchReviewRequest) $('imageSearchError').textContent = error.message;
  }
}

async function candidateAction(fn) {
  if (searchReviewBusy) return;
  searchReviewBusy = true;
  updateSearchReviewControls();
  $('imageSearchReviewError').textContent = '';
  try {
    await fn();
    renderSearchReview();
  } catch (error) {
    $('imageSearchReviewError').textContent = error.message;
  } finally {
    searchReviewBusy = false;
    updateSearchReviewControls();
  }
}

function candidateSourcePanel(candidate,picture,container) {
  const details = document.createElement('details');
  details.open = !!candidate.sourcesOpen;
  details.ontoggle = () => {candidate.sourcesOpen = details.open};
  details.append(txt('summary','出处与资料补填'));
  const links = txt('div','','candidate-source-list');
  const artwork = records.find(item=>item.id===searchReview.row.id);
  const archive = {'所属文明':artwork?.group,'年代 / 制作时间':artwork?.info?.period,'馆藏机构':artwork?.info?.collection};
  if (Object.values(archive).some(Boolean)) {
    const adopt = () => {
      if (!confirm('确认本图对应当前文物后，将条目中的文明、年代和馆藏信息补入空字段？')) return;
      const additions=mergeDetailFields(picture,archive);
      picture.sourceMessage=additions ? '从当前条目补填了 ' + additions + ' 个字段。' : '已有值和手动修改均已保留。';
      candidate.detailsOpen=true;
      renderSearchReview();
    };
    links.append(txt('p','当前文物档案 · '+Object.values(archive).filter(Boolean).join(' · '),'tag'),btn('采用本条目的资料',adopt));
  }
  for (const [index,url] of candidate.detail_links.entries()) {
    let host;
    try { host = new URL(url).hostname; } catch { continue; }
    const row = txt('div','');
    const link = txt('a',(index===0?'原候选出处 · ':'文物参考页 · ')+host,'link');
    link.href = url;
    link.target = '_blank';
    link.rel = 'noopener noreferrer';
    row.append(link);
    if (host!=='www.wikidata.org') row.append(btn('读取资料并补填',() => fillCandidateFromPage(candidate,picture,url)));
    links.append(row);
  }
  details.append(links, candidateReferenceSearch(candidate,picture));
  if (picture.sourceMessage) details.append(txt('p',picture.sourceMessage,'tag'));
  container.append(details);
}

function fillCandidateFromPage(candidate,picture,url) {
  return candidateAction(async () => {
    const {row,revision} = searchReview;
    const {fields} = await post('search-source-details',{id:row.id,revision,candidate:candidate.id,url});
    const additions = mergeDetailFields(picture,fields);
    if (additions) {
      picture.detailUrl = url;
      candidate.detailsOpen = true;
    }
    picture.sourceMessage = additions ? '从详情页补填了 ' + additions + ' 个字段，请核对。'
      : Object.keys(fields).length ? '该来源的字段已有内容，保留了原值。' : '该页面暂无可提取的档案字段，可打开原页核对。';
  });
}

function candidateReferenceSearch(candidate,picture) {
  const form = document.createElement('form');
  form.className = 'actions candidate-reference-search control-row';
  const keyword = document.createElement('input');
  keyword.type = 'search';
  keyword.value = picture.referenceKeyword ?? searchReview.row.name;
  keyword.maxLength = 160;
  keyword.required = true;
  keyword.setAttribute('aria-label','维基百科检索关键词');
  const language = document.createElement('select');
  language.append(new Option('中文','zh'),new Option('英文','en'),new Option('西班牙文','es'));
  language.value = picture.referenceLanguage ?? 'zh';
  language.setAttribute('aria-label','维基百科检索语言');
  form.append(keyword,language,txt('button','搜索维基百科'));
  form.onsubmit = event => {
    event.preventDefault();
    picture.referenceKeyword = keyword.value;
    picture.referenceLanguage = language.value;
    candidateAction(async () => {
      const {row,revision} = searchReview;
      const {results} = await post('search-find-details',{
        id:row.id,revision,candidate:candidate.id,keyword:keyword.value,language:language.value,
      });
      picture.referenceResults = results;
      picture.sourceMessage = '';
    });
  };
  const section = txt('div','');
  section.append(form);
  if (!picture.referenceResults) return section;
  const list = document.createElement('ul');
  for (const result of picture.referenceResults) {
    const entry = document.createElement('li');
    const link = txt('a',result.title,'link');
    link.href = result.url;
    link.target = '_blank';
    link.rel = 'noopener noreferrer';
    entry.append(link,txt('p',result.summary),btn('确认同一文物并补填',() => {
      if (confirm('请确认这篇条目讲的是照片中的这件文物或遗址。确认后仅补填空字段。')) {
        fillCandidateFromPage(candidate,picture,result.url);
      }
    }));
    list.append(entry);
  }
  section.append(list.children.length ? list : txt('p','没有找到相关条目，可换用别名或外文名。','foot'));
  return section;
}

function mergeDetailFields(picture,fields){
  const additions=Object.entries(fields).filter(([key,value]) => value && !Object.hasOwn(picture.changes,key) && !picture.meta[key]);
  for (const [key,value] of additions) picture.changes[key]=value;
  return additions.length;
}

function openCandidatePreview(index) {
  const {row,revision,selected}=searchReview;
  const photos=selected.map(candidate=>{
    const picture=candidate.replacement || candidate;
    const meta={...picture.meta,...picture.changes};
    const detailUrl=picture.detailUrl || picture.detail_url;
    if (detailUrl) meta['文物详情页']=detailUrl;
    if (!candidate.replacement && candidate.original_title!==meta['图片名称']) meta['原始图片标题']=candidate.original_title;
    return {
      meta,
      name:meta['图片名称'] || row.name,
      subtitle:row.id+' · '+row.name,
      image:candidate.replacement ? picture.thumbnail : query('search-photo',{id:row.id,revision,file:candidate.id}),
      thumbnail:picture.thumbnail,
    };
  });
  showWorkshopPreview(photos,index,'该文物的候选图片');
}

function candidateVisual(candidate,picture,index,row) {
  const visual = txt('div','','candidate-visual');
  const photo = document.createElement('img');
  photo.src = picture.thumbnail;
  photo.alt = (picture.changes['图片名称'] ?? picture.meta['图片名称']) || row.name;
  photo.loading = 'lazy';
  const preview = document.createElement('button');
  preview.type = 'button';
  preview.setAttribute('aria-label','放大第 ' + (index+1) + ' 张候选图片');
  preview.append(photo);
  preview.onclick = () => openCandidatePreview(index);
  const actions = txt('div','','actions candidate-replacement');
  const file = document.createElement('input');
  file.type = 'file';
  file.accept = 'image/*,.tif,.tiff,.heic,.heif,.mpo';
  file.hidden = true;
  file.onchange = () => {
    const image = file.files[0];
    if (!image) return;
    candidateAction(async () => {
      if (image.size > 20*1024*1024) throw Error('替换图片最大 20 MB');
      const data = await b64(image);
      const {preview:thumbnail} = await post('search-replacement-preview',{data});
      candidate.replacement = {
        data,thumbnail,name:image.name,meta:{'图片名称':inferredName(image.name,row.name)},changes:{},
      };
    });
  };
  actions.append(btn('替换图片',() => file.click()),file);
  if (candidate.replacement) {
    actions.append(btn('恢复搜到的图',() => {
      candidate.replacement = null;
      renderSearchReview();
    }));
  }
  visual.append(preview,actions);
  if (candidate.replacement) visual.append(txt('p',picture.name,'tag'));
  return visual;
}

function renderCandidateFields(candidate,picture,container) {
  const details = document.createElement('details');
  const extra = txt('div','','meta-fields');
  const summary = txt('summary','');
  details.append(summary,extra);
  details.open = candidate.detailsOpen !== false;
  details.ontoggle = () => {candidate.detailsOpen = details.open};

  for (const field of state.image_fields || []) {
    const {label,input} = createImageMetaField(field,picture.changes[field.key] ?? picture.meta[field.key]);
    input.oninput = () => {
      picture.changes[field.key] = input.value;
      updateSummary();
    };
    const primary = field.key === '图片名称' || field.key === '说明';
    (primary ? container : extra).append(label);
  }
  function updateSummary() {
    const inputs = [...extra.querySelectorAll('input,textarea')];
    const count = inputs.filter(input => input.value.trim()).length;
    summary.textContent = '文物属性与备注 · 已填写 ' + count + ' / ' + inputs.length + ' 项';
  }
  updateSummary();
  if (extra.children.length) container.append(details);
}

function renderSearchReview() {
  const list = $('imageSearchCandidates');
  const scrollTop = list.scrollTop;
  list.replaceChildren();
  const {row,selected,original} = searchReview;
  $('imageSearchReviewCount').textContent = '保留 ' + selected.length + ' / ' + original.length + ' 张';
  selected.forEach((candidate,index) => {
    const card = txt('li','','package-image');
    const picture = candidate.replacement || candidate;
    const visual = candidateVisual(candidate,picture,index,row);
    const body = txt('div','');
    body.append(txt('p',(index+1) + '. ' + (candidate.replacement?'本地替换图片':candidate.provider),'tag'));
    if (!candidate.replacement) {
      if (candidate.dimensions) body.append(txt('p','原图尺寸 ' + candidate.dimensions.join(' × ') + ' 像素','tag'));
      body.append(txt('p',candidate.evidence));
      if (candidate.original_title && candidate.original_title!==candidate.meta['图片名称'])
        body.append(txt('p','来源原题 · ' + candidate.original_title,'tag'));
      if (candidate.meta['许可']) body.append(txt('p',candidate.meta['许可'],'foot'));
    }
    renderCandidateFields(candidate,picture,body);
    candidateSourcePanel(candidate,picture,body);
    const controls = txt('div','','actions');
    const up = btn('上移',() => moveSearchCandidate(index,-1));
    const down = btn('下移',() => moveSearchCandidate(index,1));
    up.disabled = index === 0;
    down.disabled = index === selected.length-1;
    controls.append(up,down,btn('移除',() => {
      selected.splice(index,1);
      renderSearchReview();
    },'danger'));
    body.append(controls);
    card.append(visual,body);
    list.append(card);
  });
  list.scrollTop = scrollTop;
  updateSearchReviewControls();
}

function moveSearchCandidate(index,offset) {
  const {selected} = searchReview;
  const target = index + offset;
  [selected[index],selected[target]] = [selected[target],selected[index]];
  renderSearchReview();
  $('imageSearchCandidates').children[target].querySelector('.actions button:not(:disabled)')?.focus();
}

function updateSearchReviewControls() {
  $('imageSearchCandidates').inert = searchReviewBusy;
  $('imageSearchAccept').disabled = searchReviewBusy || !searchReview?.selected.length;
  for (const id of ['imageSearchReviewClose','imageSearchRestore','imageSearchSkip','project','newProject']) {
    $(id).disabled = searchReviewBusy;
  }
  $('showSearchTasks').disabled = searchReviewBusy || !pid();
}

async function saveSearchReview(action) {
  if (!searchReview || searchReviewBusy) return;
  const {row,revision,selected} = searchReview;
  searchReviewBusy = true;
  updateSearchReviewControls();
  $('imageSearchReviewError').textContent = '';
  try {
    const result = await post('search-review',{
      id:row.id,revision,action,
      selected:action==='accept' ? selected.map(candidate => {
        const picture = candidate.replacement || candidate;
        return {id:candidate.id,meta:{...(candidate.replacement?picture.meta:{}),...picture.changes},
          detail_url:picture.detailUrl,...(candidate.replacement?{replacement:picture.data}:{})};
      }) : [],
    });
    setSearchView('tasks');
    await load();
    await refreshSearchQueue();
    toast(action === 'skip' ? '已跳过这件文物的候选图。'
      : '已入库 ' + result.new_images + ' 张，跳过重复图片 ' + result.duplicates + ' 张。');
  } catch (error) {
    $('imageSearchReviewError').textContent = error.message;
  } finally {
    searchReviewBusy = false;
    updateSearchReviewControls();
  }
}

function setSearchView(view) {
  searchReviewRequest++;
  $('artifactHome').hidden = view !== 'catalog';
  $('workshopFilters').hidden = view !== 'catalog';
  $('projectDocuments').hidden = view !== 'catalog';
  $('build').hidden = view !== 'catalog';
  $('imageSearchPage').hidden = view !== 'tasks';
  $('imageSearchReviewPage').hidden = view !== 'review';
  if (view === 'catalog') $('showSearchTasks').removeAttribute('aria-current');
  else $('showSearchTasks').setAttribute('aria-current','page');
  if (view !== 'review') {
    searchReview = null;
    $('imageSearchCandidates').replaceChildren();
  }
  if (view === 'tasks') drawSearchQueue();
  if (view === 'catalog') $('batchSearch').focus({preventScroll:true});
  else $(view === 'review' ? 'imageSearchReviewTitle' : 'imageSearchTitle').focus({preventScroll:true});
  window.scrollTo(0,0);
}

function setSearchSettings(open) {
  $('imageSearchSettings').hidden = !open;
  $('imageSearchConfigure').setAttribute('aria-expanded',String(open));
  if (!open) return;
  const scope = JSON.stringify([pid(),$('sourceDoc').value,$('search').value,$('group').value,$('filter').value]);
  if (scope !== searchSelectionScope) {
    searchSelectionScope = scope;
    $('imageSearchPickerQuery').value = '';
    resetSearchSelection(true);
  } else {
    renderSearchTargets();
    renderSearchChoices();
  }
}

function openSearchTasks(configure=false) {
  if (!pid() || searchReviewBusy) return;
  $('imageSearchError').textContent = '';
  setSearchView('tasks');
  refreshSearchQueue();
  setSearchSettings(configure);
}

$('batchSearch').onclick = () => openSearchTasks(true);
$('showSearchTasks').onclick = () => openSearchTasks();
$('showWorkshop').onclick = event => {
  if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
  event.preventDefault();
  if (!searchReviewBusy) setSearchView('catalog');
};
$('imageSearchConfigure').onclick = () => setSearchSettings($('imageSearchSettings').hidden);
$('imageSearchStart').onclick = () => startSearch([...searchSelection]);
$('imageSearchEnrich').onclick = enrichCandidates;
$('imageSearchResetSelection').onclick = () => resetSearchSelection(true);
$('imageSearchClearSelection').onclick = () => resetSearchSelection(false);
$('imageSearchPickerQuery').oninput = renderSearchChoices;
$('imageSearchPickerOrder').onchange = renderSearchChoices;
for (const button of $('imageSearchPickerFilters').querySelectorAll('button')) {
  button.onclick = () => {
    $('imageSearchPickerFilters').querySelector('[aria-pressed="true"]').setAttribute('aria-pressed','false');
    button.setAttribute('aria-pressed','true');
    renderSearchChoices();
  };
}
$('imageSearchClose').onclick = () => setSearchView('catalog');
document.addEventListener('heritage-items-loaded',() => {
  if (!$('imageSearchPage').hidden && !$('imageSearchSettings').hidden) setSearchSettings(true);
  refreshSearchQueue();
});
$('project').addEventListener('change',refreshSearchQueue);
if (pid()) refreshSearchQueue();
$('imageSearchReviewClose').onclick = () => setSearchView('tasks');
$('imageSearchRestore').onclick = () => {
  searchReview.selected = [...searchReview.original];
  renderSearchReview();
};
$('imageSearchSkip').onclick = () => {
  if (confirm('跳过这件文物并清空候选图？')) saveSearchReview('skip');
};
$('imageSearchAccept').onclick = () => saveSearchReview('accept');
