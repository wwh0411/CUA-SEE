---
name: verifier-improver
description: Given a state-hook verifier (01_verifier.py with a CHECKPOINTS list) and optionally its analysis report from verifier-analyzer, diagnose the verifier across 6 quality dimensions and produce an improved version — filling coverage gaps, grounding state keys against the adapter state_catalog, fixing executability/None-safety, tightening loose checks (anti false-positive), adding tolerances/normalization (anti false-negative), and improving diagnostics. Never weakens checks to inflate pass rate. Writes the improved verifier, a changelog, and a before/after dimension report. Triggers on "改进验证器", "improve verifier", "verifier improver", "refine verifier", "fix verifier", "强化验证器", "verifier improvement", "verifier refine", "优化验证器", "harden verifier".
---

# Verifier Improver

## Overview

**Input**:
- `verifier_path` (required): a state-hook verifier `01_verifier.py` — module docstring is the task
  instruction, `CHECKPOINTS = [(name, fn), ...]` lists the `cp_*` validator functions, each returning a
  `Reason(bool, msg)`.
- `analysis_report` (optional): the `analysis_report.md` / `analysis.json` produced by
  `verifier-analyzer` (六维 + VQS + 问题清单). If present, drives the diagnosis directly. If absent,
  this skill first runs `verifier-analyzer` inline to obtain the per-dimension issue list.
- `state_catalog` (auto-resolved): `state_hooks/adapter/<software>/state_catalog.md` — the **authoritative
  schema** for what keys the CanonicalState actually exposes. Used to ground D2.
- `state_dump` / `trajectory` (optional): a real state snapshot, or a full rollout dir
  (`snapshot_step_*.json` whose `["state"]` is the CanonicalState, `screenshots/`, `checkpoints.jsonl`,
  `result.txt`). If present, enables **executable** re-validation (run CHECKPOINTS against the real
  `["state"]`) and lets the improver see which cps were trivially-true / false-negative across the
  trajectory. If absent, work is static only. ⚠️ A low rollout score means the run was incomplete —
  False cps on the final state are expected, not necessarily verifier bugs.
- `task_instruction` (authoritative): prefer `task_evolution/<TASK_ID>/evolved_task.json` `instruction`
  over the docstring transcription (the docstring is the previous author's interpretation — using it as
  ground truth biases the result optimistic).

**Goal**: produce an **improved verifier** that scores higher across the 6 dimensions below — without ever
weakening checks to make a failing task pass.

**Output** (to a derived analysis tree mirroring the round/software/task layout —
`verifier_analysis/<round>/<software>/<task>/`, e.g. `verifier_analysis/runs_r3/vlc/vlc-evol-v3-01f-e3/` —
**never** into the source `runs_r*` dir):
1. `02_verifier_improved.py` — the improved verifier (same module contract: docstring + `CHECKPOINTS`).
2. `IMPROVEMENT.md` — changelog + before/after per-dimension scores + rationale per edit.
3. The original `01_verifier.py` (in the source runs dir) is **read-only input, never overwritten**.
   Promoting the improved verifier back to `01_verifier.py` is a separate explicit step.

---

## The 6 Improvement Dimensions

Improvement happens along six orthogonal axes. **Coverage is only one of them.**

| # | 维度 | 关注点 | 失败后果 | 主要素材 |
|---|------|--------|----------|----------|
| **D1** | 覆盖度 Coverage | 所有必要检查点是否都在、是否有冗余 | 漏测 / 啰嗦 | verifier-analyzer 报告 |
| **D2** | 状态对齐 Schema Grounding | 用到的每个 state 路径在 `state_catalog` 里真实存在、嵌套/类型正确 | **静默假阴/假阳**（key 不存在永远取到 None） | `state_catalog.md` + adapter |
| **D3** | 可执行性 Executability | import 解析、CHECKPOINTS 格式、None 安全、异常兜底 | 跑崩 → 整个任务判 0 | 运行/编译 + 可选 state_dump |
| **D4** | 精度与判别力 Discrimination | 查"具体值"而非"存在性"、条件够紧、有数量约束 | **假阳**：错误状态也通过 | instruction + 反例推演 |
| **D5** | 鲁棒性 Robustness | 容差、路径归一、大小写、多 key fallback、无硬编码易变值 | **假阴**：正确状态被误拒 | catalog 值类型 + 任务语义 |
| **D6** | 可读性与诊断 Clarity | Reason 信息量、命名、docstring 与检查同步、单 cp 单属性 | 难调试 / partial reward 粒度差 | 代码本身 |

