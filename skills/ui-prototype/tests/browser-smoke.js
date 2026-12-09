(async function runBrowserSmoke(checkPage) {
  // 仅在临时库运行：调用方先建 qa-alpha / qa-beta 两个项目、五类模板与 sandbox-probe.html。
  const registry = await fetch('registry.json').then(r => r.json());
  if (!['qa-alpha', 'qa-beta'].every(id => registry.projects.some(p => p.id === id))) {
    throw new Error('请在临时 QA 夹具库运行，不要在用户原型库执行。');
  }
  const results = [];
  const assert = (name, condition, detail = null) => results.push({ name, pass: Boolean(condition), detail });
  const pause = ms => new Promise(resolve => setTimeout(resolve, ms));
  async function until(predicate) {
    for (let i = 0; i < 120; i++) { if (predicate()) return; await pause(50); }
    throw new Error('等待测试页面状态超时');
  }
  async function withFrame(path, width, test) {
    const frame = document.createElement('iframe');
    frame.style.cssText = `position:fixed;left:-20000px;top:0;width:${width}px;height:900px;border:0;opacity:0;pointer-events:none`;
    frame.src = path;
    try {
      await new Promise((resolve, reject) => {
        const timer = setTimeout(() => reject(new Error(`加载超时: ${path}`)), 10000);
        frame.onload = () => { clearTimeout(timer); resolve(); };
        frame.onerror = () => { clearTimeout(timer); reject(new Error(`加载失败: ${path}`)); };
        document.body.append(frame);
      });
      await test(frame.contentDocument, frame.contentWindow);
    } finally { frame.remove(); }
  }

  for (const kind of ['wireframe', 'hifi', 'component', 'doc', 'slides']) for (const width of [375, 768, 1280]) {
    await withFrame(`_templates/${kind}.html`, width, async (doc, win) => {
      const qa = checkPage(doc);
      assert(`${kind}/${width}:类型`, doc.documentElement.dataset.kind === kind);
      assert(`${kind}/${width}:布局与可访问名称`, !qa.errors.length, qa.errors);
      assert(`${kind}/${width}:没有未声明裁切`, !qa.warnings.some(w => w.type === 'clipped-content'), qa.warnings);
      if (width !== 375) return;
      if (kind === 'wireframe') {
        doc.querySelector('#period').value = 'month'; doc.querySelector('#apply').click();
        assert('线稿:筛选反馈', doc.querySelector('#filter-status').textContent.includes('最近 30 天'));
        const probe = doc.createElement('div'); probe.style.cssText = 'height:30px;width:30px;background:linear-gradient(red,blue)'; doc.body.append(probe);
        const colored = checkPage(doc);
        assert('QA:彩色渐变不再误通过', colored.errors.some(e => e.type === 'wireframe-color'));
        probe.remove();
      }
      if (kind === 'hifi') {
        const original = win.getComputedStyle(doc.body).backgroundColor;
        const name = doc.querySelector('#display-name'), initial = name.value;
        assert('高保真:默认浅色主题', doc.documentElement.dataset.theme === 'light');
        doc.querySelector('input[value="dark"]').click();
        assert('高保真:深色主题真实改变背景', original !== win.getComputedStyle(doc.body).backgroundColor);
        name.value = '未保存演示'; name.dispatchEvent(new win.Event('input', { bubbles: true }));
        doc.querySelector('button[type="reset"]').click();
        assert('高保真:取消恢复初始内容与主题', name.value === initial && original === win.getComputedStyle(doc.body).backgroundColor);
        name.value = '已保存演示'; name.dispatchEvent(new win.Event('input', { bubbles: true }));
        doc.querySelector('input[value="dark"]').click(); doc.querySelector('button[type="submit"]').click();
        assert('高保真:保存明确为页面内模拟', doc.querySelector('#save-status').textContent.includes('已模拟保存'));
        name.value = '临时变更'; doc.querySelector('input[value="light"]').click(); doc.querySelector('button[type="reset"]').click();
        assert('高保真:取消恢复最近保存', name.value === '已保存演示' && doc.documentElement.dataset.theme === 'dark');
        doc.querySelector('input[value="system"]').click();
        const expected = win.matchMedia('(prefers-color-scheme: dark)').matches ? 'rgb(13, 13, 17)' : 'rgb(245, 245, 250)';
        assert('高保真:系统主题匹配系统偏好', win.getComputedStyle(doc.body).backgroundColor === expected);
      }
      if (kind === 'component') {
        doc.querySelector('#primary-button').click(); assert('组件:按钮有反馈', doc.querySelector('#button-status').textContent.includes('1 次'));
        const code = doc.querySelector('#short-code'); code.value = 'demo'; code.dispatchEvent(new win.Event('input', { bubbles: true }));
        assert('组件:校验状态改变', code.getAttribute('aria-invalid') === 'false');
        doc.querySelector('#preview-switch').click(); assert('组件:开关反馈', doc.querySelector('#switch-status').textContent.includes('已关闭'));
      }
      if (kind === 'doc') {
        assert('文档:无侧栏也能运行QA', !doc.querySelector('aside') && Array.isArray(qa.errors));
        assert('文档:没有虚构研究结论', !doc.body.textContent.includes('样本 12 人') && doc.body.textContent.includes('全部待提供'));
      }
      if (kind === 'slides') {
        const counter = doc.querySelector('#slide-counter');
        assert('演示稿:初始页码存在', counter && counter.textContent.includes('1'));
        doc.querySelector('#next-slide').click();
        assert('演示稿:下一页切换生效', counter.textContent.includes('2'));
        doc.querySelector('#prev-slide').click();
        assert('演示稿:上一页切换生效', counter.textContent.includes('1'));
        doc.querySelector('#overview-toggle').click();
        assert('演示稿:全览模式可切换', doc.querySelector('#overview-toggle').getAttribute('aria-pressed') === 'true');
      }
    });
  }

  // 画廊烟雾检查与安全预览隔离检查
  for (const width of [375, 768, 1280]) await withFrame('index.html', width, async (doc, win) => {
    await until(() => doc.querySelectorAll('#tabs button').length === 3);
    const qa = checkPage(doc);
    assert(`画廊/${width}:布局与可访问名称`, !qa.errors.length, qa.errors);
    assert(`画廊/${width}:三大入口卡片就绪`, doc.querySelectorAll('.newtile').length === 3);
    doc.querySelector('[data-project="qa-beta"]').click();
    doc.querySelector('.newtile[data-category="doc"]').click();
    assert(`画廊/${width}:提示词绑定选定项目`, doc.querySelector('#prompt').value.includes('qa-beta') && !doc.querySelector('#prompt').value.includes('qa-alpha'));
    assert(`画廊/${width}:不生成依赖PWD的命令`, !doc.querySelector('#prompt').value.includes('$PWD'));
    doc.querySelector('#close-dialog').click();
    doc.querySelector('[data-project="all"]').click();
    const q = doc.querySelector('#q'); q.value = 'sandbox-probe'; q.dispatchEvent(new win.Event('input', { bubbles: true }));
    await until(() => doc.querySelectorAll('.card').length === 1);
    assert(`画廊/${width}:搜索定位到工作台`, doc.querySelector('.card').dataset.fileUrl.endsWith('/sandbox-probe.html'));
    win.frameElement.style.left = '0';
    await until(() => doc.querySelector('.page')?.dataset.loaded === 'true' && doc.querySelector('.page iframe')?.contentDocument === null);
    const child = doc.querySelector('.page iframe');
    assert(`画廊/${width}:空sandbox与独立来源`, child.getAttribute('sandbox') === '' && child.contentDocument === null);
    assert(`画廊/${width}:预览禁脚本和网络`, child.srcdoc.includes("script-src 'none'") && child.srcdoc.includes("connect-src 'none'"));
    assert(`画廊/${width}:子页不能修改父页`, !doc.documentElement.dataset.sandboxProbe);
    doc.querySelector('#view').click();
    assert(`画廊/${width}:列表不创建预览iframe`, !doc.querySelector('.page iframe'));
  });

  // 工作台外壳 viewer.html 烟雾检查
  for (const width of [375, 768, 1280]) await withFrame('viewer.html?project=qa-alpha&file=20261204-settings-v2.html', width, async (doc) => {
    await until(() => doc.querySelectorAll('#version-select option').length === 2);
    const qa = checkPage(doc);
    assert(`工作台/${width}:布局与可访问名称`, !qa.errors.length, qa.errors);
    assert(`工作台/${width}:聚合版本族选项`, doc.querySelectorAll('#version-select option').length === 2);
    assert(`工作台/${width}:对比按钮可用`, !doc.querySelector('#compare-btn').disabled);
    doc.querySelector('[data-mode="code"]').click();
    assert(`工作台/${width}:切换源码视图`, !doc.querySelector('#code-panel').hidden);
    doc.querySelector('[data-mode="context"]').click();
    assert(`工作台/${width}:切换项目规范视图`, !doc.querySelector('#context-panel').hidden);
    doc.querySelector('[data-mode="preview"]').click();
    doc.querySelector('#annotate-btn').click();
    assert(`工作台/${width}:打开批注抽屉`, !doc.querySelector('#drawer').hidden && !doc.querySelector('#pane-comments').hidden);
  });

  return { passed: results.filter(r => r.pass).length, failed: results.filter(r => !r.pass).length, results };
})
