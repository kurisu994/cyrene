# 本地离线运行时第三方依赖与许可证清单

所有静态运行时均保存在本地 `_vendor/` 目录，由同源回环服务提供，无需访问公网 CDN。

| 文件 | 包与版本 | 许可证 | 来源 URL |
| --- | --- | --- | --- |
| `tailwindcss.js` | `@tailwindcss/browser@4.3.5` | MIT | `https://unpkg.com/@tailwindcss/browser@4.3.5/dist/index.global.js` |
| `lucide.min.js` | `lucide@1.87.0` | ISC | `https://unpkg.com/lucide@1.87.0/dist/umd/lucide.min.js` |
| `chart.umd.min.js` | `chart.js@4.6.2` | MIT | `https://unpkg.com/chart.js@4.6.2/dist/chart.umd.min.js` |
| `artifact-sdk.js` | `ui-prototype` 内置零依赖 SDK | 本仓库自研 | `assets/vendor/artifact-sdk.js` |
