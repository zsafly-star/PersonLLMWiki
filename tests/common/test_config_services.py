"""LLM / Embedding 配置服务迁移与回滚测试（v1.8.0 D1）。

覆盖：一次性迁移（DB → json）、幂等、掩码一致、回退读 DB、写路径回退（A13）、
get_active 返回对象（保留属性访问）。
"""
import json
import os

import pytest


@pytest.fixture
def cfg_app(tmp_path, monkeypatch):
    """隔离 Flask app + 内存 DB；CONFIG_DIR / INSTANCE_PATH 指向 tmp_path。"""
    from flask import Flask
    from extensions import db
    from config import Config

    monkeypatch.setattr(Config, 'CONFIG_DIR', str(tmp_path / 'config'))
    monkeypatch.setattr(Config, 'INSTANCE_PATH', str(tmp_path / 'instance'))

    app = Flask(__name__)
    app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///:memory:'
    app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
    db.init_app(app)

    # 导入模型使 create_all 建全量表
    from common.llm_config import LLMProviderConfig  # noqa: F401
    from common.embedding_config import EmbeddingConfig  # noqa: F401

    # 重置一次性迁移守卫，隔离用例
    import common.llm_config as llm_config
    import common.embedding_config as embedding_config
    llm_config._migrated = False
    embedding_config._migrated = False

    with app.app_context():
        db.create_all()
        yield app
        db.session.remove()
        db.drop_all()


def _config_dir(tmp_path):
    return tmp_path / 'config'


def _seed_llm(app, **overrides):
    from extensions import db
    from common.llm_config import LLMProviderConfig
    with app.app_context():
        c = LLMProviderConfig(
            provider=overrides.get('provider', 'openai'),
            name=overrides.get('name', 'gpt'),
            api_key=overrides.get('api_key', 'sk-1234567890abcdef'),
            base_url=overrides.get('base_url', 'https://api.openai.com'),
            model=overrides.get('model', 'gpt-4'),
            is_active=overrides.get('is_active', True),
        )
        db.session.add(c)
        db.session.commit()


def _seed_embedding(app, **overrides):
    from extensions import db
    from common.embedding_config import EmbeddingConfig
    with app.app_context():
        c = EmbeddingConfig(
            api_key=overrides.get('api_key', 'sk-abcdef1234567890'),
            base_url=overrides.get('base_url', 'https://api.openai.com'),
            model=overrides.get('model', 'text-embedding-3-small'),
            is_active=overrides.get('is_active', True),
        )
        db.session.add(c)
        db.session.commit()


class TestLLMMigration:
    def test_migrates_db_to_json(self, tmp_path, cfg_app):
        _seed_llm(cfg_app)

        from common.llm_config import LLMConfigService
        configs = LLMConfigService.get_all()

        assert len(configs) == 1
        assert configs[0]['provider'] == 'openai'
        assert configs[0]['name'] == 'gpt'
        # 掩码后的 key（前 4 + **** + 后 4）
        assert configs[0]['api_key'] == 'sk-1****cdef'
        assert configs[0]['base_url'] == 'https://api.openai.com'
        assert configs[0]['is_active'] is True

        raw = json.loads((_config_dir(tmp_path) / 'llm.json').read_text(encoding='utf-8'))
        assert raw['migrated_from_db'] is True
        assert len(raw['configs']) == 1
        assert raw['configs'][0]['api_key'] == 'sk-1234567890abcdef'  # 文件内明文
        assert raw['next_id'] == 2

    def test_get_active_returns_object(self, tmp_path, cfg_app):
        _seed_llm(cfg_app)

        from common.llm_config import LLMConfigService
        config = LLMConfigService.get_active()

        assert config is not None
        assert config.provider == 'openai'
        assert config.api_key == 'sk-1234567890abcdef'
        assert config.base_url == 'https://api.openai.com'
        assert config.model == 'gpt-4'

    def test_migration_idempotent_no_rewrite(self, tmp_path, cfg_app):
        _seed_llm(cfg_app)

        from common.llm_config import LLMConfigService
        LLMConfigService.get_all()
        path = _config_dir(tmp_path) / 'llm.json'
        mtime1 = os.path.getmtime(str(path))

        LLMConfigService.get_all()
        assert os.path.getmtime(str(path)) == mtime1
        # 无 .tmp 残留
        assert [f for f in os.listdir(str(_config_dir(tmp_path))) if f.endswith('.tmp')] == []