> D1–D6 与 `verifier-analyzer` 完全同一套维度（VQS）。D2、D3 是只看覆盖率时看不到的**执行层**维度——这两个是 evolved verifier 最常见的真实 bug 来源（见 `feedback_evolved_verifier_schema_unverified`）。D4/D5/D6 是质量打磨。

---

## 红线（必须遵守，违反即作废）

1. **不准放水**：禁止为了让某条轨迹 pass 而删除/放宽检查点。改进的目标是「更准地反映任务语义」，不是「提高通过率」。收紧（D4）和放松（D5）都只能在**有明确证据**时做：
   - 收紧：instruction 明确要求该具体值。
   - 放松：catalog 证明该字段的合法取值范围比当前断言更宽，或该值在正确完成下本就会变动。
2. **保全检查点**：拆分出来的子目标 checkpoint 不得因「看起来 trivially-true」而删除（见 `feedback_keep_all_checkpoints`）。冗余只在**两个 cp 检查完全相同的属性**时才合并。
3. **不臆造 schema**：任何 state 路径必须能在 `state_catalog.md` 或 adapter 代码里找到出处。找不到的就是 D2 bug，要修，不能保留。
4. **ground truth 用原始 instruction**：以 `evolved_task.json` 的 instruction 为准，不以 docstring 转述为准。
5. **非破坏性**：原 `01_verifier.py` 保留，改进版另存。

---

## 工作流

```
Phase 0  收集输入（verifier + verifier-analyzer报告 + state_catalog + 可选 state_dump + 权威 instruction）
   ↓
Phase 1  六维诊断 → 问题清单（每条标 维度/严重度/证据）
   ↓
Phase 2  编辑规划（决定改哪些、保哪些；核对红线）
   ↓
Phase 3  应用编辑 → 写 02_verifier_improved.py
   ↓
Phase 4  再验证（静态：编译+grounding 复查；可选执行：跑 CHECKPOINTS）
   ↓
Phase 5  产出 IMPROVEMENT.md（changelog + before/after 六维评分）
```

### Phase 0 — 收集输入

1. 读 `verifier_path`：提取 docstring（instruction 转述）、`TASK_ID`、全部 `cp_*` 函数与 `CHECKPOINTS`。
2. 解析 software（从路径 `runs_r*/<software>/...` 或 `TASK_ID` 前缀）→ 定位 `state_hooks/adapter/<software>/state_catalog.md` 和 `adapter.py`。
3. 若给了 `analysis_report`，读入其 ground-truth 检查点、六维分、覆盖矩阵、uncovered_p0、ungrounded_paths、issues、must_fix。**没有则先内联跑一遍 `verifier-analyzer`**，拿到等价产物再继续。
4. 取权威 instruction：`task_evolution/<TASK_ID>/evolved_task.json` → `instruction`；取不到回退 docstring，并在报告里标注「instruction 来自 docstring，评分偏乐观」。
5. 若有 `state_dump`/PASS fixture，载入备用。

### Phase 1 — 六维诊断

逐维过一遍，每条问题记 `[维度][严重度 P0/P1/P2] 证据 → 建议改法`。

- **D1 覆盖度**：用 verifier-analyzer 报告的 uncovered_p0/must_fix。每个未覆盖的必要检查点 = 一条 P0 问题（要新增 cp）。冗余 cp = P2。
- **D2 状态对齐**：对 verifier 里出现的每个 `state.get("...")` / 嵌套访问路径，去 `state_catalog.md` 里查：
  - 路径不存在 → P0（永远取到 None，断言行为不可信）。
  - 路径存在但**层级/键名拼错**（如 `playback.time` vs `playback.position`） → P0。
  - 值类型不符（catalog 说是 str 却按 float 比） → P1。
  - 列举 catalog 提供但**任务需要却没用到**的更精确字段 → 配合 D4。
