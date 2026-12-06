"""图表生成规划层：文档 → 事实 → 结论 → 图表。

与"固定模板套图表"的根本区别在于：
分析维度、指标口径、图表类型全部由文档内容反推得出，
每份文档产出的图表数量与种类可以不同。
"""

from .records import RecordSet, build_recordsets
from .textrecords import build_text_recordsets
from .findings import Finding, build_findings, build_chart_plan
from .chartspec import spec_to_table

__all__ = [
    "RecordSet",
    "build_recordsets",
    "build_text_recordsets",
    "Finding",
    "build_findings",
    "build_chart_plan",
    "spec_to_table",
]
