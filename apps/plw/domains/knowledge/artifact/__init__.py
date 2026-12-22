"""产物域（v1.10.0 P4）。

一句话：**文件是真源，DB 是投影**。

    resource/artifacts/<id>/
        meta.json          # 三列：原始件 / 派生件 / 来源（唯一可重建的入口）
        original.html      # 原始件，写完不再改（快照语义）
        text.md            # 派生：正文
        img/<n>.<ext>      # 派生：本地化后的图片

`plw reindex` 只读这些目录重建 DB；删库不丢东西。
"""
from .routes import artifact_bp

__all__ = ['artifact_bp']