- **D3 可执行性**：
  - `from ... import` 是否解析得到（`Reason`、`_base` helper 等）。
  - 每个 cp 是否在 `state` 缺键/为 None 时安全返回 `Reason(False, ...)` 而非抛异常。
  - `CHECKPOINTS` 是否是 `(str, callable)` 列表、名字与函数一致。
  - 浮点/类型转换是否裹 `try` 或先判 None。
- **D4 精度与判别力（抗假阳）**：对每个 cp 设想一个「任务没真正完成但当前断言仍通过」的反例：
  - 只查 `key in dict` 不查 value → 改成查 value。
  - 阈值过松（如 `> 0` 而 instruction 要求 `== 1.1`） → 收紧。
  - 缺数量约束（"有一个红色矩形"写成"存在任意红色"） → 加 count。
- **D5 鲁棒性（抗假阴）**：对每个 cp 设想一个「任务正确完成但断言误拒」的情形：
  - 浮点等值比较无容差 → 加 `abs(a-b) < tol`。
  - 路径/文件名大小写、绝对/相对、`~` 展开 → 归一化。
  - 单一 key 但 catalog 显示同义字段多个（`length`/`duration`） → 多 key fallback。
  - 硬编码运行环境相关值（绝对路径、时间戳） → 参数化或放宽。
- **D6 可读性与诊断**：
  - `Reason(False, msg)` 是否带上「期望 vs 实得」。
  - cp 命名是否描述被测属性；一个 cp 是否只测一个属性（partial reward 粒度）。
  - docstring 的 CP 列表是否与实际 `CHECKPOINTS` 一致。

### Phase 2 — 编辑规划

- 列出**将要改**的项与**故意不改**的项（后者写明理由，尤其是任何"看似可删"的 cp —— 默认保留）。
- 对每条 D4 收紧 / D5 放松，标注证据来源（instruction 第几句 / catalog 哪一行）。无证据的不动。
- 估算编辑后各维度分数变化，确保没有维度因改 A 而退化 B（如为 D5 放松导致 D4 假阳）。

### Phase 3 — 应用编辑

- 写 `02_verifier_improved.py`，保持模块契约：顶部 docstring（更新 CP 列表与 evolution 注记）、`Reason` 导入、各 `cp_*`、底部 `CHECKPOINTS`。
- 新增 cp 命名 `cp_<属性>`，加入 `CHECKPOINTS`。
- 不改变与任务无关的既有正确逻辑（最小改动）。

### Phase 4 — 再验证

- **静态**：`python -c "import ast; ast.parse(open(path).read())"` 确认可编译；再用 importlib 试导入（在 repo root，`PYTHONPATH` 含项目）确认 import 解析。
- **Grounding 复查**：改后每个 state 路径重新对 catalog 核一遍，确保 D2 清零。
- **执行（若有 state_dump）**：逐个跑 `CHECKPOINTS`，打印每个 `Reason`；PASS fixture 应全 True，若提供了 near-miss/fail dump 应至少一个 False。无 dump 时在报告标注「未执行验证」。

### Phase 5 — 产出 IMPROVEMENT.md

