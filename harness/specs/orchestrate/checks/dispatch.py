from spec_runtime.api import CheckContext, Finding

# §3.1 示例 3：task 对象长度上限（终稿未给数字；此常量见包内 check 与测试）
MAX_GOAL_LEN = 4_000
MAX_INSTRUCTIONS_LEN = 20_000
MAX_ACCEPTANCE_LEN = 4_000
MAX_FOCUS_PATH_LEN = 500
MAX_FOCUS_PATHS = 50


def task_well_formed(ctx: CheckContext) -> list[Finding]:
    submit = ctx.submit or {}
    task = submit.get("task")
    if task is None:
        return []
    if not isinstance(task, dict):
        return [Finding("task_malformed", "block", "task 必须是对象")]
    findings: list[Finding] = []
    goal = task.get("goal")
    if not isinstance(goal, str) or not goal.strip():
        findings.append(Finding("task_malformed", "block", "task.goal 必填且为非空字符串"))
    elif len(goal) > MAX_GOAL_LEN:
        findings.append(Finding("task_malformed", "block", f"task.goal 超过 {MAX_GOAL_LEN} 字符"))
    instructions = task.get("instructions")
    if instructions is not None:
        if not isinstance(instructions, str):
            findings.append(Finding("task_malformed", "block", "task.instructions 必须是字符串"))
        elif len(instructions) > MAX_INSTRUCTIONS_LEN:
            findings.append(Finding("task_malformed", "block", f"task.instructions 超过 {MAX_INSTRUCTIONS_LEN} 字符"))
    acceptance = task.get("acceptance")
    if acceptance is not None:
        if not isinstance(acceptance, str):
            findings.append(Finding("task_malformed", "block", "task.acceptance 必须是字符串"))
        elif len(acceptance) > MAX_ACCEPTANCE_LEN:
            findings.append(Finding("task_malformed", "block", f"task.acceptance 超过 {MAX_ACCEPTANCE_LEN} 字符"))
    focus = task.get("focus_paths")
    if focus is not None:
        if not isinstance(focus, list):
            findings.append(Finding("task_malformed", "block", "task.focus_paths 必须是数组"))
        elif len(focus) > MAX_FOCUS_PATHS:
            findings.append(Finding("task_malformed", "block", f"task.focus_paths 最多 {MAX_FOCUS_PATHS} 项"))
        else:
            for i, item in enumerate(focus):
                if not isinstance(item, str) or not item.strip():
                    findings.append(Finding("task_malformed", "block", f"task.focus_paths[{i}] 必须为非空字符串"))
                elif len(item) > MAX_FOCUS_PATH_LEN:
                    findings.append(Finding("task_malformed", "block", f"task.focus_paths[{i}] 超过 {MAX_FOCUS_PATH_LEN} 字符"))
    return findings