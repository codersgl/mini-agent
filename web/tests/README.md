# tests 测试

`node:test` 单元测试，零第三方运行时依赖（仅 ESLint 作为开发依赖）。
返回 [web 概览](../README.md)。

| 文件 | 覆盖 |
| --- | --- |
| `markdown.test.js` | Markdown 渲染器 |
| `attachments.test.js` | 图片附件工具（类型校验、data URL、请求负载） |
| `sendMode.test.js` | 发送快捷键判定（Enter / ⌘·Ctrl+Enter） |
| `sessionSearch.test.js` | 侧栏会话搜索的标题 / 会话 ID 匹配 |
| `slash.test.js` | 斜杠命令解析 |
| `mention.test.js` | `@` 文件提及的解析与回填 |
| `themeMode.test.js` | 主题模式归一化与实际主题解析 |
| `tools.test.js` | 工具调用摘要 |
| `utils.test.js` | 纯函数工具 |
| `viewState.test.js` | 切换会话时视图/输入区状态推导 |
| `modal.test.js` | 弹窗 Tab 焦点循环（`trapTabKey`） |

## 运行

```bash
cd web
npm install     # 安装 ESLint（仅开发用）
npm test        # node:test
npm run lint    # ESLint flat config
```

## 开发约定

- 新增模块使用相对路径 import。
- 保持 `index.html` 中 CSS 的加载顺序。
