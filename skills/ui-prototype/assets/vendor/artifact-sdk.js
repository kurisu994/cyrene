/**
 * ui-prototype 本地作品运行时 SDK（零依赖）
 * 提供：
 * 1. window.ArtifactStorage —— 按项目与版本族隔离的 localStorage 持久化助手
 * 2. window.ArtifactControls —— 供工作台外壳扫描与实时调节的 CSS 变量调参协议
 */
(function initArtifactSdk(global) {
  'use strict';

  /** 从当前路径与根属性推算作品持久化命名空间，使同组版本与同流多页共享演示状态。 */
  function resolveNamespace() {
    const docEl = global.document && global.document.documentElement;
    const explicitGroup = docEl && docEl.dataset && docEl.dataset.group ? docEl.dataset.group.trim() : '';
    let project = 'standalone';
    let slug = explicitGroup;
    try {
      const path = global.location && global.location.pathname ? global.location.pathname : '';
      const match = path.match(/\/projects\/([^/]+)\/([^/]+)\.html$/i);
      if (match) {
        project = decodeURIComponent(match[1]);
        if (!slug) {
          const stem = decodeURIComponent(match[2]);
          const ver = stem.match(/^(?:\d{8}-)?(.+?)-[vV]\d+$/);
          slug = ver ? ver[1] : stem;
        }
      }
    } catch {
      /* URL 解码失败时回退独立命名空间。 */
    }
    if (!slug) {
      const title = (global.document && global.document.title ? global.document.title : 'page').trim();
      slug = title.slice(0, 40) || 'page';
    }
    return `ui-prototype:state:${project}:${slug}`;
  }

  /** 安全访问 localStorage，不可用时优雅退化为当前页内存存储。 */
  function createStorage() {
    const namespace = resolveNamespace();
    const prefix = `${namespace}:`;
    const memory = new Map();
    const listeners = new Set();
    let hasWebStorage = false;
    try {
      const probe = `${prefix}__probe__`;
      global.localStorage.setItem(probe, '1');
      global.localStorage.removeItem(probe);
      hasWebStorage = true;
    } catch {
      hasWebStorage = false;
    }

    function notify(key, value) {
      listeners.forEach(fn => {
        try { fn(key, value); } catch { /* 单个订阅回调异常不影响其余监听。 */ }
      });
    }

    function get(key, fallback = null) {
      const fullKey = prefix + String(key);
      try {
        const raw = hasWebStorage ? global.localStorage.getItem(fullKey) : memory.get(fullKey);
        if (raw === null || raw === undefined) return fallback;
        return JSON.parse(raw);
      } catch {
        return fallback;
      }
    }

    function set(key, value) {
      const fullKey = prefix + String(key);
      const serialized = JSON.stringify(value);
      try {
        if (hasWebStorage) global.localStorage.setItem(fullKey, serialized);
        else memory.set(fullKey, serialized);
      } catch {
        memory.set(fullKey, serialized);
      }
      notify(String(key), value);
      return value;
    }

    function remove(key) {
      const fullKey = prefix + String(key);
      try {
        if (hasWebStorage) global.localStorage.removeItem(fullKey);
      } catch {
        /* 忽略受限存储异常。 */
      }
      memory.delete(fullKey);
      notify(String(key), undefined);
    }

    function clear() {
      if (hasWebStorage) {
        try {
          const toDelete = [];
          for (let i = 0; i < global.localStorage.length; i += 1) {
            const k = global.localStorage.key(i);
            if (k && k.startsWith(prefix)) toDelete.push(k);
          }
          toDelete.forEach(k => global.localStorage.removeItem(k));
        } catch {
          /* 忽略清理异常。 */
        }
      }
      memory.clear();
      notify('*', undefined);
    }

    function all() {
      const result = {};
      if (hasWebStorage) {
        try {
          for (let i = 0; i < global.localStorage.length; i += 1) {
            const k = global.localStorage.key(i);
            if (k && k.startsWith(prefix)) {
              const shortKey = k.slice(prefix.length);
              try { result[shortKey] = JSON.parse(global.localStorage.getItem(k)); } catch { /* 跳过坏值 */ }
            }
          }
        } catch {
          /* 回退内存副本。 */
        }
      } else {
        memory.forEach((raw, k) => {
          if (k.startsWith(prefix)) {
            try { result[k.slice(prefix.length)] = JSON.parse(raw); } catch { /* 跳过坏值 */ }
          }
        });
      }
      return result;
    }

    function subscribe(fn) {
      if (typeof fn !== 'function') return () => {};
      listeners.add(fn);
      return () => listeners.delete(fn);
    }

    if (hasWebStorage && global.addEventListener) {
      global.addEventListener('storage', event => {
        if (!event.key || !event.key.startsWith(prefix)) return;
        const shortKey = event.key.slice(prefix.length);
        let parsed;
        try { parsed = event.newValue === null ? undefined : JSON.parse(event.newValue); } catch { parsed = undefined; }
        notify(shortKey, parsed);
      });
    }

    return { namespace, persistent: hasWebStorage, get, set, remove, clear, all, subscribe };
  }

  /** 将任意合法 CSS 颜色转为 #rrggbb 供原生 color input 使用。 */
  function normalizeHexColor(doc, raw) {
    if (!raw) return null;
    const trimmed = String(raw).trim();
    if (/^#[0-9a-f]{6}$/i.test(trimmed)) return trimmed.toLowerCase();
    if (/^#[0-9a-f]{3}$/i.test(trimmed)) {
      return '#' + trimmed.slice(1).split('').map(c => c + c).join('').toLowerCase();
    }
    try {
      const canvas = doc.createElement('canvas');
      canvas.width = canvas.height = 1;
      const ctx = canvas.getContext('2d');
      if (!ctx) return null;
      ctx.fillStyle = '#010203';
      ctx.fillStyle = trimmed;
      if (ctx.fillStyle === '#010203' && trimmed !== '#010203' && trimmed !== 'rgb(1, 2, 3)') return null;
      ctx.fillRect(0, 0, 1, 1);
      const [r, g, b, a] = ctx.getImageData(0, 0, 1, 1).data;
      if (a === 0) return null;
      return '#' + [r, g, b].map(n => n.toString(16).padStart(2, '0')).join('');
    } catch {
      return null;
    }
  }

  /** 扫描文档 :root CSS 变量，结合显式声明生成调参清单。 */
  function createControls() {
    let explicitDefs = [];
    const appliedVars = new Set();

    function define(defs) {
      if (Array.isArray(defs)) {
        explicitDefs = defs.filter(item => item && typeof item.name === 'string' && /^--[A-Za-z0-9_-]+$/.test(item.name));
      }
    }

    function inspect(doc = global.document) {
      const byName = new Map();
      const computed = doc && doc.defaultView ? doc.defaultView.getComputedStyle(doc.documentElement) : null;

      for (const item of explicitDefs) {
        const current = computed ? computed.getPropertyValue(item.name).trim() : '';
        byName.set(item.name, {
          name: item.name,
          label: item.label || item.name,
          type: item.type || 'text',
          value: current || item.value || '',
          hex: item.type === 'color' ? normalizeHexColor(doc, current || item.value) : null,
          min: item.min,
          max: item.max,
          step: item.step,
          unit: item.unit || '',
          options: Array.isArray(item.options) ? item.options : null,
        });
      }

      if (doc) {
        const styles = [...doc.querySelectorAll('style')].map(el => el.textContent || '').join('\n');
        const rootBlocks = styles.match(/:root\s*\{[^}]*\}/g) || [];
        const declRegex = /(--[A-Za-z0-9_-]+)\s*:\s*([^;{}]+);/g;
        for (const block of rootBlocks) {
          let match;
          while ((match = declRegex.exec(block)) !== null) {
            const name = match[1].trim();
            const rawVal = match[2].trim();
            if (byName.has(name)) continue;
            const liveVal = computed ? computed.getPropertyValue(name).trim() || rawVal : rawVal;
            const hex = normalizeHexColor(doc, liveVal);
            if (hex) {
              byName.set(name, { name, label: name, type: 'color', value: liveVal, hex, unit: '' });
              continue;
            }
            const numMatch = liveVal.match(/^(-?\d+(?:\.\d+)?)(px|rem|em|%)$/);
            if (numMatch) {
              const num = parseFloat(numMatch[1]);
              const unit = numMatch[2];
              const max = unit === 'rem' || unit === 'em' ? Math.max(4, Math.ceil(num * 3)) : Math.max(32, Math.ceil(num * 3));
              byName.set(name, {
                name,
                label: name,
                type: 'range',
                value: liveVal,
                min: 0,
                max,
                step: unit === 'rem' || unit === 'em' ? 0.125 : 1,
                unit,
              });
            }
          }
        }
      }
      return [...byName.values()];
    }

    function apply(tokens, doc = global.document) {
      if (!doc || !tokens || typeof tokens !== 'object') return;
      for (const [name, value] of Object.entries(tokens)) {
        if (!/^--[A-Za-z0-9_-]+$/.test(name)) continue;
        doc.documentElement.style.setProperty(name, String(value));
        appliedVars.add(name);
      }
    }

    function reset(doc = global.document) {
      if (!doc) return;
      appliedVars.forEach(name => doc.documentElement.style.removeProperty(name));
      appliedVars.clear();
    }

    return { define, inspect, apply, reset };
  }

  const storage = createStorage();
  const controls = createControls();

  global.ArtifactStorage = storage;
  global.ArtifactControls = controls;

  // 响应工作台外壳发出的同源重置与调参消息。
  if (global.addEventListener) {
    global.addEventListener('message', event => {
      if (global.location && event.origin !== global.location.origin) return;
      const data = event.data;
      if (!data || typeof data !== 'object') return;
      if (data.type === 'ui-prototype:reset-storage') {
        storage.clear();
        if (global.location) global.location.reload();
      } else if (data.type === 'ui-prototype:apply-tokens' && data.tokens) {
        controls.apply(data.tokens, global.document);
      } else if (data.type === 'ui-prototype:reset-tokens') {
        controls.reset(global.document);
      }
    });
  }
})(typeof window !== 'undefined' ? window : globalThis);
