const searchLabels = {
  queued:'等待搜索', searching:'正在搜索', review:'待审核',
  missing:'未找到匹配图片', failed:'搜索或下载遇到问题',
  skipped:'已跳过', imported:'已入库',
};
let searchQueue = null, searchTimer, searchRequest = 0, searchStarting = false;
let searchReview = null, searchReviewBusy = false;

function missingInView() {
  return visibleItems().filter(item => item.status === '正常' && !item.photos.length);
}

function drawSearchQueue() {
  const missing = missingInView();
  $('imageSearchScope').textContent = '当前筛选中有 ' + missing.length + ' 条关联正常的缺图文物。';
  if (missing.length > 100) $('imageSearchScope').textContent += ' 请按章节或文明缩小范围，单次最多 100 条。';
  $('imageSearchStart').disabled = searchStarting || !searchQueue || searchQueue.running || !missing.length || missing.length > 100;
  const list = $('imageSearchQueue');
  list.replaceChildren();
  if (!searchQueue) return;
  const {running,done,total,rows,error} = searchQueue;
  $('imageSearchProgress').textContent = running ? '正在搜图 ' + done + ' / ' + total
    : total ? '本次任务已完成 ' + done + ' / ' + total : '';
  if (error) $('imageSearchError').textContent = error;
  if (!rows.length) list.append(txt('p','还没有搜图结果。','foot'));
  for (const row of rows) {
    const card = txt('div','','search-row');
    card.append(txt('strong',row.id + ' · ' + row.name));
    const label = searchLabels[row.state] || row.state;
    card.append(txt('p',row.count ? label + ' · ' + row.count + ' 张' : label,'tag'));
    if (row.warnings.length) {
      const details = document.createElement('details');
      details.append(txt('summary','查看来源或下载提示'));
      for (const warning of row.warnings) details.append(txt('p',warning));
      card.append(details);
    }
    if (row.state === 'review') card.append(btn('审核图片',() => openSearchReview(row),'primary'));
    if (['review','missing','failed','skipped'].includes(row.state)
        && records.some(item => item.id === row.id && item.status === '正常' && !item.photos.length)) {
      const retry = document.createElement('form');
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
    list.append(card);
  }
}

async function refreshSearchQueue() {
  clearTimeout(searchTimer);
  const version = ++searchRequest;
  try {
    const queue = await api(query('search-queue'));
    if (version !== searchRequest || !$('imageSearchDialog').open) return;
    searchQueue = queue;
    drawSearchQueue();
  } catch (error) {
    if (version === searchRequest) $('imageSearchError').textContent = error.message;
  } finally {
    if (version === searchRequest && $('imageSearchDialog').open && searchQueue?.running) {
      searchTimer = setTimeout(refreshSearchQueue,1500);
    }
  }
}

async function startSearch(ids,keyword='') {
  const limit = $('imageSearchLimit');
  if (searchStarting || searchQueue?.running || !limit.reportValidity()) return;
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

async function openSearchReview(row) {
  try {
    const draft = await api(query('search-draft',{id:row.id}));
    if (!$('imageSearchDialog').open || $('imageSearchReview').open) return;
    const original = draft.candidates.map(candidate => ({
      ...candidate,
      title:candidate.meta['图片名称'] || '',
      description:candidate.meta['说明'] || '',
    }));
    searchReview = {row,revision:draft.revision,original,selected:[...original]};
    $('imageSearchReviewTitle').textContent = '审核 · ' + row.name;
    $('imageSearchReviewError').textContent = '';
    renderSearchReview();
    $('imageSearchReview').showModal();
  } catch (error) {
    $('imageSearchError').textContent = error.message;
  }
}

function editCandidateField(candidate,key,label,multiline=false) {
  const field = txt('label',label);
  const control = document.createElement(multiline ? 'textarea' : 'input');
  control.value = candidate[key];
  control.maxLength = multiline ? 12000 : 4000;
  control.oninput = () => {candidate[key] = control.value};
  field.append(control);
  return field;
}

function renderSearchReview() {
  const list = $('imageSearchCandidates');
  const scrollTop = list.scrollTop;
  list.replaceChildren();
  const {row,revision,selected,original} = searchReview;
  $('imageSearchReviewCount').textContent = '保留 ' + selected.length + ' / ' + original.length + ' 张';
  selected.forEach((candidate,index) => {
    const card = txt('li','','package-image');
    const photo = document.createElement('img');
    photo.src = candidate.thumbnail;
    photo.alt = candidate.title;
    photo.loading = 'lazy';
    const preview = document.createElement('button');
    preview.setAttribute('aria-label','放大第 ' + (index+1) + ' 张候选图片');
    preview.append(photo);
    preview.onclick = () => showPhotoPreview(
      {...candidate.meta,'图片名称':candidate.title,'说明':candidate.description},
      candidate.title || row.name,row.id + ' · ' + row.name,
      query('search-photo',{id:row.id,revision,file:candidate.id}),
    );
    const body = txt('div','');
    body.append(txt('p',(index+1) + '. ' + candidate.provider,'tag'),txt('p',candidate.evidence));
    const source = txt('a','打开出处网页','link');
    source.href = candidate.source;
    source.target = '_blank';
    source.rel = 'noopener noreferrer';
    body.append(source);
    if (candidate.meta['许可']) body.append(txt('p',candidate.meta['许可'],'foot'));
    body.append(editCandidateField(candidate,'title','图片名称'),editCandidateField(candidate,'description','图片说明',true));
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
    card.append(preview,body);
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
  for (const id of ['imageSearchReviewClose','imageSearchRestore','imageSearchSkip']) $(id).disabled = searchReviewBusy;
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
      selected:selected.map(({id,title,description}) => ({id,title,description})),
    });
    $('imageSearchReview').close();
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

$('batchSearch').onclick = () => {
  if (!pid()) return;
  searchQueue = null;
  $('imageSearchProgress').textContent = '';
  $('imageSearchError').textContent = '';
  $('imageSearchDialog').showModal();
  drawSearchQueue();
  refreshSearchQueue();
};
$('imageSearchStart').onclick = () => startSearch(missingInView().map(item => item.id));
$('imageSearchClose').onclick = () => $('imageSearchDialog').close();
$('imageSearchDialog').addEventListener('close',() => {
  clearTimeout(searchTimer);
  searchRequest++;
});
$('imageSearchReviewClose').onclick = () => $('imageSearchReview').close();
$('imageSearchReview').addEventListener('cancel',event => {if (searchReviewBusy) event.preventDefault()});
$('imageSearchReview').addEventListener('close',() => {
  searchReview = null;
  $('imageSearchCandidates').replaceChildren();
});
$('imageSearchRestore').onclick = () => {
  searchReview.selected = [...searchReview.original];
  renderSearchReview();
};
$('imageSearchSkip').onclick = () => {
  if (confirm('跳过这件文物并清空候选图？')) saveSearchReview('skip');
};
$('imageSearchAccept').onclick = () => saveSearchReview('accept');
