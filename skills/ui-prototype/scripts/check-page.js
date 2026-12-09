(function checkPage(doc = document) {
  // 在当前页面或同源测试 iframe 上执行；只读 DOM，不点击控件或修改用户状态。
  const win = doc.defaultView;
  const errors = [], warnings = [];
  const styleCache = new WeakMap();
  const computed = el => {
    let style = styleCache.get(el);
    if (!style) { style = win.getComputedStyle(el); styleCache.set(el, style); }
    return style;
  };
  const add = (list, type, target, detail, dimensions = {}) => {
    if (list.length < 30) list.push({type, target, detail, ...dimensions});
  };
  const label = el => el.id ? `#${el.id}` : `${el.tagName.toLowerCase()}${el.classList.length ? '.' + [...el.classList].slice(0, 2).join('.') : ''}`;
  const isSvg = el => el.namespaceURI === 'http://www.w3.org/2000/svg';
  const visible = el => {
    const s = computed(el), r = el.getBoundingClientRect();
    if (['hidden','collapse'].includes(s.visibility)) return false;
    // 只检查当前文档的祖先；离屏测试 iframe 自身透明不影响其文档内的检查。
    for (let parent = el; parent; parent = parent.parentElement) {
      const style = computed(parent);
      if (style.display === 'none' || Number(style.opacity) === 0 || style.contentVisibility === 'hidden') return false;
    }
    if (isSvg(el) && el.closest('defs,clipPath,mask,pattern,marker,symbol')) return false;
    if (r.width > 0 && r.height > 0) return true;
    // SVG 包围盒不包含描边；水平/垂直线的几何高度/宽度为零仍然可见。
    return isSvg(el) && el.matches('path,line') && (r.width > 0 || r.height > 0)
      && s.stroke !== 'none' && parseFloat(s.strokeWidth) > 0 && Number(s.strokeOpacity) > 0;
  };
  // 名称隐藏规则不同于视觉规则：透明或仅供屏幕阅读器的文字仍可命名。
  const nameHidden = el => {
    if (['hidden','collapse'].includes(computed(el).visibility)) return true;
    for (let parent = el; parent; parent = parent.parentElement) {
      const s = computed(parent);
      if (parent.getAttribute('aria-hidden') === 'true' || parent.hasAttribute('inert')
        || s.display === 'none' || s.contentVisibility === 'hidden') return true;
    }
    return false;
  };
  // 读取常见文本替代，不把装饰、脚本或标签内控件的值冒充名称。
  const nameContent = (el, includeHidden = false) => {
    const read = node => {
      if (node.nodeType === win.Node.TEXT_NODE) return includeHidden || !nameHidden(node.parentElement) ? node.textContent : '';
      if (node.nodeType !== win.Node.ELEMENT_NODE || node.matches('script,style,template')
        || (node !== el && node.matches('input,select,textarea,button'))) return '';
      if (!includeHidden) {
        const ns = computed(node);
        // 这些隐藏方式不可被后代恢复，整棵子树直接跳过；visibility:hidden 仍需继续遍历后代。
        if (node.getAttribute('aria-hidden') === 'true' || node.hasAttribute('inert')
          || ns.display === 'none' || ns.contentVisibility === 'hidden') return '';
      }
      if (includeHidden || !nameHidden(node)) {
        const aria = (node.getAttribute('aria-label') || '').trim();
        if (aria) return aria;
        if (node.matches('img')) return node.getAttribute('alt') ?? node.getAttribute('title') ?? '';
      }
      return [...node.childNodes].map(read).join(' ');
    };
    return read(el).trim();
  };
  const named = el => {
    const references = (el.getAttribute('aria-labelledby') || '').split(/\s+/).map(id => doc.getElementById(id)).filter(Boolean);
    // 显式引用隐藏标签时可使用其隐藏内容；可见标签中的隐藏装饰仍应排除。
    if (references.some(ref => nameContent(ref, nameHidden(ref)))) return true;
    if ((el.getAttribute('aria-label') || '').trim() || [...(el.labels || [])].some(l => nameContent(l))) return true;
    if (el.tagName === 'INPUT') {
      if (el.type === 'image' && (el.getAttribute('alt') || '').trim()) return true;
      if (['button','submit','reset'].includes(el.type) && el.value.trim()) return true;
      // 未指定 value 的提交/重置按钮有浏览器默认名称；显式空值不能这样豁免。
      if (['submit','reset'].includes(el.type) && !el.hasAttribute('value')) return true;
    }
    return Boolean(((el.tagName === 'BUTTON' || el.tagName === 'A' || el.getAttribute('role') === 'button') && nameContent(el))
      || (el.getAttribute('title') || '').trim());
  };
  if (doc.documentElement.scrollWidth > win.innerWidth + 1) {
    add(errors, 'page-overflow', 'html', `${doc.documentElement.scrollWidth}px > ${win.innerWidth}px`);
  }
  // 检查 html/body 自身是否用 overflow:hidden/clip 掩盖溢出。
  for (const rootEl of [doc.documentElement, doc.body].filter(Boolean)) {
    if (rootEl.hasAttribute('data-qa-allow-clip')) continue;
    const rs = computed(rootEl);
    for (const [axis, overflow, scrollSize, clientSize] of [
      ['x', rs.overflowX, rootEl.scrollWidth, rootEl.clientWidth],
      ['y', rs.overflowY, rootEl.scrollHeight, rootEl.clientHeight]
    ]) {
      if (!['hidden','clip'].includes(overflow) || scrollSize <= clientSize + 1) continue;
      add(warnings, 'clipped-content', label(rootEl), `${axis} 轴：${scrollSize}px 内容被裁到 ${clientSize}px`, {axis, scrollSize, clientSize});
    }
  }
  for (const el of doc.querySelectorAll('body *')) {
    if (!visible(el)) continue;
    const s = computed(el);
    // 豁免仅作用于声明元素和实际省略的轴，不掩盖后代或另一方向的裁切。
    if (el.hasAttribute('data-qa-allow-clip')) continue;
    const inlineAxis = s.writingMode.startsWith('vertical') || s.writingMode.startsWith('sideways') ? 'y' : 'x';
    const hasText = Boolean(el.textContent.trim());
    const ellipsis = hasText && s.textOverflow === 'ellipsis' && ['nowrap','pre'].includes(s.whiteSpace);
    const clampLines = parseInt(s.webkitLineClamp, 10);
    // Chromium 会把启用 clamp 的旧式 box 计算成 flow-root/inline-block；只在块轴尺寸
    // 符合指定行数时接受这些别名，避免仅声明 clamp、实际未生效的普通块被豁免。
    const clampSize = parseFloat(s.lineHeight) * clampLines + (inlineAxis === 'x'
      ? parseFloat(s.paddingTop) + parseFloat(s.paddingBottom)
      : parseFloat(s.paddingLeft) + parseFloat(s.paddingRight));
    const blockSize = inlineAxis === 'x' ? el.clientHeight : el.clientWidth;
    const clampDisplay = ['-webkit-box','-webkit-inline-box'].includes(s.display)
      || (['flow-root','inline-block'].includes(s.display) && Math.abs(blockSize - clampSize) <= 1);
    const declaresClamp = hasText && clampLines > 0 && s.webkitBoxOrient === 'vertical';
    const lineClamp = declaresClamp && clampDisplay;
    // normal 行高不能可靠推算真实省略高度；不改 DOM 测量，也不把不确定性当缺陷。
    const reviewClamp = declaresClamp && ['flow-root','inline-block'].includes(s.display) && !Number.isFinite(clampSize);
    for (const [axis, overflow, scrollSize, clientSize] of [
      ['x', s.overflowX, el.scrollWidth, el.clientWidth],
      ['y', s.overflowY, el.scrollHeight, el.clientHeight]
    ]) {
      if (!['hidden','clip'].includes(overflow) || scrollSize <= clientSize + 1) continue;
      if ((ellipsis && axis === inlineAxis) || (lineClamp && axis !== inlineAxis)) continue;
      if (reviewClamp && axis !== inlineAxis) {
        add(warnings, 'clamp-review-required', label(el), '声明了多行省略，但 normal 行高下无法可靠判断；请截图确认，不直接认定为意外裁切。', {axis, scrollSize, clientSize});
        continue;
      }
      add(warnings, 'clipped-content', label(el), `${axis} 轴：${scrollSize}px 内容被裁到 ${clientSize}px`, {axis, scrollSize, clientSize});
    }
  }
  for (const el of doc.querySelectorAll('input:not([type="hidden"]), select, textarea, button, a[href], [role="button"]')) {
    if (nameHidden(el)) continue;
    if (!named(el)) {
      // 规范允许显式关联的隐藏原生标签，但浏览器实现有差异；不报缺名，也不假定通过。
      if ([...(el.labels || [])].some(l => nameHidden(l) && nameContent(l, true))) {
        add(warnings, 'accessible-name-review-required', label(el), '关联了隐藏的原生 label；请核对浏览器可访问性树是否实际提供名称。');
      } else {
        add(errors, 'missing-accessible-name', label(el), '需要可访问名称：标签、ARIA、按钮/链接内容或原生控件名称；复杂命名需另查浏览器可访问性树。');
      }
    }
  }
  const colorChecks = {mode: doc.documentElement.dataset.kind === 'wireframe' ? 'wireframe' : 'not-applicable', colored: [], needsVisualReview: false};
  if (colorChecks.mode === 'wireframe') {
    const canvas = doc.createElement('canvas'); canvas.width = canvas.height = 1;
    const ctx = canvas.getContext('2d', {willReadFrequently:true});
    const checkColor = (value, target, property) => {
      if (!value || !ctx || !win.CSS.supports('color', value)) return;
      ctx.clearRect(0, 0, 1, 1); ctx.fillStyle = value; ctx.fillRect(0, 0, 1, 1);
      const [r,g,b,a] = ctx.getImageData(0, 0, 1, 1).data;
      if (a > 0 && Math.max(r,g,b) - Math.min(r,g,b) > 16 && colorChecks.colored.length < 20) {
        colorChecks.colored.push({target, property, color:value});
      }
    };
    for (const el of doc.querySelectorAll('body, body *')) {
      if (!visible(el)) continue;
      // SVG 的引用、滤镜、遮罩及实际绘制范围无法靠样式颜色穷尽，统一要求截图复核。
      if (el.matches('img,canvas,video') || isSvg(el)) colorChecks.needsVisualReview = true;
      for (const pseudo of [null, '::before', '::after']) {
        const s = pseudo ? win.getComputedStyle(el, pseudo) : computed(el);
        if (pseudo && (['none','normal'].includes(s.content) || s.display === 'none'
          || ['hidden','collapse'].includes(s.visibility) || Number(s.opacity) === 0)) continue;
        const target = label(el) + (pseudo || '');
        for (const property of ['color','backgroundColor','borderTopColor','borderRightColor','borderBottomColor','borderLeftColor','fill','stroke']) {
          if (property.startsWith('border')) {
            const side = property.slice(0, -'Color'.length);
            // 元素与伪元素都只检查实际绘制的边，不能把闲置的颜色 token 判成彩色。
            if (!(parseFloat(s[`${side}Width`]) > 0) || ['none','hidden'].includes(s[`${side}Style`])) continue;
          }
          if (isSvg(el)) {
            // color 只是 currentColor 的来源，真正绘制使用计算后的 fill/stroke。
            if (property === 'color') continue;
            if (property === 'stroke' && (s.stroke === 'none' || parseFloat(s.strokeWidth) <= 0 || Number(s.strokeOpacity) === 0)) continue;
            if (property === 'fill' && (Number(s.fillOpacity) === 0 || !el.getBoundingClientRect().width || !el.getBoundingClientRect().height)) continue;
          }
          checkColor(s[property], target, property);
        }
        if (s.backgroundImage && s.backgroundImage !== 'none') {
          // 处理常见计算后颜色函数，同时明确图像、复杂渐变不属于自动检查的完整覆盖范围。
          const colors = s.backgroundImage.match(/(?:rgba?|hsla?|oklch|oklab|lab|lch|color)\([^()]*\)/g) || [];
          for (const color of colors) checkColor(color, target, 'backgroundImage');
          colorChecks.needsVisualReview = true;
        }
        for (const property of ['boxShadow','textShadow']) if (s[property] && s[property] !== 'none') {
          colorChecks.needsVisualReview = true;
          for (const color of s[property].match(/(?:rgba?|hsla?|oklch|oklab|lab|lch|color)\([^()]*\)/g) || []) checkColor(color, target, property);
        }
      }
    }
    if (colorChecks.colored.length) add(errors, 'wireframe-color', 'document', `检测到 ${colorChecks.colored.length} 处非中性色，详见 colorChecks`);
    if (colorChecks.needsVisualReview) add(warnings, 'visual-review-required', 'document', '含图像、SVG、渐变或阴影；必须截图检查，不以颜色扫描代替设计验收。');
  }
  return {
    title:doc.title,
    viewport:{width:win.innerWidth,height:win.innerHeight},
    metrics:{scrollWidth:doc.documentElement.scrollWidth, controls:doc.querySelectorAll('input:not([type="hidden"]),select,textarea,button,a[href],[role="button"]').length},
    errors,warnings,colorChecks,
    scope:'仅覆盖布局、名称和辅助颜色检查；交互、内容正确性、焦点顺序及视觉效果需另行验证。'
  };
})
