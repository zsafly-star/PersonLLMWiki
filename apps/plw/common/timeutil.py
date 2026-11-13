"""统一时间助手（v1.8.1 E0 · O51）。

替代 Python 3.12+ 弃用的 utcnow 取值方式，保持 naive UTC 语义不变，
避免 tz-aware 破坏既有 DB 值比较/序列化。
"""

from datetime import datetime, timezone


def utcnow() -> datetime:
    """返回 naive UTC 时间，与弃用的 utcnow 同语义。"""
    return datetime.now(timezone.utc).replace(tzinfo=None)
