"""接入插件宿主（v1.14.0）。

设计（见 task/v1.14.0.md）：

- **插件 = 目录**：`resource/plugins/<id>/plugin.json`，声明元数据、配置 schema、入口；
- **入口两种**：
  - `builtin`：宿主内注册的实现（现有公众号/网页/文档三个 adapter）；
  - `command`：外部命令，stdin 传 JSON、stdout 回 JSON，超时与失败由宿主统一兜住；
- **配置**：值 + 密钥（Fernet 加密）存 `<目录>/state.json`，GET 时密钥只回 `***`；
- **入库职责在宿主**：插件只负责"把东西取回来"（文件路径 / 字节 / Markdown），
  宿主统一调 `doc.ingest*`，所以三列语义只有一份。
"""
from .routes import plugin_bp
from .seed import ensure_seed_plugins

__all__ = ['plugin_bp', 'ensure_seed_plugins']
