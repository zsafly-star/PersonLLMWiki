"""Embedding API 配置（单例，文件化存储）。

与 chat LLM 配置独立，因为 DeepSeek 等对话模型不提供 embedding API。
支持任意 OpenAI 兼容的 embedding 服务（OpenAI / 智谱 / 阿里千问等）。

v1.8.0 D1 起，配置存到 `~/.personllmwiki/config/embedding.json`，SQLite 表仅保留
用于一次性迁移与回滚（`_migrate_from_db` / `_fallback_read_db`）。Service 签名与
返回值不变，调用方零改动。
"""
import os
from datetime import datetime
from types import SimpleNamespace

from config import Config
from extensions import db
from common.config_store import ConfigStore, CORRUPT, mask_key

_EMBEDDING_FILENAME = 'embedding.json'
# 一次性迁移守卫：进程内只迁移一次，避免重复读写 DB。
_migrated = False


class EmbeddingConfig(db.Model):
    """SQLite 侧模型（仅迁移/回滚用，业务读写已切文件）。"""
    __tablename__ = 'embedding_config'

    id = db.Column(db.Integer, primary_key=True)
    api_key = db.Column(db.String(500), default='')
    base_url = db.Column(db.String(500), default='')
    model = db.Column(db.String(100), default='text-embedding-3-small')
    is_active = db.Column(db.Boolean, default=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


def _store():
    return ConfigStore(os.path.join(Config.CONFIG_DIR, _EMBEDDING_FILENAME))


def _dt_iso(v):
    return v.isoformat() if hasattr(v, 'isoformat') else v


def _now_iso():
    return datetime.utcnow().isoformat()


def _row_to_dict(row):
    return {
        'id': row.id,
        'api_key': row.api_key or '',
        'base_url': row.base_url or '',
        'model': row.model or '',
        'is_active': bool(row.is_active),
        'created_at': _dt_iso(row.created_at),
        'updated_at': _dt_iso(row.updated_at),
    }


def _to_dict(state):
    return {
        'id': state.get('id'),
        'api_key': mask_key(state.get('api_key')),
        'base_url': state.get('base_url', ''),
        'model': state.get('model', ''),
        'is_active': bool(state.get('is_active', False)),
    }


def _to_obj(state):
    return SimpleNamespace(**state) if state else None


def _empty_state():
    now = _now_iso()
    return {
        'id': 1,
        'api_key': '',
        'base_url': '',
        'model': 'text-embedding-3-small',
        'is_active': False,
        'created_at': now,
        'updated_at': now,
        'migrated_from_db': False,
    }


def _migrate_from_db():
    """一次性迁移：DB → embedding.json。DB 有行才写文件；返回状态。"""
    row = EmbeddingConfig.query.first()
    if row:
        state = _row_to_dict(row)
        state['migrated_from_db'] = True
        _store().write(state)
        return state
    return None


def _fallback_read_db():
    """回退读 DB（json 不存在且迁移未产出文件时）。不写文件。"""
    row = EmbeddingConfig.query.first()
    if row:
        print('[Config] 配置已回落到 DB，请重跑迁移')
    return _row_to_dict(row) if row else None


def _load_state():
    """加载状态：json 优先；缺失时一次性迁移 / 回退 DB；损坏按空配置。"""
    global _migrated
    store = _store()
    if store.exists():
        data = store.read()
        if data is CORRUPT:
            return None
        if isinstance(data, dict):
            return data
        return None

    if not _migrated:
        _migrated = True
        _migrate_from_db()
        if _store().exists():
            data = _store().read()
            if data is not None and data is not CORRUPT and isinstance(data, dict):
                return data
    return _fallback_read_db()


def _ensure_state_for_write():
    """写路径：确保 json 存在（缺失/损坏先全量迁移 DB），返回当前状态。"""
    store = _store()
    if store.exists():
        data = store.read()
        if data is not None and data is not CORRUPT and isinstance(data, dict):
            return data
    # 缺失或损坏 → 先全量导出 DB（等价一次迁移），再叠加本次编辑（§3.10 Q3 / A13）
    state = _migrate_from_db()
    if state:
        return state
    store = _store()
    if store.exists():
        data = store.read()
        if data is not None and data is not CORRUPT and isinstance(data, dict):
            return data
    return _empty_state()


class EmbeddingConfigService:
    @staticmethod
    def get():
        """获取单例配置（对象，含 .api_key/.base_url/.model 属性）"""
        state = _load_state()
        return _to_obj(state)

    @staticmethod
    def get_dict():
        state = _load_state()
        return _to_dict(state) if state else None

    @staticmethod
    def get_active():
        """获取已启用的配置对象"""
        state = _load_state()
        if state and state.get('is_active'):
            return _to_obj(state)
        return None

    @staticmethod
    def save(data):
        """保存配置（upsert 单例）"""
        state = _ensure_state_for_write()

        # api_key 空串不覆盖（编辑时前端留空表示不改）
        if data.get('api_key'):
            state['api_key'] = data['api_key']
        state['base_url'] = data.get('base_url', '')
        if data.get('model'):
            state['model'] = data['model']
        state['is_active'] = bool(data.get('is_active', True))
        state['updated_at'] = _now_iso()

        _store().write(state)
        return _to_dict(state)

    @staticmethod
    def test_connection():
        """测试 embedding API 连通性"""
        config = EmbeddingConfigService.get_active()
        if not config:
            return {'success': False, 'message': '未配置 Embedding API'}

        if not config.api_key:
            return {'success': False, 'message': '未配置 API Key'}

        try:
            import openai
            kwargs = {'api_key': config.api_key}
            if config.base_url:
                kwargs['base_url'] = config.base_url

            client = openai.OpenAI(**kwargs)
            response = client.embeddings.create(
                model=config.model,
                input='测试',
            )
            dim = len(response.data[0].embedding)
            return {
                'success': True,
                'message': f'连接成功，模型: {config.model}，维度: {dim}',
            }
        except Exception as e:
            return {'success': False, 'message': str(e)}
