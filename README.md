<p align="center">
  <img src="static/logo.png" width="88" height="88" alt="ヨイツ図書館 Logo">
</p>

<h1 align="center">ヨイツ図書館</h1>
<p align="center">Yoitsu Library · 轻小说共享书单与阅读记录网站</p>

<p align="center">
  面向读书群与轻小说爱好者的共同荐书与个人书架站点。<br>
  汇集公共书架、主题推荐、历年榜单、私人书架管理与公开读者主页。
</p>

<p align="center">
  <a href="https://account.sharedbooklist.xyz/"><strong>在线访问（身份版）</strong></a> ·
  <a href="#核心功能">核心功能</a> ·
  <a href="#分支说明">分支说明</a> ·
  <a href="#本地运行">本地运行</a> ·
  <a href="#目录结构">目录结构</a> ·
  <a href="项目文档/README.md">维护文档</a>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Python-3.14-242424?style=flat-square&amp;labelColor=555555" alt="Python 3.14">
  <img src="https://img.shields.io/badge/Django-5.2-242424?style=flat-square&amp;labelColor=555555" alt="Django 5.2">
  <img src="https://img.shields.io/badge/SQLite-3.53-242424?style=flat-square&amp;labelColor=555555" alt="SQLite 3.53">
  <img src="https://img.shields.io/badge/Frontend-原生_ES_Modules-242424?style=flat-square&amp;labelColor=555555" alt="原生 ES Modules">
</p>

---

## 项目简介

ヨイツ図書館是一个以轻小说书目整理、共同推荐与个人阅读追踪为核心的轻量社区网站。站点采用纸墨风格的极简界面，服务端基于Django与SQLite构建，前端完全使用服务端模板、原生CSS与ES模块实现，不依赖重型前端框架，也不提供小说正文阅读或文件下载。

