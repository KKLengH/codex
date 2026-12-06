"""结构词 / 表头词：不能当研究关键词。

名单型文档的正文经常是表头拼接（「项目名称 | 张三 | 北京大学」），
通用分词会把「项目」「名称」「类别」抬成最高频词。这些词没有研究主题含义。
"""
from __future__ import annotations

SCHEMA_DENY = set("""
项目 名称 课题 大学 学院 学校 高校 院校 招标
一般项目 重点项目 青年项目 重大项目 重大招标 招标项目 重大招标项目
项目名称 课题名称 项目类别 项目类型 项目负责人
负责人 申请人 主持人 申报人 工作单位 依托单位 主管单位
所在单位 责任单位 承担单位 序号 批准号 立项 名单
类别 类型 学科 门类 规划 社科 拟立项 编号 题目
""".split())

PROJECT_TYPE_PREFIXES = {
    "一般", "重点", "青年", "重大", "招标", "西部", "规划", "自筹",
    "委托", "面上", "专项", "思政", "后期资助", "重大招标", "重点招标",
}


def is_empty_keyword(word: str) -> bool:
    """没有实际研究主题含义的词：表头、类别标签、短的「××项目」。"""
    w = (word or "").strip()
    if not w:
        return True
    if w in SCHEMA_DENY:
        return True
    if w.endswith("项目"):
        prefix = w[:-2]
        if not prefix or prefix in PROJECT_TYPE_PREFIXES or len(w) <= 6:
            return True
    if w.endswith(("名称", "类别", "类型", "名单", "编号")) and len(w) <= 6:
        return True
    return False
