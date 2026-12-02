---
name: verifier-analyzer
description: Given a task instruction and a written verifier (a state-hook 01_verifier.py with a CHECKPOINTS list, or an OSWorld evaluator JSON, or a runtime-hook validate script), analyze its quality across 6 dimensions — coverage, schema grounding, executability, discrimination (anti false-positive), robustness (anti false-negative), and clarity — grounded against the adapter state_catalog. Produces a structured report with per-dimension scores and an overall Verifier Quality Score (VQS, 0-100) with a P0 hard-gate. Feeds verifier-improver. Triggers on "评测验证器", "分析验证器", "verifier analysis", "analyze verifier", "verifier quality", "验证器质量", "验证器评估", "检查点质量", "evaluator quality", "verifier coverage", "validator coverage", "check if verifiers are good", "VQS".
---

# Verifier Analyzer

## Overview

**Input**:
- `task_instruction`: 自然语言任务描述。**权威来源** = `task_evolution/<TASK_ID>/evolved_task.json` 的
  `instruction`；取不到才回退到 verifier 顶部 docstring（docstring 是作者转述，当 ground truth 会偏乐观，需在报告标注）。
- `verifier`: 已写好的验证器，任意形式：
  - state-hook 合成的 `01_verifier.py`（顶部 docstring = instruction，底部 `CHECKPOINTS = [(name, fn)...]` 列出 `cp_*` 函数，每个返回 `Reason(bool, msg)`）
  - OSWorld task JSON 的 `evaluator` 字段（`result`/`expected`/`func`）
  - runtime-hook 生成的 `validate_<software>.py`
- `state_catalog`（自动定位）：`state_hooks/adapter/<software>/state_catalog.md` —— **权威 schema**，用于
  D2 状态对齐。`software` 从 verifier 路径 `runs_r*/<software>/...` 或 `TASK_ID` 前缀推断。
- `state_dump`（可选）：真实/合成 state 快照或 PASS fixture。给了就能**执行** CHECKPOINTS，让 D3/D4/D5 从
  推断升级为实测。
- `trajectory`（可选）：一次 rollout 的产物目录，含 `snapshot_step_*.json`（每步 CanonicalState，verifier 吃
  `["state"]` 字段）、`screenshots/`、`checkpoints.jsonl`（部署 verifier 每步真实判定）、`result.txt`。

**两种分析时机**：
- **rollout 前（静态）**：只有 verifier + instruction + catalog → D2/D3 靠 catalog 推断，结论标 `[需实地 dump 确认]`。
- **rollout 后**：额外有 `trajectory` → 拿真实 `["state"]` **实跑** CHECKPOINTS（D2/D3 实测），看 `checkpoints.jsonl`
  跨步轨迹判 trivially-true（D4）/ 假阴（D5），并可看截图核对子目标是否真做了。⚠️ rollout 分数可能低（未完成），
  最终 state 跑 verifier **不应**全 True，不要把 False 本身当 bug。

**Goal**: 沿 6 个维度评估验证器是否**充分、正确、可执行、判别力强**，输出结构化报告 + 量化 VQS。

**与 verifier-improver 的关系**：本 skill **只诊断打分、不改代码**；`verifier-improver` 消费本报告去**改代码**。
两者共用同一套 D1–D6 维度，分数可直接对比 before/after。

**Output**: 一份 Markdown 报告 + 一个机读 JSON（见 Step 6），包含：
1. 任务必要检查点分解（ground truth）
2. 每个验证器的覆盖映射 + 它访问的 state 路径
3. 六维评分 + VQS（含 P0 硬闸）
4. 问题清单 + 改进建议（给 verifier-improver 当输入）

---

## 6 个分析维度

| # | 维度 | 关注点 | 满分 | 失败后果 |
|---|------|--------|:----:|----------|
| **D1** | 覆盖度 Coverage | 必要检查点是否都被覆盖、有无冗余 | 25 | 漏测 / 啰嗦 |
| **D2** | 状态对齐 Schema Grounding | 用到的每个 state 路径在 catalog 真实存在、嵌套/类型正确 | 20 | 静默假阴/假阳（key 不存在恒取 None） |
| **D3** | 可执行性 Executability | import 解析、CHECKPOINTS 格式、None 安全、异常兜底 | 15 | 跑崩→整任务判 0 |
| **D4** | 精度与判别力 Discrimination | 查"具体值"而非"存在性"、条件够紧、有数量约束 | 20 | 假阳：错误状态也通过 |
| **D5** | 鲁棒性 Robustness | 容差、路径归一、大小写、多 key fallback、无硬编码易变值 | 15 | 假阴：正确状态被误拒 |
| **D6** | 可读性与诊断 Clarity | Reason 信息量、命名、docstring 同步、单 cp 单属性 | 5 | 难调试 / partial reward 粒度差 |
| | **VQS** | | **100** | |

> D2、D3 是旧 coverage-only 评估**看不到**的执行层维度——也是 evolved verifier 最常见的真实 bug 来源
> （见 `feedback_evolved_verifier_schema_unverified`）。本 skill 把它们提升为一等公民。

