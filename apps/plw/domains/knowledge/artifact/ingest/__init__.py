"""产物接入器（v1.10.0 P5 / v1.12.0 网页 / v1.13.0 文档）：一个格式一个模块，只产出一个产物。

新增格式时照 `wechat.py` / `web.py` / `doc.py` 的三段式：fetch → parse → ingest，
公共零件放 `_shared.py`，**不要**在 routes 里写格式细节。
"""
from ._shared import IngestError
from .doc import ingest as ingest_document
from .web import ingest as ingest_web
from .wechat import ingest as ingest_wechat

__all__ = ['IngestError', 'ingest_wechat', 'ingest_web', 'ingest_document']
