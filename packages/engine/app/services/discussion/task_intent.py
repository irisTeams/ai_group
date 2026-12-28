"""The selected task changes the criteria. Each stage keeps its own output contract."""
from datetime import date
from typing import Literal

TaskIntent = Literal["decision", "quick", "research", "planning"]

_CRITERIA = {
    "decision": "决策建议：区分硬约束与偏好，统一单位和时间范围，计入必需的额外成本。",
    "quick": "快速回答：聚焦最影响判断的一点，不扩展无关背景。",
    "research": "资料调研：核对原始出处、日期和适用范围。区分冲突与缺证，未检索不可声称联网核实。",
    "planning": "项目规划：以当前目标和进展为准，核对约束变化对旧方案的影响，保留已完成事项。",
}

_FINAL = {
    "research": "明确哪些结论有证据，关键缺口怎样查证。",
    "planning": "指出保留或调整的步骤、当前可做的下一步和复盘条件。",
}


def task_instructions(intent: str | None, *, stage: str, run_date: date | None) -> str:
    lines = []
    if run_date:
        lines.append(f"本轮本地日期 {run_date.isoformat()}，用户指定的日期优先。")
    if intent in _CRITERIA:
        lines.append(_CRITERIA[intent])
        if stage in {"chat", "aggregation"} and intent in _FINAL:
            lines.append(_FINAL[intent])
    return "".join("\n" + line for line in lines)
