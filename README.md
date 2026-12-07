# 古树名木保护管理系统

古树保护工程师、巡护技师和养护专员共同管理古树名木保护信息，记录生长监测数据，制定养护方案后按规程编制保护档案。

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
| 古树登记 | `tree_register` | 古树档案 | 古树编号、树种名称、树龄估算 |
| 生长监测 | `growth_monitor` | 监测记录 | 监测编号、古树编号、新梢长度 |
| 土壤检测 | `soil_test` | 检测记录 | 检测编号、古树编号、有机质含量 |
| 养护方案 | `conserve_plan` | 养护方案 | 方案编号、古树编号、养护类型 |
| 病虫害防治 | `pest_control` | 防治记录 | 防治编号、古树编号、害虫种类 |
| 空洞探测 | `cavity_detect` | 探测记录 | 探测编号、古树编号、探测方法 |
| 修剪记录 | `pruning_record` | 修剪记录 | 修剪编号、古树编号、修剪部位 |
| 支撑加固 | `support_install` | 加固记录 | 加固编号、古树编号、支撑类型 |
| 根系保护 | `root_protect` | 保护记录 | 记录编号、古树编号、根系裸露 |
| 树干测量 | `trunk_measure` | 测量记录 | 测量编号、古树编号、胸径CM |
| 叶片分析 | `leaf_analysis` | 分析记录 | 分析编号、古树编号、叶片含氮 |
| 灌溉记录 | `irrigation_log` | 灌溉记录 | 灌溉编号、古树编号、灌溉方式 |
| 铭牌管理 | `heritage_sign` | 铭牌档案 | 铭牌编号、古树编号、铭牌材质 |
| 光照条件 | `light_condition` | 光照记录 | 记录编号、古树编号、光照强度 |
| 风险评估 | `risk_assess` | 评估记录 | 评估编号、古树编号、倒伏风险 |
| 施肥方案 | `fertilizer_plan` | 施肥记录 | 施肥编号、古树编号、肥料类型 |
| 周边环境 | `surround_env` | 环境记录 | 记录编号、古树编号、硬化面积 |
| 繁殖培育 | `propagation` | 繁殖记录 | 繁殖编号、母树编号、繁殖方式 |
| 苗批台账 | `nursery_batch` | 苗批 | 苗批编号、苗批数量、已出圃数量、可授权数量 |
| 领苗授权 | `seedling_authorization` | 领苗授权单 | 授权单号、苗批编号、接收片区、有效数量 |
| 领苗流水 | `pickup_record` | 领苗记录 | 领苗流水号、授权单号、领取数量、幂等键 |
| 应急救护 | `emergency_rescue` | 救护记录 | 救护编号、古树编号、受灾类型 |
| 保护档案 | `archive_report` | 档案记录 | 档案编号、古树编号、档案类型 |

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 各模块的校验和状态流转位于对应的服务文件中。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。

## 跨培育地点的领苗授权

繁殖苗圃按 **苗批** 签发 **领苗授权单**，一份授权只对应苗批、接收片区和有效数量；
养护方案凭授权单在 `seedling_authorization` 上执行「开工领用」，每次实际领苗都写一条
`pickup_record` 流水，装车回执由现场岗补登。

关键规则都在 `backend/app/services/seedling.py`：

- **授权范围**：授权单限定接收片区和方案，东坡的授权单不能给西坡领苗；同一授权号不能领两次。
- **实领唯一**：实领数量以领苗流水为准，重复办理凭幂等键/回执号命中最初流水，不会重复累计。
- **收回不释放已出圃**：收回授权只释放未领用的有效份额，已签装车的株数仍只归原接收方。
- **台账只做视图**：苗批可授权数量从授权单和流水实时核算，不依赖台账汇入结果；
  台账汇入失败时现场岗通过 `GET /api/seedling-availability/{苗批编号}` 立即看到
  「该批已被领用」以及还能授权多少，不会把同一批苗二次发出。
- **核对余量**：`POST /api/nursery-batches/{苗批编号}/reconcile` 重算授权单、苗批和流水，
  把两边实领和剩余数核对一致后再汇入台账，并报告任何超量冲突。

专用接口：

| 接口 | 用途 |
| --- | --- |
| `GET /api/seedling-availability/{苗批编号}` | 现场岗领苗前即时核对苗批归属、实领和可授权余量 |
| `GET /api/seedling-authorizations?batch_no=&area=` | 按苗批/片区查授权单 |
| `POST /api/seedling-authorizations/{授权单号}/claim` | 开工领用（也可用通用动作接口） |
| `POST /api/seedling-authorizations/{授权单号}/revoke` | 收回授权 |
| `POST /api/seedling-authorizations/{授权单号}/receipt` | 补登装车回执 |
| `POST /api/nursery-batches/{苗批编号}/reconcile` | 核对实领和剩余数并汇入台账 |
| `GET /api/pickups?authorization_no=&batch_no=` | 查最初有效的领苗流水（运输班重试用） |
