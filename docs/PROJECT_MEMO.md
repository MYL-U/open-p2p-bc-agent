# 项目备忘（Project Memo）

> 用途：记录相对稳定的约定，供交接与 AI 助手协作。每次下达新任务前，先让助手阅读本文件。
> 维护规则：过时条目立即删除或标注「已失效」，只保留与当前阶段相关的约定，不粘贴长对话与无关旧结论。

## 技术栈

| 项 | 约定 |
|----|------|
| 依赖管理 | 官方仓库 `elefant-ai/open-p2p` 使用 **uv + uv.lock** 统一管理（非手动 pip），Python 版本由 uv 按锁文件解析 |
| 运行环境 | 服务器 **a100-1**（Ubuntu 24.04.4 / A100 80GB / 内存 247G），`uv sync` 完成（Python 3.13.2、torch 2.9.1+cu128，CUDA 已验证） |
| 本机侧 | Windows 命令行；经 OpenSSH/paramiko 访问服务器；命令走本地文件传递避免引号转义 |
| 模型权重 | 主线只用官方 **150M 原始预训练权重**（`guaguaa/open-p2p` 的 `150M/*` → `checkpoints/150M/`） |
| 数据 | 只用 `--toy` 子集（`elefantai/p2p-toy-examples`，约 1GB，已上传 `/root/workspace/open-p2p/dataset/`），**绝不下载全量 `p2p-full-data`** |
| 资源获取通道 | 服务器对 HF 生态全站不可达（DNS 污染）→ 一律「本机 hf-mirror 下载 → SFTP 上传服务器」 |

## 主路径接口索引

主路径：toy 数据 → 150M 权重 → UDS 推理 → 预测采集 → 评测 → 逐帧对照。

| 步骤 | 承担模块 | 接口约定 |
|------|----------|----------|
| 1. 数据加载 | toy 子集 `VideoAnnotation`（protobuf） | 见《接口约定》§2 |
| 2. 推理服务 | `elefant/policy_model/inference.py`（Unix Domain Socket 服务） | 见《接口约定》§1 |
| 3. 预测采集 | 自研 `scripts/collect_predictions.py`（UDS 客户端） | 见《接口约定》§1、§3 |
| 4. 评测 | 自研 `scripts/evaluate.py`（支持 `--video-ids` holdout 过滤，2026-08-24 加） | 见《接口约定》§4 |
| 5. 对照呈现 | 读 toy 标注 + 预测逐帧对齐（不用官方 playback：不支持 unknown action） | 指标口径见第 1 日报告 |

## 临时假实现边界

| 假实现 | 用途 | 替换计划 |
|--------|------|----------|
| `--use_random_weights`（随机权重推理） | ~~打通 UDS 采集链路~~；现作对照/调试（与真权重输出比对） | 150M 真权重已上岗（2026-08-22，冒烟 300 帧 ok=300）；随机权重保留作对照 |
| `--model_records_path`（服务端旁路 JSONL） | 交叉验证客户端采集结果 | 保留，与客户端输出比对使用 |

> 标注原则：凡仍在使用的假实现，必须在本文档与《接口约定》中保持标明；替换真实实现后即删除对应条目。

## 待决问题列表

1. gated tokenizer（Gemma）加载 smoke 测试：tokenizer 文件已下载完整（`.hf_dl/embeddinggemma-300M/`），待服务器加载验证（仅扩展 B 文本指令模式需要；纯视觉模式 `text_tokenizer_name: null` 不加载）。
2. ~~采集客户端 ↔ 评测脚本的 JSONL 字段名~~：**已定稿**（2026-08-21），见《接口约定》§3，已同步 `scripts/collect_predictions.py`。
3. ~~200 帧隔离测试集划分规则与重叠校验~~：**已落地**（2026-08-22），`scripts/holdout_split.py` 按视频切 train/holdout + 重叠校验（防跨集泄漏）。
4. ~~`docs/server-info.md` 重建~~：**已完成**（2026-08-22），本地查阅，已被 `.gitignore` 忽略不入库。

## Harness 约束套件（2026-08-24 建立）

所有改动须遵循 `docs/HARNESS.md`（对组员与 AI 助手同时生效）：
- **允许改**：`scripts/` 自研脚本、`docs/` 当日文档、`README.md` 自研小节、`metrics_*` 新命名产物、服务器对应路径。
- **禁止动**：官方源码（`elefant/` 等，只读）、`dataset/`、`checkpoints/`、历史评测产物、git 历史与配置、密钥凭据、`.codebuddy/`。
- **算做完**：范围/语法/自测/合规/入库/同步 6 项核对，结果记入当日报告。

## D6 里程碑（2026-08-24）

- Harness 约束套件入库：`docs/HARNESS.md`，两块工作（holdout 评测接入、指标独立复算）均在其划定范围内完成并过 6 项核对。
- `evaluate.py` 支持 `--video-ids`，评测可隔离 holdout；新增 `scripts/recompute_check.py`（不 import `evaluate.py`、纯 Python 皮尔逊）独立复算。
- 隔离评测结论：holdout（未见过视频）键盘 30.27% < train 34.76%，鼠标 ρx 由正转负（0.0233→-0.0339），符合泛化预期；全量 43176 帧独立复算与 `metrics_full.json` 全字段 diff=0（PASS）。

## D7 里程碑（2026-08-25）

- 全链路通检通过（TC-0~TC-A）：服务启动、冒烟/全量采集、评测回归、对照图、异常路径全部 PASS，数字与 `metrics_full.json` 一致。
- 同步核对发现并修复：服务器 `collect_predictions.py` 为 8-21 旧版（torchcodec 回退缺 HWC 修正），已备份并同步本机版，冒烟回归通过。
- 环境清理：遗留随机权重服务进程（监听 `/tmp/uds.rand`）已移除；真实权重服务（PID 5663）监听 `/tmp/uds.recap`，供 D8 录屏使用。

## D8 完成（2026-08-25，对齐课程 08「验证与交付准备」+ 差距清单 T3/T4）

1. **开工前置**：`fps_test(5)` 评审结论=**保留**（实测 0.87s vs 原版 1 万帧约 35 分钟，diff 仅一处、备份 `/tmp/inference.py.bak` 可还原）；harness 新增「服务进程核对」规则（含排除 `pgrep` 自匹配）。
2. **回归**：TC-0~TC-A 8 条全过；`metrics_d8.json` 与 `metrics_full.json` 逐项一致。
3. **启动/停止/回退演练**：均完成；交付演练捕获并修复 05-演示说明 config 路径缺陷（`config/policy_model/`）；故障预演验证残留 socket → `ConnectionRefusedError`。
4. **T3 录屏**：录屏台本基于 05-演示说明 0–6 步；文件本机留存不入库。
5. **T4 自测对照表**：0–6 步 + 复现验收逐条"通过"，均指向 TC 编号或文档步骤。
6. **审查与安全清单**：审查 4 项全过；安全 4 项（密钥/输入/鉴权/拼接）逐项写验证方式与"不适用"理由。
7. **报告 08**：`docs/08-第8日实验报告.md` 完成；重要缺陷清零。
8. **入库**：harness 6 项核对后提交。

## 开发日志（2026-08-25 建立）

按日记录见 `docs/DEV_LOG.md`（字段：日期、模块、负责人、计划摘要、自测命令与结果、审查问题、遗留事项），便于第 7 天联调与第 9 天结课回溯。
**同步规则**：接口或技术栈有变，当天同步更新本备忘。


