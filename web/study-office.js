(() => {
  const $ = id => document.getElementById(id);
  const query = new URLSearchParams(location.search);
  const version = query.get('id');
  const mode = query.get('mode')==='edit' ? 'edit' : 'view';
  const returnQuery = new URLSearchParams();
  if (query.get('visit')) returnQuery.set('visit',query.get('visit'));
  if (query.get('entry')) returnQuery.set('id',query.get('entry'));
  if (query.get('trash')==='1') returnQuery.set('trash','1');
  const back = () => location.replace('/study?'+returnQuery);
  const notice = message => $('officeStatus').textContent=message;
  const close = $('officeClose');
  let editor, key;
  let ready = false;
  let checking = false;
  let finishing = false;

  function showError(message) {
    $('officeError').hidden = false;
    $('officeError').textContent = message;
  }
  async function json(url, options) {
    const response = await fetch(url,options);
    const value = await response.json();
    if (!response.ok) throw Error(value.error || '读取文档失败');
    return value;
  }
  async function waitForSave() {
    if (checking) return;
    checking = true;
    close.disabled = true;
    $('officeBack').hidden = true;
    $('officeError').hidden = true;
    try {
      for (let attempt=0;attempt<30;attempt++) {
        const {state} = await json('/api/study/office/status?'+new URLSearchParams({id:key}));
        if (state==='saved' || state==='unchanged') {
          back();
          return;
        }
        if (state==='history' || state==='error') {
          notice(state==='history' ? '已保存到历史版本。编辑期间，当前版本发生了变更。' : 'ONLYOFFICE 未能保存这次修改。');
          close.textContent = '返回学习资料';
          close.onclick = back;
          return;
        }
        await new Promise(resolve=>setTimeout(resolve,1000));
      }
      showError('暂未收到保存结果，可以继续检查。');
      $('officeBack').hidden = false;
      close.textContent = '检查保存结果';
      close.onclick = waitForSave;
    } catch (failure) {
      showError(failure.message);
      $('officeBack').hidden = false;
      close.textContent = '检查保存结果';
      close.onclick = waitForSave;
    } finally {
      checking = false;
      close.disabled = false;
    }
  }
  function finish() {
    if (finishing) return;
    finishing = true;
    editor?.destroyEditor();
    editor = null;
    if (mode==='view') { back(); return; }
    notice('正在保存编辑结果…');
    waitForSave();
  }
  close.onclick = back;
  if (version) {
    $('officeDownload').href = '/api/study/file?'+new URLSearchParams({id:version,download:'1'});
    $('officeDownload').hidden = false;
  }
  async function load() {
    try {
      if (location.pathname==='/study/pdf') {
        const params = new URLSearchParams({id:version});
        const {name,extension} = await json('/api/study/file-info?'+params);
        if (extension!=='.pdf') throw Error('请选择 PDF 文件');
        $('officeTitle').textContent = name;
        document.title = name+' · 学习资料';
        const frame = document.createElement('iframe');
        frame.title = name;
        frame.src = '/api/study/file?'+params;
        $('officeWorkspace').replaceChildren(frame);
        close.textContent = '关闭预览';
        notice('PDF 预览');
        return;
      }
      const {config,entry} = await json('/api/study/office/open',{
        method:'POST',
        headers:{'Content-Type':'application/json','X-Heritage-Token':$('officeWorkspace').dataset.token},
        body:JSON.stringify({id:version,mode}),
      });
      if (!window.DocsAPI) throw Error('无法加载 ONLYOFFICE 编辑器，请重试。');
      returnQuery.set('id',entry);
      $('officeBack').href = '/study?'+returnQuery;
      key = config.document.key;
      $('officeTitle').textContent = config.document.title;
      document.title = config.document.title+' · 学习资料';
      config.events = {
        onDocumentReady() {
          ready = true;
          notice(mode==='edit' ? '在线编辑 · 结束编辑后，改动将保存为新版本' : '只读预览');
          close.textContent = mode==='edit' ? '结束编辑' : '关闭预览';
          close.onclick = () => editor.requestClose();
        },
        onRequestClose:finish,
        onError(event) {
          const code = event.data?.errorCode;
          if (!ready) notice('');
          showError('ONLYOFFICE 无法继续处理该文档'+(code===undefined ? '。' : '（'+code+'）。'));
        },
      };
      editor = new window.DocsAPI.DocEditor('officeEditor',config);
    } catch (failure) {
      notice('');
      showError(failure.message);
    }
  }
  load();
})();