---

## 分析流程

```
Input: task_instruction + verifier (+ state_catalog + 可选 state_dump)
   ↓ Step 1  任务分解 — 提取必要检查点 ground truth（分 P0/P1/P2）
   ↓ Step 2  验证器解析 — 逐条理解每个 cp 的检验意图 + 抽取所有 state 路径
   ↓ Step 3  覆盖映射 — 检查点 × 验证器 覆盖矩阵
   ↓ Step 4  六维评分（D2 对 catalog 核对；有 dump 则执行 CHECKPOINTS）
   ↓ Step 5  计算 VQS（含 P0 硬闸）
   ↓ Step 6  输出报告 + 机读 JSON + 改进建议
```

---

## Step 1：任务分解（提取 Ground Truth 检查点）

从**权威 instruction** 提取任务成功的**必要且可观察**条件，作为评测基准。

- **只列最终状态**，不列中间过程；每条是充要条件之一；可观察；原子（一条验一个属性）。
- 分级：**P0 核心**（缺则任务完全失败，权重 3）、**P1 重要**（缺则结果不完整，权重 2）、**P2 细节**（缺则不精确，权重 1）。

```
CP-1 [P0] <描述> — 可观察痕迹: <state 里看什么> — 标准验证: <怎么验>
CP-2 [P1] ...
```

---

## Step 2：验证器解析

对每个 `cp_*` / evaluator step：
- 读过滤条件与断言逻辑，归纳一行「验证意图」：`V-1: 检验 <操作> 的 <属性> 是否 = <值>`。
- **同时抽取它访问的所有 state 路径**（如 `playback.time`、`playlist.random`）—— 供 D2 核对。

---

## Step 3：覆盖映射

构建矩阵，符号：✓ 完全覆盖 / △ 部分覆盖（只查存在不查值）/ ✗ 未覆盖 / ⚠ 误判风险。

```
          | V-1 | V-2 | V-3 |
CP-1 [P0] |  ✓  |     |     |
CP-2 [P1] |     |  △  |     |
CP-3 [P0] |     |     |  ✗  |
```

---

## Step 4：六维评分

### D1 覆盖度 Coverage — 25 分

加权覆盖率：`Σ(covered_weight) / Σ(all_weight) × 25`，其中 △ 记 0.5。
- 冗余（两个 cp 检验**完全相同**的属性）每对 −3；与任务**无关**的 cp 每个 −4。
- ⚠ 注意：拆出来的子目标 cp 即便看似 trivially-true 也**算有效覆盖**，不因"显然成立"判其无价值（见 `feedback_keep_all_checkpoints`）。

### D2 状态对齐 Schema Grounding — 20 分

对 Step 2 抽出的**每个 state 路径**去 `state_catalog.md` / adapter 核对：

| 问题 | 扣分 |
|------|------|
| 路径在 catalog **不存在**（恒取 None，断言不可信） | 每处 −8 |
| 路径存在但**键名/层级拼错**（`playback.position` vs `.time`） | 每处 −8 |
| 值**类型不符**（catalog 是 str 却按 float 比 / 按 dict 取却是 list） | 每处 −4 |
| 该字段 catalog 有更精确表达但未用（配合 D4） | 每处 −2 |

> 无 `state_dump` 时这一维**纯靠 catalog 核对**；核不出处的路径一律按"不存在"扣分并在报告标 `[需实地 dump 确认]`。

### D3 可执行性 Executability — 15 分

| 问题 | 扣分 |
|------|------|
| import 解析不到（`Reason`/`_base` helper 等） | −6 |
| cp 在缺键/None 时**抛异常**而非返回 `Reason(False)` | 每处 −4 |
| `CHECKPOINTS` 格式错（非 `(str, callable)` / 名字与函数不符） | −5 |
| 浮点/类型转换无 `try` 且未先判 None | 每处 −2 |

> 给了 `state_dump`：实际执行全部 CHECKPOINTS。崩溃直接该维 ≤5；PASS fixture 跑不全 True 记 D4/D5 证据。

### D4 精度与判别力 Discrimination（抗假阳）— 20 分

对每个 cp 设想「任务没真完成但仍通过」的反例：

| 风险 | 扣分 |
|------|------|
| 只查 `key in dict` / 存在性，不查 value | 每处 −6 |
| 阈值过松（`>0` 而 instruction 要 `==1.1`） | 每处 −5 |
| 缺数量约束（"有一个"写成"存在任意"） | 每处 −4 |
| 断言与 instruction 语义偏差 | 每处 −6 |

### D5 鲁棒性 Robustness（抗假阴）— 15 分

对每个 cp 设想「任务正确完成但被误拒」：

| 风险 | 扣分 |
|------|------|
| 浮点等值比较无容差 | 每处 −3 |
| 路径/文件名大小写、绝对/相对、`~` 未归一 | 每处 −3 |
| 单 key 但 catalog 有同义字段（`length`/`duration`）未 fallback | 每处 −2 |
| 硬编码运行环境相关值（绝对路径、时间戳） | 每处 −3 |

