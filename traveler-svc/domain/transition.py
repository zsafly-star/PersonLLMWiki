"""verdict 判定与跳转引擎（v1.4.0 P2，纯函数、无 DB / app context）。

职责：
- 从事件流提取 final 文本，解析模型的结构化结论（R2.3 verdict 协议）
- 门禁优先（PRD §8.3 第 0 步）：可运行 gate（pytest / command:）由系统执行，
  结果否决模型自评（GATE_OVERRIDDEN）；无法执行取模型自评（GATE_UNAVAILABLE）
- 由 verdict + 路线 on 表决定去向（R2.4 跳转引擎）
"""
import json
import re
import subprocess

from domain import store

# verdict 合法值（R2.3）
VALID_VERDICTS = ('pass', 'fail', 'rework', 'need_human')

# 可运行门禁：pytest 或 command:<shell>（其余如「合同/独立通道/黄金值」仅注入 prompt）
RUNNABLE_GATE_PREFIX = ('pytest', 'command:')

_JSON_BLOCK_RE = re.compile(r'```json\s*\n?(.*?)```', re.DOTALL)


def extract_final_text(events):
    """取事件流最后一条 final 的 text；无 final 返回 None（对应 FINAL_MISSING）。"""
    final_text = None
    for ev in (events or []):
        if ev.get('type') != 'final':
            continue
        payload = ev.get('payload')
        if isinstance(payload, dict) and 'text' in payload:
            final_text = payload.get('text')
        else:
            final_text = ev.get('raw')
    return final_text


def _find_json_block(text):
    matches = _JSON_BLOCK_RE.findall(text or '')
    if matches:
        return matches[-1]
    return None


def parse_model_verdict(text):
    """解析模型自评的 {verdict, summary, evidence}；失败返回 None。

    规则（PRD §8.3 第 1 步）：优先取最后一个 ```json 块，退化整段 json.loads，
    再退化第一个 {...} 片段；verdict 必须 ∈ 合法值。
    """
    raw = (text or '').strip()
    if not raw:
        return None

    candidate = _find_json_block(raw)
    if candidate is None:
        candidate = raw
    obj = None
    try:
        obj = json.loads(candidate)
    except (json.JSONDecodeError, ValueError):
        m = re.search(r'\{.*\}', candidate, re.DOTALL)
        if m:
            try:
                obj = json.loads(m.group(0))
            except (json.JSONDecodeError, ValueError):
                obj = None
    if not isinstance(obj, dict):
        return None

    verdict = obj.get('verdict')
    if verdict not in VALID_VERDICTS:
        return None
    summary = str(obj.get('summary', ''))[:200]
    evidence = obj.get('evidence') or []
    if isinstance(evidence, str):
        evidence = [evidence]
    evidence = [str(e) for e in evidence][:5]
    return {'verdict': verdict, 'summary': summary, 'evidence': evidence, 'raw': raw}


def _runnable_gates(gates):
    result = []
    for g in (gates or []):
        g = (g or '').strip()
        if not g:
            continue
        if g == 'pytest' or g.startswith('command:'):
            result.append(g)
    return result


def _run_shell(command, cwd):
    """执行 shell 命令，返回 (ok, detail)。"""
    try:
        proc = subprocess.run(
            command, shell=True, cwd=cwd, capture_output=True,
            text=True, encoding='utf-8', errors='replace', timeout=600,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        )
    except subprocess.TimeoutExpired:
        return False, '门禁超时: %s' % command
    except (OSError, subprocess.SubprocessError) as e:
        return False, '门禁执行失败: %s' % e
    detail = ((proc.stdout or '') + (proc.stderr or '')).strip()
    return proc.returncode == 0, detail


def _run_pytest(cwd):
    """执行 pytest，返回 (ok, detail)。"""
    ok, detail = _run_shell('pytest -q', cwd)
    return ok, detail


