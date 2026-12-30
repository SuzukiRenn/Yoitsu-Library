# Chrome Novelia 文库目录助手

本扩展包含两种模式，仅在用户自己打开的 `https://n.novelia.cc/` 标签页中读取公开书目元数据，绝不采集小说正文、卷章节内容、Cookie、密码或账号信息，也不向外部服务器上传数据。

## 模式一：抓目录（列表页）

在 `https://n.novelia.cc/wenku` 列表页（建议先选好分级，如轻小说）按设定间隔点击下一页翻页，支持固定页数（1至20页）或勾选连续抓取（直到末页或手动/自动暂停），间隔5至300秒，导出作品编号、链接、列表书名与封面链接（`novelia-wenku-directory-*.json`）。

## 模式二：抓详情（完整书目资料）

切换到弹窗中的「2. 抓详情」，点击「导入待抓清单 JSON」（支持 `scripts/prepare_novelia_queue.py` 筛出的待抓清单，也兼容本扩展导出的目录 JSON）。在 `https://n.novelia.cc/` 标签页中点击「开始抓本批」，支持按批抓取（1至50本）或勾选连续抓取（直到清单结束或手动/自动暂停），间隔5至300秒，提取中文书名、日文原名、作者、画师、出版社与文库、标签、中文简介、最新出版日期与封面链接，并支持断点续抓和随时导出 `novelia-wenku-details-*.json`。

## 安装与更新

在 Chrome 地址栏输入 `chrome://extensions/`，开启右上角开发者模式，选择「加载已解压的扩展程序」指向 `tools/novelia-directory-extension`。更新代码后，在同一页面点击本扩展卡片的刷新按钮即可生效。

## 验证

```powershell
node --test tools/novelia-directory-extension/tests.mjs
```
