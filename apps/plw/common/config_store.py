"""通用 JSON 配置存储（v1.8.0 D1）。

为 LLM / embedding 配置提供文件化存储，替代 SQLite 表（ADR 26 决策 D3）：
- 原子写：先写同目录临时文件（*.tmp），再 os.replace() 原子替换；
  Unix 上 chmod 0600（含密钥）；Windows 不强制（依赖系统 ACL）。
- 读缓存 + mtime 校验：文件未变不重复解析；写入后立即失效。
- 损坏兜底：非法 JSON 不炸应用，返回 CORRUPT 哨兵，并把损坏文件另存为 .bad-<ts>。

位置：Config.CONFIG_DIR（~/.personllmwiki/config/）。
"""
import json
import os
import tempfile
from datetime import datetime

# 损坏哨兵：read() 遇非法 JSON 返回，区别于「文件不存在」的 None。
# 调用方据此区分「缺失（可迁移/回退）」与「损坏（按空配置处理）」，见 §3.2。
CORRUPT = object()


def mask_key(key):
    """API key 掩码（与旧实现逐字一致，两份 Service 共用）。

    空 / None → ''；1–7 位 → '****'；≥8 位 → 前 4 + '****' + 后 4。
    """
    if not key:
        return ''
    if len(key) < 8:
        return '****'
    return key[:4] + '****' + key[-4:]


class ConfigStore:
    """单个 JSON 文件的读写封装。"""

    def __init__(self, path):
        self.path = path
        self._cache = None
        self._cache_mtime = None

    def exists(self):
        return os.path.isfile(self.path)

    def read(self):
        """读取并解析 JSON。

        返回：dict（正常）、None（文件不存在）、CORRUPT（非法 JSON，已另存 .bad-*）。
        """
        if self._cache is not None:
            try:
                if os.path.getmtime(self.path) == self._cache_mtime:
                    return self._cache
            except OSError:
                pass

        try:
            with open(self.path, 'r', encoding='utf-8') as f:
                raw = f.read()
        except FileNotFoundError:
            self._cache = None
            self._cache_mtime = None
            return None
        except OSError as e:
            print(f'[Config] 读取失败（非致命）: {self.path}: {e}')
            return None

        try:
            data = json.loads(raw)
        except ValueError as e:
            print(f'[Config] 配置损坏，已另存 .bad-* 并按空配置处理: {self.path}: {e}')
            self._backup_corrupt()
            self._cache = None
            self._cache_mtime = None
            return CORRUPT

        self._cache = data
        self._cache_mtime = os.path.getmtime(self.path)
        return data

    def write(self, data):
        """原子写：tmp + os.replace；Unix chmod 0600（含密钥）。"""
        d = os.path.dirname(self.path)
        os.makedirs(d, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=d, prefix='.', suffix='.tmp')
        try:
            with os.fdopen(fd, 'w', encoding='utf-8') as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            if os.name != 'nt':
                # Windows 不强制权限位；密钥保护依赖用户目录 ACL
                os.chmod(tmp, 0o600)
            os.replace(tmp, self.path)
        except Exception:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
        self._cache = data
        self._cache_mtime = os.path.getmtime(self.path)

    def _backup_corrupt(self):
        ts = datetime.now().strftime('%Y%m%d%H%M%S')
        bad = f'{self.path}.bad-{ts}'
        try:
            os.replace(self.path, bad)
        except OSError:
            pass