### D6 可读性与诊断 Clarity — 5 分

| 项 | 分 |
|----|----|
| `Reason(False, ...)` 都带"期望 vs 实得" | 0–2 |
| cp 命名描述被测属性、单 cp 单属性（partial reward 粒度好） | 0–2 |
| docstring 的 CP 列表与实际 `CHECKPOINTS` 一致 | 0–1 |

---

## Step 5：计算 VQS（含 P0 硬闸）

```
VQS = D1 + D2 + D3 + D4 + D5 + D6   （满分 100）
```

**P0 硬闸**（满足任一，VQS 封顶 = 59，等级最高 Poor；这是旧 CQS 缺的）：
- 存在未被任何验证器覆盖的 **P0 检查点**（D1 漏 P0）；
- 存在 catalog 里**不存在**的 state 路径（D2 P0）；
- 在 PASS fixture 上**崩溃或返回 False** 的 cp（D3 P0）。

```
等级： 90–100 Excellent / 75–89 Good / 60–74 Fair / 40–59 Poor / 0–39 Critical
```

---

## Step 6：输出

### 6.1 Markdown 报告

```markdown
# Verifier Analysis Report — <TASK_ID>

## 任务 & instruction 来源
<instruction>  （来源: evolved_task.json | docstring(偏乐观)）

## 必要检查点（Ground Truth）
| ID | 级别 | 描述 | 可观察痕迹 |

## 验证器清单（含 state 路径）
| ID | 验证意图 | 访问的 state 路径 |

## 覆盖矩阵
| 检查点 | V-1 | V-2 | ... |

## 六维评分
| 维度 | 得分 | 满分 | 说明 |
| D1 覆盖度        | .. | 25 | |
| D2 状态对齐      | .. | 20 | |
| D3 可执行性      | .. | 15 | |
| D4 精度判别      | .. | 20 | |
| D5 鲁棒性        | .. | 15 | |
| D6 可读性诊断    | .. | 5  | |
| **VQS**          | .. | 100| 等级 + 是否触发 P0 硬闸 |

## 问题清单（按 维度 / 严重度，给 verifier-improver 当输入）
- [D2][P0] cp_seek_position 用 playback.position，catalog 无此路径（应为 .time）
- [D1][P0] CP-3 未被任何 cp 覆盖
- ...

## 改进建议
- 必须修复（影响 VQS≥10 或触发 P0 硬闸）
- 建议改进 / 可选优化
```

### 6.2 机读 JSON（`analysis.json`）

```json
{
  "task_id": "...", "software": "...",
  "vqs": 0, "grade": "Poor", "p0_gate_triggered": true,
  "dims": {"d1_coverage": 0, "d2_grounding": 0, "d3_executability": 0,
           "d4_discrimination": 0, "d5_robustness": 0, "d6_clarity": 0},
  "n_checkpoints": 0, "n_validators": 0,
  "uncovered_p0": ["CP-3"],
  "ungrounded_paths": ["playback.position"],
  "issues": [{"dim": "D2", "severity": "P0", "cp": "cp_seek_position", "msg": "..."}],
  "must_fix": ["..."]
}
```

---

## 评分注意事项

- **验证器数 < 检查点数**：明确指出哪些 P0 完全未覆盖；D1 按实际覆盖率算，不人为拉高。
- **验证器数 > 检查点数**：查多余 cp 是否在验无关内容，扣 D1 冗余分。
- **instruction 模糊**：报告开头标注歧义，取**更严格**的解读当 ground truth。
- **不要为通过率打高分**：本 skill 只反映"验证器是否准确反映任务语义"，与任务实际通过率无关。
- **静态推断的局限**：无 `state_dump` 时 D2/D3/D4/D5 是读代码 + 对 catalog 推断，不是真跑出来的；
  涉及 state key 真实存在性的结论标 `[需实地 dump 确认]`。

---

## 示例

**任务**: "seek 到总时长一半，开 shuffle + Repeat All，倍速 1.1x，播放。"

**验证器片段**:
```python
def cp_playback_rate(state):
    if state.get("playback", {}).get("rate") > 1:        # ① None 会崩 ② >1 过松
        return Reason(True, "ok")
    return Reason(False, "no")
def cp_seek(state):
    t = state.get("playback", {}).get("position")        # ③ catalog 无 position（应 time）
    return Reason(bool(t and t > 100), f"{t}")
```

**评分要点**:
- D1: shuffle/loop 两个 P0 **未覆盖** → 触发 **P0 硬闸**，VQS≤59。
- D2: `playback.position` catalog 不存在 −8（且本身触发硬闸）。
- D3: `None > 1` 抛异常 −4。
- D4: `rate > 1` 过松 −5；seek `>100` 非"一半"语义偏差 −6。
- D5: seek 硬编码 `>100` 未读 `length` 算一半、无容差 −3。
- D6: Reason 无期望值 −1。

**结论**: VQS 触发 P0 硬闸 → 封顶 Poor。问题清单直接喂给 `verifier-improver` 修复。