def run_gate(gates, cwd=None):
    """执行可运行门禁，返回 (result, detail)。

    result ∈ {'pass', 'fail', 'unavailable'}；unavailable 表示无可运行门禁或
    门禁命令无法执行（取模型自评，code=GATE_UNAVAILABLE）。
    """
    runnable = _runnable_gates(gates)
    if not runnable:
        return 'unavailable', ''
    details = []
    for g in runnable:
        if g == 'pytest':
            ok, detail = _run_pytest(cwd)
        elif g.startswith('command:'):
            shell = g[len('command:'):].strip()
            if not shell:
                return 'unavailable', ''
            ok, detail = _run_shell(shell, cwd)
        else:  # pragma: no cover - _runnable_gates 已过滤
            continue
        details.append(detail)
        if not ok:
            return 'fail', '; '.join(d for d in details if d)
    return 'pass', '; '.join(d for d in details if d)


def _build_verdict(verdict, code, model, final_text):
    summary = (model or {}).get('summary', '')
    evidence = (model or {}).get('evidence', [])
    raw = final_text or ''
    return {
        'verdict': verdict,
        'code': code,
        'summary': summary,
        'evidence': evidence,
        'verdict_raw': raw[-2000:],
    }


def resolve_verdict(events, gate_spec, cwd=None):
    """由事件流 + 门禁声明判定最终 verdict（PRD §8.3 完整流程）。

    v1.5.0 P3 · D20：文本结论 need_human 归一为 fail（verdict_raw 保留原文本，
    "等人工"的唯一合法来源收敛到 traveler_ask_human 的结构化 attention）；
    VERDICT_UNPARSABLE 只在"无工具、无 JSON"时出现。

    Returns dict {verdict, code, summary, evidence, verdict_raw}。
    """
    final_text = extract_final_text(events)
    model = parse_model_verdict(final_text) if final_text is not None else None

    if _runnable_gates(gate_spec):
        gate_result, _detail = run_gate(gate_spec, cwd)
        if gate_result == 'pass':
            return _build_verdict('pass', None, model, final_text)
        if gate_result == 'fail':
            return _build_verdict('fail', 'GATE_OVERRIDDEN', model, final_text)
        # 门禁无法执行 → 取模型自评
        if model is not None:
            return _normalized(model, final_text, code='GATE_UNAVAILABLE')
        code = 'FINAL_MISSING' if final_text is None else 'VERDICT_UNPARSABLE'
        return _build_verdict('fail', code, None, final_text)

    # 无门禁 → 模型自评为唯一依据
    if final_text is None:
        return _build_verdict('fail', 'FINAL_MISSING', None, None)
    if model is None:
        return _build_verdict('fail', 'VERDICT_UNPARSABLE', None, final_text)
    return _normalized(model, final_text)


def _normalized(model, final_text, code=None):
    """D20：模型自评 need_human → fail（NEED_HUMAN_NORMALIZED），其余原样。"""
    if model['verdict'] == 'need_human':
        return _build_verdict('fail', 'NEED_HUMAN_NORMALIZED', model, final_text)
    return _build_verdict(model['verdict'], code, model, final_text)


def resolve_jump(current_step, verdict, route):
    """由 verdict + 路线 on 表决定去向（R2.4）。

    Returns ('step', to_step) | ('pause', None) | ('done', None)。
    """
    steps = (route or {}).get('steps', []) or []
    step_def = None
    for s in steps:
        if s.get('id') == current_step:
            step_def = s
            break
    if step_def is None:
        return 'done', None

    on = step_def.get('on') or {}
    target = on.get(verdict)
    step_ids = [s.get('id') for s in steps]
    if target == 'pause':
        return 'pause', None
    if target == 'done':
        return 'done', None
    if target in step_ids:
        return 'step', target

    # 缺省回退（PRD §7.3：fail/rework 缺省回退上一道制作工序）
    if verdict in ('fail', 'rework'):
        prev = _previous_make(step_def, steps)
        if prev:
            return 'step', prev
    if verdict == 'need_human':
        return 'pause', None
    if verdict == 'pass':
        return 'done', None
    return 'done', None


def _previous_make(step_def, steps):
    """找当前工序之前最近一道「制作」工序，用于缺省回退。"""
    idx = None
    for i, s in enumerate(steps):
        if s.get('id') == step_def.get('id'):
            idx = i
            break
    if idx is None:
        return None
    for prev in reversed(steps[:idx]):
        if prev.get('type') == '制作':
            return prev.get('id')
    return None
