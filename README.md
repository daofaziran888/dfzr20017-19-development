# 非遗文化传承保护平台

非遗传承人、保护单位和专家协作管理非遗项目申报、传承人认定、技艺记录、文化活动组织和濒危等级评估，确保每项非遗技艺得到系统性记录与活态传承。

界面使用 Vue 3 + Vite + TypeScript，服务使用 FastAPI（Python）。
两边各自独立启动，前端 dev server 已关掉自动打开页面，启动后按终端打印的地址手工打开。

## 目录结构

```text
.
├── frontend/                 Vue 3 + Vite + TypeScript 前端
│   ├── src/views/WorkbenchView.vue|tsx  全部模块共享工作台
│   ├── src/data/modules.ts              18个业务模块配置
│   ├── src/api/              统一请求封装
│   └── vite.config.ts        dev server 配置（open: false）
├── backend/                  FastAPI（Python） 后端
│   ├── app/routers/resource.py  通用查询/导出/登记/动作接口
│   ├── app/services/<key>.py    每个模块独立领域逻辑
│   ├── app/services/base.py     共享服务骨架
│   └── app/store.py          内存数据仓库与示例数据
├── .gitignore
└── docker-compose.yml
```

## 启动

### 后端

```bash
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
./run.sh
```

健康检查：`curl http://127.0.0.1:8000/api/health`

### 前端

```bash
cd frontend
npm ci
npm run dev
```

前端默认监听 `http://127.0.0.1:5173/`，dev server 不会自动打开浏览器，
需要自己访问。`/api` 由 vite 代理到后端 `http://127.0.0.1:8000`。

## 业务模块

| 模块 | 目录 | 业务对象 | 主要字段 |
| --- | --- | --- | --- |
| 非遗项目 | `heritage_item` | 项目档案 | 项目名称、所属类别、申报地区 |
| 传承人名录 | `inheritor` | 传承人 | 姓名、代表技艺、传承谱系 |
| 技艺实录 | `skill_record` | 记录影像 | 关联项目、记录日期、记录形式 |
| 传习所 | `workshop` | 传习场所 | 场所名称、依托单位、学员容量 |
| 授徒记录 | `training` | 授徒台账 | 师傅姓名、徒弟姓名、传授技艺 |
| 展演活动 | `exhibition` | 活动方案 | 活动名称、展演形式、举办时间 |
| 田野调查 | `survey` | 调查报告 | 调查地点、调查对象、发现内容 |
| 濒危评估 | `endangerment` | 评估档案 | 评估项目、濒危等级、评估依据 |
| 专项经费 | `funding` | 经费拨付 | 拨款项目、拨付金额、用途说明 |
| 专家评审 | `audit` | 评审意见 | 评审项目、评审专家、评审结论 |
| 文献档案 | `documentation` | 文献条目 | 文献标题、文献类型、索引编号 |
| 修复保护 | `restoration` | 修复记录 | 修复对象、病害描述、修复方案 |
| 文创开发 | `product_dev` | 产品档案 | 产品名称、融入技艺、设计稿号 |
| 民俗节庆 | `festival` | 节庆安排 | 节庆名称、举办地点、时间安排 |
| 数字档案 | `digital_archive` | 数字化 | 源文件、格式转换、分辨率、交付状态、交付回执 |
| 合作交流 | `cooperation` | 合作协议 | 合作方、合作内容、签署日期 |
| 知识产权 | `rights` | 产权登记 | 权利类型、登记号、权利人 |
| 年度报告 | `annual_report` | 年报档案 | 报告年度、完成事项、资金使用 |

## 数字化交付回执

数字档案不再是一次性登记表单，而是一条可持久化续做的办理线：

- 登记数字化时生成稳定的「办理标识」（如 `DIGI-0004`），浏览器刷新或服务重启后
  仍可按此标识继续办理、查回交付状态。
- `续做` 只生成半成品；`交付` 前分别核对 **底本身份**（文献标题 + 索引编号 + 生效版本）、
  **目标格式**、**分辨率**，三项全部通过才签发交付回执。半成品和待复核产物永远不会
  被当作已交付结果。
- 同一（办理标识 + 底本身份 + 目标格式 + 分辨率）只签发一份回执；重复续做、响应丢失后
  重试都拿回原答复（`replayed=true`）。
- 答复台账按「办理标识 + 请求标识」持久保存，服务重启后仍可查回。
- 撤回底本只停办新交付：处理中的产物转为待复核，已交付版本和回执原样保留；
  复核后可以恢复底本。
- 文献档案编目时消费回执：只有验证通过、已批准交付、版本一致的产物才替换原副本，
  处理中或未批准的回执不会被采用。

相关接口（均以办理标识为入口）：

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| GET | `/api/digital/jobs` | 列出全部办理及交付状态 |
| GET | `/api/digital/jobs/{key}` | 按办理标识查回状态 |
| POST | `/api/digital/jobs/{key}/prepare` | 续做，生成半成品 |
| POST | `/api/digital/jobs/{key}/deliver` | 核对并交付签发回执 |
| POST | `/api/digital/jobs/{key}/withdraw` | 暂时撤回底本 |
| POST | `/api/digital/jobs/{key}/restore` | 复核后恢复底本 |
| GET | `/api/digital/jobs/{key}/answers/{request_id}` | 按原请求标识查回答复 |
| GET | `/api/digital/jobs/{key}/receipts` | 查该办理的全部回执 |
| GET | `/api/digital/receipts` | 查全部已签发回执 |

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 各模块的校验和状态流转位于对应的服务文件中。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。
