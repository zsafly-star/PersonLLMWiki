"""LLM Provider 配置（多配置，文件化存储）。

v1.8.0 D1 起，配置存到 `~/.personllmwiki/config/llm.json`，SQLite 表仅保留用于
一次性迁移与回滚（`_migrate_from_db` / `_fallback_read_db`）。Service 签名与
返回值不变，19 处调用方零改动。
"""
import os
from datetime import datetime
from types import SimpleNamespace

from config import Config
from extensions import db
from common.config_store import ConfigStore, CORRUPT, mask_key

_LLM_FILENAME = 'llm.json'
# 一次性迁移守卫：进程内只迁移一次，避免重复读写 DB。
_migrated = False


class LLMProviderConfig(db.Model):
    """SQLite 侧模型（仅迁移/回滚用，业务读写已切文件）。"""
    __tablename__ = 'llm_provider_config'

    id = db.Column(db.Integer, primary_key=True)
    provider = db.Column(db.String(50), nullable=False)
    name = db.Column(db.String(100), nullable=False)
    api_key = db.Column(db.String(500), default='')
    base_url = db.Column(db.String(500), default='')
    model = db.Column(db.String(100), default='')
    is_active = db.Column(db.Boolean, default=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


def _store():
    return ConfigStore(os.path.join(Config.CONFIG_DIR, _LLM_FILENAME))


def _dt_iso(v):
    return v.isoformat() if hasattr(v, 'isoformat') else v


def _now_iso():
    return datetime.utcnow().isoformat()


def _row_to_dict(row):
    return {
        'id': row.id,
        'provider': row.provider,
        'name': row.name,
        'api_key': row.api_key or '',
        'base_url': row.base_url or '',
        'model': row.model or '',
        'is_active': bool(row.is_active),
        'created_at': _dt_iso(row.created_at),
        'updated_at': _dt_iso(row.updated_at),
    }


def _to_dict(cfg):
    return {
        'id': cfg.get('id'),
        'provider': cfg.get('provider'),
        'name': cfg.get('name'),
        'api_key': mask_key(cfg.get('api_key')),
        'base_url': cfg.get('base_url', ''),
        'model': cfg.get('model', ''),
        'is_active': bool(cfg.get('is_active', False)),
        'created_at': cfg.get('created_at'),
        'updated_at': cfg.get('updated_at'),
    }


def _to_dict_with_key(cfg):
    return {
        'id': cfg.get('id'),
        'provider': cfg.get('provider'),
        'name': cfg.get('name'),
        'api_key': cfg.get('api_key', ''),
        'base_url': cfg.get('base_url', ''),
        'model': cfg.get('model', ''),
        'is_active': bool(cfg.get('is_active', False)),
    }


def _to_obj(cfg):
    return SimpleNamespace(**cfg) if cfg else None


def _empty_state():
    return {'next_id': 1, 'configs': [], 'migrated_from_db': False}


def _migrate_from_db():
    """一次性迁移：DB → llm.json。DB 有行才写文件；返回当前状态。"""
    rows = LLMProviderConfig.query.order_by(LLMProviderConfig.created_at.desc()).all()
    configs = [_row_to_dict(r) for r in rows]
    if configs:
        state = {
            'next_id': max(c['id'] for c in configs) + 1,
            'configs': configs,
            'migrated_from_db': True,
        }
        _store().write(state)
        return state
    return _empty_state()


def _fallback_read_db():
    """回退读 DB（json 不存在且迁移未产出文件时）。不写文件。"""
    rows = LLMProviderConfig.query.order_by(LLMProviderConfig.created_at.desc()).all()
    if rows:
        print('[Config] 配置已回落到 DB，请重跑迁移')
    configs = [_row_to_dict(r) for r in rows]
    return {'next_id': max([c['id'] for c in configs] or [0]) + 1,
            'configs': configs, 'migrated_from_db': False}


def _load_state():
    """加载状态：json 优先；缺失时一次性迁移 / 回退 DB；损坏按空配置。"""
    global _migrated
    store = _store()
    if store.exists():
        data = store.read()
        if data is CORRUPT:
            return None
        if isinstance(data, dict) and isinstance(data.get('configs'), list):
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
    if state['configs']:
        return state
    store = _store()
    if store.exists():
        data = store.read()
        if data is not None and data is not CORRUPT and isinstance(data, dict):
            return data
    return _empty_state()


def _write_state(state):
    _store().write(state)


class LLMConfigService:
    @staticmethod
    def get_all():
        state = _load_state()
        if not state:
            return []
        return [_to_dict(c) for c in state['configs']]

    @staticmethod
    def get_by_id(config_id):
        state = _load_state()
        if not state:
            return None
        cfg = next((c for c in state['configs'] if c['id'] == config_id), None)
        return _to_dict_with_key(cfg) if cfg else None

    @staticmethod
    def get_active():
        state = _load_state()
        if not state:
            return None
        cfg = next((c for c in state['configs'] if c.get('is_active')), None)
        return _to_obj(cfg)

    @staticmethod
    def create(data):
        state = _ensure_state_for_write()
        if data.get('is_active'):
            for c in state['configs']:
                c['is_active'] = False
        now = _now_iso()
        new_cfg = {
            'id': state['next_id'],
            'provider': data.get('provider'),
            'name': data.get('name', ''),
            'api_key': data.get('api_key', ''),
            'base_url': data.get('base_url', ''),
            'model': data.get('model', ''),
            'is_active': bool(data.get('is_active', False)),
            'created_at': now,
            'updated_at': now,
        }
        state['next_id'] += 1
        state['configs'].insert(0, new_cfg)
        _write_state(state)
        return _to_dict(new_cfg)

    @staticmethod
    def update(config_id, data):
        state = _ensure_state_for_write()
        cfg = next((c for c in state['configs'] if c['id'] == config_id), None)
        if not cfg:
            return None
        if data.get('is_active'):
            for c in state['configs']:
                c['is_active'] = False
        for field in ['provider', 'name', 'api_key', 'base_url', 'model', 'is_active']:
            if field in data:
                cfg[field] = data[field]
        cfg['updated_at'] = _now_iso()
        _write_state(state)
        return _to_dict(cfg)

    @staticmethod
    def delete(config_id):
        state = _ensure_state_for_write()
        cfg = next((c for c in state['configs'] if c['id'] == config_id), None)
        if not cfg:
            return False
        state['configs'] = [c for c in state['configs'] if c['id'] != config_id]
        _write_state(state)
        return True

    @staticmethod
    def test_connection(config_id):
        state = _load_state()
        cfg = next((c for c in state['configs'] if c['id'] == config_id), None) if state else None
        if not cfg:
            return {'success': False, 'message': '配置不存在'}

        from common.llm import LLMService
        try:
            kwargs = {}
            if cfg['api_key']:
                kwargs['api_key'] = cfg['api_key']
            if cfg['base_url']:
                kwargs['base_url'] = cfg['base_url']

            adapter = LLMService.get_adapter(cfg['provider'], **kwargs)
            model = cfg['model'] or adapter.get_models()[0]
            result = adapter.chat(
                [{'role': 'user', 'content': '请回复"连接成功"'}],
                model=model
            )
            # chat() 可能返回 ChatCompletionMessage 对象（含 tool_calls），
            # 取 .content 字符串用于 JSON 序列化
            if hasattr(result, 'content'):
                result = result.content
            return {'success': True, 'message': result}
        except Exception as e:
            return {'success': False, 'message': str(e)}
