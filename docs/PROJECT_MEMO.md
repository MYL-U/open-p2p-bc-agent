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
| 4. 评测 | 自研 `scripts/evaluate.py` | 见《接口约定》§4 |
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


