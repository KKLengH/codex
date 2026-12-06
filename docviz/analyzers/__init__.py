"""分析管线各模块：每个模块独立可失败，失败只影响对应报告区块。"""

from .stats import basic_stats
from .keywords import keywords_and_cloud
from .phrases import key_phrases
from .entities import extract_entities
from .sentiment import sentiment_analysis
from .readability import readability
from .topics import topic_distribution
from .timeline import build_timeline
from .llm_summary import llm_summary
from .llm_narrate import narrate_findings

__all__ = [
    "basic_stats",
    "keywords_and_cloud",
    "key_phrases",
    "extract_entities",
    "sentiment_analysis",
    "readability",
    "topic_distribution",
    "build_timeline",
    "llm_summary",
    "narrate_findings",
]