当前默认分支为身份版（`codex/identity-booklist`），对应线上主站 [account.sharedbooklist.xyz](https://account.sharedbooklist.xyz/)。访客无需登录即可自由浏览全部公开书单、历年榜单与公开读者主页；登录后可参与荐书互动、管理个人书架并接收站内互动提醒。

## 核心功能

| 模块 | 主要能力 |
| :--- | :--- |
| **公共书架与主题推荐** | 推荐、作品点赞与理由赞同独立统计，支持单期主题活动与往期归档快照；推荐理由支持剧透遮罩，在输入框键入斜杠加书名即可补全并引用站内作品。 |
| **历年榜单** | 收录这本轻小说真厉害历年文库、单行本与Web部门榜单，支持按年份、部门筛选以及查看作品历年荣誉记录。 |
| **我的书架** | 一键星标收藏站内作品，或登记尚未收录的私人条目；支持待读、在读、读完3种阅读状态筛选、平滑拖拽与键盘排序、移出二次确认，以及为私人条目上传自定义竖版封面（未上传时展示简约文库风默认封面）。 |
| **公开读者主页** | 提供个人主页公开与书架公开两级独立开关，默认均关闭；开启后他人点击推荐人昵称可浏览你的公开推荐与站内书架部分，私人登记条目与自定义封面始终仅本人可见，关闭公开时访客仅见主页已隐藏提示。 |
| **账户与消息** | 支持QQ邮箱验证码登录与旧账户平滑迁移绑定，提供个人主页（我的推荐、最近点赞、最近浏览与活动参与记录）以及点赞、理由赞同与共同推荐通知。 |
| **个性化阅读体验** | 支持明暗模式、5种柔和主题色、卡片与紧凑列表双视图、减少动效、隐藏推荐点赞数字以及详情页正文大小调节，同时适配桌面与移动端窄屏浏览。 |
| **后台管理与书目维护** | 后台 `/manage/` 覆盖书目核查、活动周期管理、重复来源核对、作品合并与撤销、活动总结长图导出、读者账号管理与完整操作审计。 |

## 分支说明

仓库同时维护3个相互隔离的分支，数据目录与部署实例均独立运行：

| 分支 | 定位 | 说明 |
| :--- | :--- | :--- |
| `codex/identity-booklist`（默认） | 身份版主站 | 当前主线与线上生产分支，包含账户登录、我的书架、公开读者主页、主题推荐与历年榜单等完整功能。 |
| `main` | 匿名版归档 | 早期无需注册、基于匿名Cookie参与的经典版本，保留独立维护与历史记录。 |
| `codex/course-project-upgrade` | 课设升级版 | 围绕软件工程课程设计扩展的独立分支，包含专项演示与实验功能。 |

## 本地运行

项目需要Python 3.14，且Python链接的SQLite版本不低于3.51.3，前端无需单独构建或启动开发服务。下面以Windows PowerShell为例：

```powershell
git clone https://github.com/SuzukiRenn/Yoitsu-Library.git
cd Yoitsu-Library
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --require-hashes -r requirements/parsing-win_amd64-cp314.lock

$env:BOOKLIST_ENV='development'
.\.venv\Scripts\python.exe -B manage.py migrate --noinput
.\.venv\Scripts\python.exe -B manage.py init_admin owner
.\.venv\Scripts\python.exe -B manage.py runserver 127.0.0.1:8877 --noreload
```

启动后即可在浏览器访问前台页面 `http://127.0.0.1:8877/` 与管理后台 `http://127.0.0.1:8877/manage/`。开发数据默认保存在 `.runtime/` 目录中，不会随源码分发。

### 合成演示环境

如果希望快速体验带示例书目与测试账号的本地预览，可运行内置演示启动器（首次初始化加 `--seed`，已有演示库后无需再加）：

```powershell
.\.venv\Scripts\python.exe -B scripts/run_identity_preview.py --seed --port 8877
```

演示环境仅监听本机回环地址，自动生成随机测试账号密码保存在 `.runtime/identity-preview/preview-credentials.json`（不纳入版本控制）。

## 目录结构

| 路径 | 用途 |
| :--- | :--- |
| [booklist/](booklist/) | 书目、推荐、点赞、活动、榜单、书架、读者主页、账户与管理后台等核心业务与测试。 |
| [config/](config/) | Django配置、路由、反向代理与服务入口。 |
| [templates/booklist/](templates/booklist/) | 页面与局部组件模板。 |
| [static/](static/) | 样式表、原生ES模块脚本与站点图标资源。 |
| [integrations/wenku8/](integrations/wenku8/) | 外部公开书目元数据解析、校验与来源适配。 |
| [scripts/](scripts/README.md) | 书目采集、人工审核、备份恢复、发布打包与前端单元测试脚本。 |
| [deploy/](deploy/) | Docker镜像定义、Compose配置、定时维护任务与生产部署脚本。 |
| [requirements/](requirements/) | 按平台锁定版本与哈希校验的Python依赖清单。 |
| [tools/wenku8-directory-extension/](tools/wenku8-directory-extension/README.md) | 书目目录辅助浏览器扩展。 |
| [项目文档/](项目文档/README.md) | 功能指南、运维手册与历次版本记录索引。 |

## 开发验证

运行后端与前端回归测试需要本机安装Python 3.14与Node.js：

```powershell
$env:BOOKLIST_ENV='test'
$env:BOOKLIST_DATA_DIR=Join-Path (Get-Location) '.runtime/local-tests'
.\.venv\Scripts\python.exe -B manage.py makemigrations --check --dry-run
.\.venv\Scripts\python.exe -B manage.py test booklist.tests.test_favorites booklist.tests.test_accounts booklist.tests.test_launch_information --noinput

# 运行全部前端 ES 模块单元测试
Get-ChildItem scripts\test_*.mjs | ForEach-Object { node $_.FullName }
```

运行产生的数据目录（`.runtime/`、`backups/`）、凭据文件、线上数据库与本地封面缓存均不提交到仓库。
