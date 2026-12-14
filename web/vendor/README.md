# vendor 第三方渲染库

为了保持「零构建 + 本机离线运行」，KaTeX 与 highlight.js 直接 vendor 到
`web/vendor/`，随静态资源一起由 `mini-agent-web` 托管，不依赖 CDN。
返回 [web 概览](../README.md)。

- `katex/`：KaTeX 0.16.11（`katex.min.js`、`katex.min.css` 与 `fonts/` 的 woff2
  字体），许可证见 `katex/LICENSE`。
- `highlight/`：highlight.js 11.10.0 浏览器构建（`highlight.min.js`，含常用语言），
  许可证见 `highlight/LICENSE`。

二者以普通 `<script>` 在 ESM 入口前加载，向 `window.katex` / `window.hljs` 挂载；
`js/chat/markdown.js` 在渲染时读取这两个全局对象，库缺失（如单元测试环境）时自动
降级为纯文本。升级时替换对应文件即可，无需改渲染代码。