```markdown
# Verifier Improvement Report — <TASK_ID>

## 权威 instruction 来源
<evolved_task.json | docstring(偏乐观)>

## 六维 before / after
| 维度 | before | after | 关键改动 |
|------|--------|-------|----------|
| D1 覆盖度        | .. | .. | 新增 cp_xxx 覆盖 CP-3 |
| D2 状态对齐      | .. | .. | playback.position→playback.time |
| D3 可执行性      | .. | .. | seek 加 None 兜底 |
| D4 精度判别      | .. | .. | rate >0 → ~1.1±0.05 |
| D5 鲁棒性        | .. | .. | length/duration 双 fallback |
| D6 可读性诊断    | .. | .. | Reason 补期望值 |

## Changelog（逐条编辑 + 证据）
- [D2][P0] `cp_seek_position`: state 路径 `playback.position` 在 catalog 不存在，
  catalog 用 `playback.time`（state_catalog.md L:..）→ 改。
- [D1][P0] 新增 `cp_xxx`：instruction 要求 …，原 verifier 未覆盖（analyzer CP-3 uncovered）。
- ...

## 故意未改（保留理由）
- `cp_playback_active`: 看似宽松（playing/paused 都算），但 instruction 只要求"已开始播放"，
  暂停也满足 → 保留，不收紧。

## 再验证结果
- 静态：编译 ✓ / 导入 ✓ / grounding 0 残留
- 执行：PASS fixture 5/5 True；near-miss dump cp_playback_rate=False（符合预期）
- 若无 dump：未执行验证（仅静态）
```

---

## 与其它 skill 的关系

```
verifier-evolver     → 产出 01_verifier.py（每轮演化）
verifier-analyzer    → 评分 analysis_report.md / analysis.json（六维 VQS，诊断）
verifier-improver(本) → 消费上两者 + state_catalog → 02_verifier_improved.py（修复）
```

- 与 `verifier-analyzer` 互补：那个**只诊断打分、不改代码**；本 skill **改代码并尽量执行验证**。
- 与 `state-hook-verifier-agent` 的 REVISE 模式区别：那个在合成 pipeline 内基于 pass-agent 评审改；本 skill 是**独立后处理**，基于 analyzer 报告 + schema grounding 改，不依赖 pass/verifier 双 agent 信息屏障。

## 批量用法

单文件改进直接调用本 skill。批量用统一的并发驱动 `scripts/run_verifier_pipeline_parallel.py`：
- `--mode improve`：消费已有 `analysis.json` 后改进；
- `--mode both`：单进程内先 `verifier-analyzer` 再 `verifier-improver`，共享上下文。
产物落在 `verifier_analysis/<round>/<software>/<task>/`。

---

## 示例

**任务**: "With MP3 loaded, seek to half the total duration, enable shuffle + Repeat All, speed 1.1x, play."

**原 verifier 片段**:
```python
def cp_playback_rate(state):
    pb = state.get("playback", {})
    if pb.get("rate") > 1:                      # ① 过松 + ② None 会崩
        return Reason(True, "rate ok")
    return Reason(False, "rate not set")

def cp_seek_position(state):
    t = state.get("playback", {}).get("position")  # ③ catalog 里是 time 不是 position
    return Reason(t and t > 100, f"pos={t}")
```

**诊断**:
- [D3][P0] `cp_playback_rate`: `pb.get("rate")` 为 None 时 `None > 1` 抛 TypeError → 加 None 判。
- [D4][P1] 同上: `> 1` 过松，instruction 要 1.1x → 改 `abs(rate-1.1) < 0.05`。
- [D2][P0] `cp_seek_position`: catalog 无 `playback.position`，应为 `playback.time`（且单位秒）。
- [D5][P1] seek 目标"half duration"硬编码成 `>100`，应读 `playback.length`/`duration` 算一半并加容差。
- [D6][P2] Reason 未给期望值。

**改进后**:
```python
def cp_playback_rate(state):
    rate = (state.get("playback") or {}).get("rate")
    if rate is None:
        return Reason(False, "missing playback.rate")
    if abs(float(rate) - 1.1) > 0.05:
        return Reason(False, f"expected rate ~1.1, got {rate}")
    return Reason(True, f"rate={rate}")

def cp_seek_position(state):
    pb = state.get("playback") or {}
    t = pb.get("time")
    total = pb.get("length") or pb.get("duration")
    if t is None or not total:
        return Reason(False, f"missing time/length (time={t}, total={total})")
    half = float(total) / 2
    if abs(float(t) - half) > max(3.0, half * 0.05):
        return Reason(False, f"expected ~{half:.0f}s, got {t}s")
    return Reason(True, f"time={t}s ≈ half({half:.0f}s)")
```
D2/D3/D4/D5/D6 全部上升，且**没有放水**（条件比原来更严而非更松）。