class TestLLMFallback:
    def test_delete_json_falls_back_to_db(self, tmp_path, cfg_app):
        _seed_llm(cfg_app)
        from common.llm_config import LLMConfigService
        LLMConfigService.get_all()  # 触发迁移

        # 删除 json → 回落读 DB（旧值恢复）
        (_config_dir(tmp_path) / 'llm.json').unlink()
        from common.llm_config import LLMConfigService as Svc
        configs = Svc.get_all()

        assert len(configs) == 1
        assert configs[0]['provider'] == 'openai'
        assert configs[0]['api_key'] == 'sk-1****cdef'

    def test_write_fallback_keeps_db_original(self, tmp_path, cfg_app):
        """A13：删 config/ → 新建一条 → 新 json 含 DB 原有 + 新建。"""
        _seed_llm(cfg_app)
        from common.llm_config import LLMConfigService
        LLMConfigService.get_all()  # 触发迁移

        # 删掉整个 config/（模拟用户手删）
        import shutil
        shutil.rmtree(str(_config_dir(tmp_path)))

        # 新建一条（写路径应先导出 DB 原有，再叠加新建）
        created = LLMConfigService.create({
            'provider': 'anthropic',
            'name': 'claude',
            'api_key': 'sk-claude-00000000',
            'base_url': 'https://api.anthropic.com',
            'model': 'claude-3-sonnet',
            'is_active': True,
        })

        assert created['provider'] == 'anthropic'

        raw = json.loads((_config_dir(tmp_path) / 'llm.json').read_text(encoding='utf-8'))
        assert len(raw['configs']) == 2
        providers = {c['provider'] for c in raw['configs']}
        assert providers == {'openai', 'anthropic'}


class TestEmbeddingMigration:
    def test_migrates_db_to_json(self, tmp_path, cfg_app):
        _seed_embedding(cfg_app)

        from common.embedding_config import EmbeddingConfigService
        cfg = EmbeddingConfigService.get_dict()

        assert cfg is not None
        assert cfg['base_url'] == 'https://api.openai.com'
        assert cfg['model'] == 'text-embedding-3-small'
        assert cfg['is_active'] is True
        assert cfg['api_key'] == 'sk-a****7890'

        raw = json.loads((_config_dir(tmp_path) / 'embedding.json').read_text(encoding='utf-8'))
        assert raw['migrated_from_db'] is True
        assert raw['api_key'] == 'sk-abcdef1234567890'

    def test_get_active_returns_object(self, tmp_path, cfg_app):
        _seed_embedding(cfg_app)

        from common.embedding_config import EmbeddingConfigService
        cfg = EmbeddingConfigService.get_active()

        assert cfg is not None
        assert cfg.api_key == 'sk-abcdef1234567890'
        assert cfg.base_url == 'https://api.openai.com'
        assert cfg.model == 'text-embedding-3-small'

    def test_delete_json_falls_back_to_db(self, tmp_path, cfg_app):
        _seed_embedding(cfg_app)
        from common.embedding_config import EmbeddingConfigService
        EmbeddingConfigService.get_dict()  # 触发迁移

        (_config_dir(tmp_path) / 'embedding.json').unlink()
        from common.embedding_config import EmbeddingConfigService as Svc
        cfg = Svc.get_dict()

        assert cfg is not None
        assert cfg['model'] == 'text-embedding-3-small'


class TestEmbeddingSave:
    def test_save_upserts_and_does_not_overwrite_blank_key(self, tmp_path, cfg_app):
        _seed_embedding(cfg_app)
        from common.embedding_config import EmbeddingConfigService
        EmbeddingConfigService.get_dict()  # 触发迁移

        # api_key 留空 = 不改，只改 model/base_url
        EmbeddingConfigService.save({
            'api_key': '',
            'base_url': 'https://api.openai.com/v2',
            'model': 'text-embedding-3-large',
            'is_active': True,
        })

        raw = json.loads((_config_dir(tmp_path) / 'embedding.json').read_text(encoding='utf-8'))
        assert raw['api_key'] == 'sk-abcdef1234567890'  # 未被空串覆盖
        assert raw['base_url'] == 'https://api.openai.com/v2'
        assert raw['model'] == 'text-embedding-3-large'


class TestMaskConsistency:
    def test_llm_and_embedding_mask_identical(self):
        from common.llm_config import _to_dict as llm_to_dict
        from common.embedding_config import _to_dict as emb_to_dict

        key = 'sk-1234567890abcdef'
        llm_cfg = {'id': 1, 'provider': 'openai', 'name': 'x', 'api_key': key,
                   'base_url': '', 'model': '', 'is_active': True,
                   'created_at': None, 'updated_at': None}
        emb_cfg = {'id': 1, 'api_key': key, 'base_url': '', 'model': '',
                   'is_active': True}

        assert llm_to_dict(llm_cfg)['api_key'] == emb_to_dict(emb_cfg)['api_key'] == 'sk-1****cdef'
