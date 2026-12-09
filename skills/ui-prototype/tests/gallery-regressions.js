(async function runGalleryRegressions() {
  // 只在一次性 QA 库执行；每个测试 iframe 自行回收，不污染真实画廊状态。
  const registry = await fetch('registry.json').then(r => r.json());
  if (!['qa-alpha', 'qa-beta'].every(id => registry.projects.some(p => p.id === id))) {
    throw new Error('请在临时 QA 夹具库运行。');
  }
  const results = [];
  const assert = (name, pass, detail = null) => results.push({ name, pass: Boolean(pass), detail });
  const pause = ms => new Promise(resolve => setTimeout(resolve, ms));
  async function ready(frame) {
    for (let i = 0; i < 120; i++) {
      if (frame.contentDocument?.querySelectorAll('#tabs button').length === 3) return;
      await pause(50);
    }
    throw new Error('等待画廊超时');
  }
  for (const width of [375, 768, 1280]) {
    const frame = document.createElement('iframe');
    frame.style.cssText = `position:fixed;left:-20000px;top:0;width:${width}px;height:900px;border:0`;
    frame.src = 'index.html?project=qa-beta&view=list&q=sandbox';
    document.body.append(frame);
    try {
      await ready(frame);
      let doc = frame.contentDocument, win = frame.contentWindow;
      assert(`${width}:URL恢复项目`, doc.querySelector('[aria-pressed="true"][data-project]')?.dataset.project === 'qa-beta');
      assert(`${width}:URL恢复搜索与视图`, doc.querySelector('#q').value === 'sandbox' && doc.querySelector('#grid').classList.contains('list'));
      const tab = doc.querySelector('[data-project="qa-alpha"]');
      tab.focus(); tab.click();
      assert(`${width}:项目切换保留焦点`, doc.activeElement === tab);
      assert(`${width}:项目写入URL`, new URL(win.location.href).searchParams.get('project') === 'qa-alpha');

      // 测试版本折叠与展开（settings-v1 + settings-v2）
      const q = doc.querySelector('#q');
      q.value = 'settings'; q.dispatchEvent(new win.Event('input', { bubbles: true }));
      assert(`${width}:默认折叠同组历史版本为1张卡`, doc.querySelectorAll('.card').length === 1);
      doc.querySelector('#fold-btn').click();
      assert(`${width}:关闭折叠展开全部2版`, doc.querySelectorAll('.card').length === 2);
      doc.querySelector('#fold-btn').click();

      // 搜索与中文类型名、文件名、品类过滤
      q.value = 'wireframe'; q.dispatchEvent(new win.Event('input', { bubbles: true }));
      doc.querySelector('#view').click();
      assert(`${width}:搜索与默认视图规范化URL`, new URL(win.location.href).searchParams.get('q') === 'wireframe' && !new URL(win.location.href).searchParams.has('view'));
      q.value = '线稿'; q.dispatchEvent(new win.Event('input', { bubbles: true }));
      assert(`${width}:支持按中文类型名搜索`, doc.querySelectorAll('.card').length === 1 && doc.querySelector('.card').dataset.fileUrl.endsWith('/wireframe.html'));
      q.value = '演示稿'; q.dispatchEvent(new win.Event('input', { bubbles: true }));
      assert(`${width}:支持搜索slides演示稿`, doc.querySelectorAll('.card').length === 1 && doc.querySelector('.card').dataset.fileUrl.endsWith('/slides.html'));
      q.value = 'component.html'; q.dispatchEvent(new win.Event('input', { bubbles: true }));
      assert(`${width}:支持按文件名搜索`, doc.querySelectorAll('.card').length === 1 && doc.querySelector('.card').dataset.fileUrl.endsWith('/component.html'));

      // 大类筛选 Slides
      q.value = ''; q.dispatchEvent(new win.Event('input', { bubbles: true }));
      doc.querySelector('#cat-bar [data-category="slides"]').click();
      assert(`${width}:按Slides大类筛选`, doc.querySelectorAll('.card').length === 1 && doc.querySelector('.card').dataset.fileUrl.endsWith('/slides.html'));
      doc.querySelector('#cat-bar [data-category="all"]').click();

      q.value = 'wireframe'; q.dispatchEvent(new win.Event('input', { bubbles: true }));
      await new Promise((resolve, reject) => {
        const timer = setTimeout(() => reject(new Error('刷新超时')), 10000);
        frame.addEventListener('load', () => { clearTimeout(timer); resolve(); }, { once: true });
        win.location.reload();
      });
      await ready(frame); doc = frame.contentDocument; win = frame.contentWindow;
      assert(`${width}:刷新保持上下文`, doc.querySelector('[data-project="qa-alpha"]').getAttribute('aria-pressed') === 'true' && doc.querySelector('#q').value === 'wireframe' && !doc.querySelector('#grid').classList.contains('list'));

      win.history.replaceState(null, '', '?project=qa-beta&view=list');
      win.dispatchEvent(new win.PopStateEvent('popstate'));
      assert(`${width}:popstate同步控件`, doc.querySelector('#q').value === '' && doc.querySelector('[data-project="qa-beta"]').getAttribute('aria-pressed') === 'true' && doc.querySelector('#grid').classList.contains('list'));

      // 双模式创作弹窗（默认极速直出，勾选切换严谨确认）
      doc.querySelector('.newtile[data-category="doc"]').click();
      let prompt = doc.querySelector('#prompt').value;
      assert(`${width}:默认生成极速直出提示词`, prompt.includes('qa-beta') && prompt.includes('直接创作'));
      doc.querySelector('#confirm-mode').click();
      prompt = doc.querySelector('#prompt').value;
      assert(`${width}:勾选严谨模式切换确认单提示词`, prompt.includes('需求确认单') && prompt.includes('等待我明确确认'));
      doc.querySelector('#confirm-mode').click();
      doc.querySelector('#close-dialog').click();

      // 空库可直接使用新建项目入口
      win.boot({ libraryId: 'qa-empty', projects: [], artifacts: [] });
      doc.querySelector('#new-project').click();
      assert(`${width}:空库可直接打开新建项目弹窗`, doc.querySelector('#create-dialog').open && doc.querySelector('#dlg-project').value === '__new__');
      doc.querySelector('#close-dialog').click();

      win.history.replaceState(null, '', '?project=missing&view=unknown&category=bad&keep=1');
      win.boot(registry);
      const url = new URL(win.location.href);
      assert(`${width}:失效参数回退且保留其他参数`, doc.querySelector('[data-project="all"]').getAttribute('aria-pressed') === 'true' && !url.searchParams.has('project') && !url.searchParams.has('view') && !url.searchParams.has('category') && url.searchParams.get('keep') === '1');
    } finally { frame.remove(); }
  }
  return { passed: results.filter(r => r.pass).length, failed: results.filter(r => !r.pass).length, results };
})
