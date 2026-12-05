# 前端第三方静态资源（vendored）

这些文件**随镜像分发**，不从 CDN 加载。原因：离线部署必须可用，且不应让浏览器把请求发往第三方。

| 文件 | 版本 | 来源 | SHA-256 |
|------|------|------|---------|
| `htmx-2.0.4.min.js` | 2.0.4 | https://unpkg.com/htmx.org@2.0.4/dist/htmx.min.js | `e209dda5c8235479f3166defc7750e1dbcd5a5c1808b7792fc2e6733768fb447` |
| `alpine-3.14.8.min.js` | 3.14.8 | https://unpkg.com/alpinejs@3.14.8/dist/cdn.min.js | `b600e363d99d95444db54acbfb2deffec9ae792aa99a09229bcda078e5b55643` |

合计约 93 KB（未压缩），gzip 后约 33 KB。

## 用途分工

- **HTMX**：局部替换（取代 `<meta http-equiv="refresh">` 整页刷新）与表单提交。
- **Alpine.js**：轻量客户端交互态（下拉、抽屉、多选、密度切换），不引入构建链。

`htmx-ext-sse` 曾经在这里，但从未被 `base.html` 引用：实时通道是
`app/api/realtime.py` 自己的 WebSocket（协议见 `docs/REALTIME_API.md`），
R102 把它删掉了，免得下一个读这份清单的人以为 SSE 是第二条通道。

## 升级方式

```powershell
$dst = 'app/web/static/vendor'
curl.exe -sS -L -o "$dst/htmx-<新版本>.min.js" "https://unpkg.com/htmx.org@<新版本>/dist/htmx.min.js"
Get-FileHash "$dst/htmx-<新版本>.min.js" -Algorithm SHA256
```

升级后需：更新本表的版本与校验和、更新 `base.html` 的引用文件名、删除旧文件、跑一遍全量测试。
文件名带版本号是为了让浏览器缓存自然失效，因此**不要**改成不带版本号的名字。