# ENWAN WEDDING · 婚礼作品网站

## 本地免密演示

需要 Node.js 22+。无需配置 `.env`、管理密码或 Cookie 密钥。

```sh
npm ci
npm run demo
```

- 前台：http://127.0.0.1:3000/wedding/
- 后台：http://127.0.0.1:3000/wedding/admin.html

演示模式只绑定 IPv4 本地回环地址，拒绝非本地 Host 和常见代理转发头。请勿通过反向代理或隧道公开免密服务。演示数据写入 `demo-data/`，首次启动从原作品数据复制九个作品，复制已入库的61张线上细节图至独立的 `demo-data/uploads/`；保留 `data/works.json` 原始元数据。若之前已启动旧演示版本，请先备份演示数据，再将 `demo-data/` 改名后重新启动（旧演示编辑不会自动迁移）。Logo 编辑仍会修改当前工作副本的静态文件。演示模式不读取真实联系方式或发送企业微信通知。原始公开咨询二维码作为网站素材保留。

## 正式部署（必须认证）

复制 `.env.example` 为 `.env`，设置真实强密码和随机 Cookie 密钥，然后执行 `npm ci`、`npm start`。仓库中 `data/uploads/` 已包含61张线上实际选用的主图；未选用的上传残留不入库。原图未重新压缩，未提供单独缩略图时由后端回退读取主图。生产部署时禁止覆盖现有 `data/` 与 `.env`。正式模式不因免密演示的存在而跳过认证。

## 批量上传 GitHub

使用有写入权限且已经登录 GitHub 的本机或 Agent。解压后在本目录执行 `python3 push_github.py`（Windows 可使用 `py push_github.py`）。脚本默认目标为 `raynacocobobobo-arch/weddingpic` 的 `main`，采用一次普通 Git commit/push，保留原始图片字节，不强推，不包含真实环境变量或运行数据。需要 Git；如果使用 GitHub CLI，请先完成 `gh auth login` 和 `gh auth setup-git`。如果目标仓库已经存在业务文件，脚本会保留仓库中不在本次源码包里的文件，并在非快进冲突时停止。
