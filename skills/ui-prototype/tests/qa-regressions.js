(async function runQaRegressions(checkPage) {
  // 接收真实 QA 函数；所有反例均在临时同源 srcdoc 中运行，不访问库或用户存储。
  const results = [];
  const assert = (name, condition, detail = null) => results.push({name, pass:Boolean(condition), detail});
  const clips = (qa, id) => qa.warnings.filter(w => w.type === 'clipped-content' && w.target === `#${id}`);
  // 无论加载、QA 或断言回调是否抛错，都移除本次创建的 iframe。
  async function withFrame(name, html, test) {
    const frame = document.createElement('iframe');
    frame.style.cssText = 'position:fixed;left:-20000px;top:0;width:640px;height:480px;border:0;opacity:0;pointer-events:none';
    frame.setAttribute('sandbox', 'allow-same-origin');
    frame.setAttribute('aria-hidden', 'true');
    frame.tabIndex = -1;
    let timer;
    try {
      await new Promise((resolve, reject) => {
        timer = setTimeout(() => reject(new Error(`加载反例超时: ${name}`)), 10000);
        frame.onload = () => { clearTimeout(timer); resolve(); };
        frame.onerror = () => reject(new Error(`加载反例失败: ${name}`));
        frame.srcdoc = `<!doctype html><html lang="zh-CN" data-kind="wireframe"><head><meta charset="UTF-8">
          <title>临时 QA 反例</title><style>
            html { color:black; background:white; }
            body { margin:8px; font:16px/20px monospace; }
            .clip { width:80px; height:20px; overflow:hidden; margin-bottom:8px; }
            .ellipsis { white-space:nowrap; text-overflow:ellipsis; }
            .clamp { width:80px; overflow:hidden; display:-webkit-box; -webkit-box-orient:vertical; -webkit-line-clamp:2; }
            svg { display:block; }
          </style></head><body>${html}</body></html>`;
        document.body.append(frame);
      });
      const doc = frame.contentDocument;
      const before = doc.documentElement.outerHTML;
      const qa = checkPage(doc);
      assert(`${name}:QA 不修改 DOM`, doc.documentElement.outerHTML === before);
      await test(qa, doc);
    } finally {
      clearTimeout(timer);
      frame.onload = frame.onerror = null;
      frame.remove();
    }
    assert(`${name}:临时 iframe 已清理`, !frame.isConnected);
  }
  // 校验实际尺寸，防止夹具未产生溢出时测试意外通过。
  function assertClip(qa, doc, id, axis) {
    const el = doc.getElementById(id);
    const scrollSize = axis === 'x' ? el.scrollWidth : el.scrollHeight;
    const clientSize = axis === 'x' ? el.clientWidth : el.clientHeight;
    const warning = clips(qa, id).find(w => w.axis === axis);
    assert(`${id}/${axis}:夹具确实溢出`, scrollSize > clientSize + 1, {scrollSize, clientSize});
    assert(`${id}/${axis}:报告裁切方向和尺寸`, warning?.scrollSize === scrollSize && warning?.clientSize === clientSize, clips(qa, id));
  }
  await withFrame('双轴裁切', `
    <div id="vertical" class="clip"><div style="height:61px">纵向内容</div></div>
    <div id="horizontal" class="clip"><div style="width:180px;height:20px">横向内容</div></div>
    <div id="both" class="clip"><div style="width:180px;height:61px">双轴内容</div></div>
    <div id="overflow-clip" class="clip" style="overflow:clip"><div style="width:180px;height:61px">clip 内容</div></div>
    <div id="allowed" class="clip" data-qa-allow-clip><div style="width:180px;height:61px">有意裁切</div></div>
    <div id="allowed-parent" data-qa-allow-clip>
      <div id="nested-clip" class="clip"><div style="height:61px">独立裁切</div></div>
    </div>
  `, (qa, doc) => {
    assertClip(qa, doc, 'vertical', 'y');
    assertClip(qa, doc, 'horizontal', 'x');
    for (const id of ['both','overflow-clip']) for (const axis of ['x','y']) assertClip(qa, doc, id, axis);
    const allowed = doc.getElementById('allowed');
    assert('允许裁切:对照确实双轴溢出', allowed.scrollHeight > allowed.clientHeight && allowed.scrollWidth > allowed.clientWidth);
    assert('允许裁切:元素本身无警告', !clips(qa, 'allowed').length, qa.warnings);
    assertClip(qa, doc, 'nested-clip', 'y');
    assert('双轴裁切:没有其他 QA 错误', !qa.errors.length, qa.errors);
  });
  await withFrame('根容器隐藏溢出', `
    <style>body { overflow-x: hidden; }</style>
    <div style="width:900px;height:20px">超出视口宽度的内容</div>
  `, (qa, doc) => {
    assert('body 隐藏溢出:夹具确实溢出', doc.body.scrollWidth > doc.body.clientWidth + 1);
    assert('body 隐藏溢出:报告裁切警告', qa.warnings.some(w => w.type === 'clipped-content' && w.target === 'body' && w.axis === 'x'), qa.warnings);
  });
  await withFrame('html clip 隐藏溢出', `
    <style>html { overflow-x: clip; }</style>
    <div style="width:900px;height:20px">超出视口宽度的内容</div>
  `, (qa, doc) => {
    assert('html clip 溢出:夹具确实溢出', doc.documentElement.scrollWidth > doc.documentElement.clientWidth + 1);
    assert('html clip 溢出:报告裁切警告', qa.warnings.some(w => w.type === 'clipped-content' && w.target === 'html' && w.axis === 'x'), qa.warnings);
  });
  await withFrame('文本省略边界', `
    <div id="ellipsis" class="clip ellipsis">这是一段应该显示省略号而不是报告裁切的长文本</div>
    <div id="ellipsis-vertical" class="clip ellipsis" style="line-height:61px">省略号不能豁免纵向裁切</div>
    <div id="inactive-ellipsis" class="clip" style="text-overflow:ellipsis"><div style="width:180px">没有单行省略</div></div>
    <div id="line-clamp" class="clamp">多行省略文本 多行省略文本 多行省略文本 多行省略文本 多行省略文本</div>
    <div id="inline-clamp" class="clamp" style="display:-webkit-inline-box">多行省略文本 多行省略文本 多行省略文本 多行省略文本</div>
    <div id="normal-clamp" class="clamp" style="line-height:normal">默认行高多行省略 默认行高多行省略 默认行高多行省略 默认行高多行省略</div>
    <div id="inactive-flow-root" class="clip" style="display:flow-root;-webkit-line-clamp:2;-webkit-box-orient:vertical"><div style="height:61px">不是有效的两行省略</div></div>
    <div id="clamp-horizontal" class="clamp">UnbreakableLongTextWithoutSpaces<br>更多文本<br>更多文本</div>
    <div id="inactive-clamp" class="clip" style="-webkit-line-clamp:2;-webkit-box-orient:vertical"><div style="height:61px">没有启用多行省略</div></div>
    <div class="clamp" style="width:200px">
      <div id="clamp-child" class="clip"><div style="height:61px">后代独立裁切</div></div>
    </div>
  `, (qa, doc) => {
    const ellipsis = doc.getElementById('ellipsis'), clamp = doc.getElementById('line-clamp');
    assert('单行省略:夹具确实横向溢出', ellipsis.scrollWidth > ellipsis.clientWidth + 1);
    assert('单行省略:有意裁切豁免', !clips(qa, 'ellipsis').length, qa.warnings);
    assertClip(qa, doc, 'ellipsis-vertical', 'y');
    assert('单行省略:纵向问题不取消横向豁免', !clips(qa, 'ellipsis-vertical').some(w => w.axis === 'x'), qa.warnings);
    assertClip(qa, doc, 'inactive-ellipsis', 'x');
    assert('多行省略:夹具确实纵向溢出', clamp.scrollHeight > clamp.clientHeight + 1);
    assert('多行省略:有意裁切豁免', !clips(qa, 'line-clamp').length, qa.warnings);
    const inline = doc.getElementById('inline-clamp');
    assert('行内多行省略:夹具确实纵向溢出', inline.scrollHeight > inline.clientHeight + 1);
    assert('行内多行省略:有意裁切豁免', !clips(qa, 'inline-clamp').length, qa.warnings);
    assertClip(qa, doc, 'inactive-flow-root', 'y');
    const normal = doc.getElementById('normal-clamp');
    assert('默认行高省略:夹具确实纵向溢出', normal.scrollHeight > normal.clientHeight + 1);
    assert('默认行高省略:不误报意外裁切', !clips(qa, 'normal-clamp').length, qa.warnings);
    assert('默认行高省略:不确定性要求视觉复核', qa.warnings.some(w => w.type === 'clamp-review-required' && w.target === '#normal-clamp'), qa.warnings);
    assertClip(qa, doc, 'clamp-horizontal', 'x');
    assertClip(qa, doc, 'inactive-clamp', 'y');
    assertClip(qa, doc, 'clamp-child', 'y');
  });
  await withFrame('控件名称来源与隐藏内容', `
    <button id="decorative-only"><span aria-hidden="true">×</span></button>
    <button id="display-hidden-only"><span style="display:none">关闭</span></button>
    <button id="visibility-hidden-only"><span style="visibility:hidden">关闭</span></button>
    <button id="restored-visibility"><span style="visibility:hidden"><span style="visibility:visible">关闭</span></span></button>
    <button id="visible-text"><span aria-hidden="true">×</span><span>关闭</span></button>
    <button id="screen-reader-text"><span style="position:absolute;width:1px;height:1px;overflow:hidden;clip-path:inset(50%)" data-qa-allow-clip>关闭</span></button>
    <button id="aria-name" aria-label="关闭"><span aria-hidden="true">×</span></button>
    <button id="title-name" title="关闭"></button>
    <button id="image-content"><img alt="搜索" width="20" height="20" src="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='20' height='20'%3E%3Crect width='20' height='20'/%3E%3C/svg%3E"></button>
    <input id="reset-value" type="reset" value="重置">
    <input id="submit-default" type="submit">
    <input id="reset-default" type="reset">
    <input id="button-value" type="button" value="执行">
    <input id="button-empty" type="button" value="">
    <input id="reset-empty" type="reset" value="">
    <input id="image-alt" type="image" alt="搜索" width="20" height="20" src="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='20' height='20'%3E%3Crect width='20' height='20'/%3E%3C/svg%3E">
    <span id="hidden-label" hidden><span hidden>显式关联的隐藏名称</span></span>
    <input id="hidden-reference" aria-labelledby="hidden-label">
    <span id="visible-label"><span aria-hidden="true">装饰文字</span></span>
    <input id="decorative-reference" aria-labelledby="visible-label">
    <button id="empty-reference-fallback" aria-labelledby="visible-label" aria-label="关闭"></button>
    <label for="native-label">姓名</label><input id="native-label">
    <label for="hidden-native-label" style="display:none">隐藏标签</label><input id="hidden-native-label">
    <label for="decorative-native-label"><span aria-hidden="true">装饰标签</span></label><input id="decorative-native-label">
    <label for="transparent-named">透明但可访问的控件</label><input id="transparent-named" type="checkbox" style="opacity:0">
    <input id="transparent-unnamed" type="checkbox" style="opacity:0">
    <a id="icon-link-unnamed" href="#detail"><span aria-hidden="true">→</span></a>
    <a id="icon-link-named" href="#detail" aria-label="查看详情"><span aria-hidden="true">→</span></a>
    <a id="text-link-named" href="#detail">查看详情</a>
    <div id="role-button-unnamed" role="button" tabindex="0"><span aria-hidden="true">×</span></div>
    <div id="role-button-named" role="button" tabindex="0">关闭弹窗</div>
    <div style="display:none"><input id="hidden-control"></div>
  `, (qa, doc) => {
    const missing = qa.errors.filter(e => e.type === 'missing-accessible-name').map(e => e.target);
    for (const id of ['decorative-only','display-hidden-only','visibility-hidden-only','button-empty','reset-empty',
      'decorative-reference','decorative-native-label','transparent-unnamed','icon-link-unnamed','role-button-unnamed']) {
      assert(`${id}:缺少名称时报告错误`, missing.includes(`#${id}`), missing);
    }
    for (const id of ['visible-text','restored-visibility','screen-reader-text','aria-name','title-name','image-content',
      'reset-value','submit-default','reset-default','button-value','image-alt','hidden-reference','empty-reference-fallback',
      'native-label','transparent-named','icon-link-named','text-link-named','role-button-named']) {
      assert(`${id}:有效名称不误报`, !missing.includes(`#${id}`), missing);
    }
    assert('隐藏原生标签:不把规范允许的来源直接报错', !missing.includes('#hidden-native-label'), missing);
    assert('隐藏原生标签:必须复核浏览器差异而非直接通过', qa.warnings.some(w => w.type === 'accessible-name-review-required' && w.target === '#hidden-native-label'), qa.warnings);
    assert('隐藏控件:不检查未进入可访问树的子控件', !missing.includes('#hidden-control'), missing);
    assert('装饰按钮:存在文字但已排除命名', doc.querySelector('#decorative-only').textContent === '×');
    assert('透明控件:仍保留名称检查', doc.defaultView.getComputedStyle(doc.querySelector('#transparent-unnamed')).opacity === '0');
  });
  await withFrame('未绘制的边框颜色', `
    <style>.no-border::before { content:'示例'; display:block; border:0 solid red; }</style>
    <div id="zero-border" style="border:0 solid red">没有边框</div>
    <div id="none-border" style="border:2px none red">没有边框</div>
    <div id="hidden-border" style="border:2px hidden red">没有边框</div>
    <div id="pseudo-border" class="no-border">伪元素没有边框</div>
  `, (qa, doc) => {
    for (const id of ['zero-border','none-border','hidden-border','pseudo-border']) {
      const pseudo = id === 'pseudo-border' ? '::before' : null;
      const style = doc.defaultView.getComputedStyle(doc.getElementById(id), pseudo);
      assert(`${id}:夹具确实不绘制边框`, parseFloat(style.borderTopWidth) === 0, style.borderTopWidth);
      assert(`${id}:保留红色声明作为反例`, style.borderTopColor === 'rgb(255, 0, 0)', style.borderTopColor);
      assert(`${id}:未绘制颜色不报错`, !qa.colorChecks.colored.some(c => c.target.startsWith(`#${id}`)), qa.colorChecks);
    }
    assert('不可见边框:不产生线稿颜色错误', !qa.errors.some(e => e.type === 'wireframe-color'), qa.errors);
  });
  await withFrame('隐藏伪元素颜色', `
    <style>
      .pseudo-display::before { content:'红'; display:none; color:red; background:blue; }
      .pseudo-vis::before { content:'红'; visibility:hidden; color:red; background:blue; }
      .pseudo-opacity::after { content:'红'; opacity:0; color:red; background:blue; }
    </style>
    <div class="pseudo-display">隐藏伪元素 display</div>
    <div class="pseudo-vis">隐藏伪元素 visibility</div>
    <div class="pseudo-opacity">隐藏伪元素 opacity</div>
  `, qa => {
    assert('隐藏伪元素:不误报彩色', !qa.colorChecks.colored.length && !qa.errors.some(e => e.type === 'wireframe-color'), qa.colorChecks);
  });
  await withFrame('实际绘制的边框颜色', `
    <div id="red-border" style="border:2px solid red">四边可见</div>
    <div id="one-side-border" style="border:0 solid red;border-left-width:2px">只有左边可见</div>
  `, (qa, doc) => {
    for (const side of ['Top','Right','Bottom','Left']) {
      assert(`可见红边框/${side}:仍检测颜色`, qa.colorChecks.colored.some(c => c.target === '#red-border' && c.property === `border${side}Color`), qa.colorChecks);
    }
    assert('单边框:夹具只有左侧有宽度', parseFloat(doc.defaultView.getComputedStyle(doc.querySelector('#one-side-border')).borderLeftWidth) > 0
      && parseFloat(doc.defaultView.getComputedStyle(doc.querySelector('#one-side-border')).borderTopWidth) === 0);
    const sides = qa.colorChecks.colored.filter(c => c.target === '#one-side-border' && c.property.startsWith('border'));
    assert('单边框:只报告实际绘制的一边', sides.length === 1 && sides[0].property === 'borderLeftColor', sides);
    assert('可见边框:仍报告线稿颜色错误', qa.errors.some(e => e.type === 'wireframe-color'), qa.errors);
  });
  await withFrame('SVG 红色零维描边', `
    <svg width="200" height="120" viewBox="0 0 200 120" fill="none">
      <path id="red-path-horizontal" d="M10 20 H190" stroke="red" stroke-width="8"/>
      <path id="red-path-vertical" d="M20 40 V110" stroke="red" stroke-width="8"/>
      <line id="red-line-horizontal" x1="30" y1="60" x2="190" y2="60" stroke="red" stroke-width="8"/>
      <line id="red-line-vertical" x1="190" y1="80" x2="190" y2="110" stroke="red" stroke-width="8"/>
    </svg>
  `, (qa, doc) => {
    for (const [id, dimension] of [
      ['red-path-horizontal','height'], ['red-path-vertical','width'],
      ['red-line-horizontal','height'], ['red-line-vertical','width']
    ]) {
      assert(`${id}:几何维度确实为零`, doc.getElementById(id).getBoundingClientRect()[dimension] === 0);
      assert(`${id}:检测到描边颜色`, qa.colorChecks.colored.some(c => c.target === `#${id}` && c.property === 'stroke'), qa.colorChecks);
    }
    assert('SVG 红线:报告线稿颜色错误', qa.errors.some(e => e.type === 'wireframe-color'), qa.errors);
  });
  await withFrame('SVG 灰色描边对照', `
    <svg width="200" height="80" fill="none">
      <path d="M10 20 H190" stroke="#777" stroke-width="8"/>
      <line x1="20" y1="40" x2="20" y2="70" stroke="rgb(100,100,100)" stroke-width="8"/>
    </svg>
  `, qa => {
    assert('SVG 灰线:不误报彩色', !qa.colorChecks.colored.length && !qa.errors.some(e => e.type === 'wireframe-color'), qa);
  });
  for (const style of ['display:none','visibility:hidden','opacity:0']) {
    for (const ancestor of [false,true]) {
      const svg = `<svg width="200" height="60" ${ancestor ? '' : `style="${style}"`}>
        <path d="M10 20 H190" stroke="red" stroke-width="8"/>
        <line x1="20" y1="30" x2="20" y2="50" stroke="red" stroke-width="8"/>
        <rect x="40" y="30" width="20" height="20" fill="red"/>
      </svg>`;
      await withFrame(`隐藏 SVG/${ancestor ? '祖先' : '自身'}/${style}`, ancestor ? `<div style="${style}">${svg}</div>` : svg, qa => {
        assert('隐藏 SVG:不误报彩色', !qa.colorChecks.colored.length && !qa.errors.some(e => e.type === 'wireframe-color'), qa);
        assert('隐藏 SVG:不要求图像复核', !qa.colorChecks.needsVisualReview, qa.colorChecks);
      });
    }
  }
  await withFrame('SVG 不绘制的描边与定义', `
    <svg width="200" height="120" fill="none">
      <path d="M10 20 H190" stroke="red" stroke-width="0"/>
      <path d="M10 40 H190" stroke="red" stroke-width="8" stroke-opacity="0"/>
      <line x1="10" y1="60" x2="190" y2="60" stroke="none"/>
      <defs><path id="unused-definition" d="M10 80 H190" stroke="red" stroke-width="8"/></defs>
      <path d="M10 100 H190" stroke="gray" stroke-width="8"/>
    </svg>
  `, qa => {
    assert('SVG 非绘制内容:不误报彩色', !qa.colorChecks.colored.length && !qa.errors.some(e => e.type === 'wireframe-color'), qa);
  });
  await withFrame('复杂 SVG 复核', `
    <svg width="200" height="60">
      <defs><linearGradient id="paint"><stop stop-color="red"/><stop offset="1" stop-color="blue"/></linearGradient></defs>
      <rect width="200" height="60" fill="url(#paint)"/>
    </svg>
  `, qa => {
    assert('复杂 SVG:明确要求视觉复核', qa.colorChecks.needsVisualReview, qa.colorChecks);
    assert('复杂 SVG:返回视觉复核警告', qa.warnings.some(w => w.type === 'visual-review-required'), qa.warnings);
  });
  return {passed:results.filter(r => r.pass).length, failed:results.filter(r => !r.pass).length, results};
})
