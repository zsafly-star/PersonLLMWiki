"""config_store 单元测试（v1.8.0 D1）。

覆盖：掩码三档、原子写、读缓存 + mtime、损坏兜底（.bad-*）、文件不存在。
"""
import json
import os

from common.config_store import ConfigStore, CORRUPT, mask_key


class TestMaskKey:
    def test_empty_and_none(self):
        assert mask_key(None) == ''
        assert mask_key('') == ''

    def test_short_key(self):
        assert mask_key('a') == '****'
        assert mask_key('abcdefg') == '****'  # 7 位

    def test_long_key(self):
        assert mask_key('abcdefgh') == 'abcd****efgh'  # 8 位
        assert mask_key('sk-1234567890abcdef') == 'sk-1****cdef'


class TestConfigStore:
    def test_roundtrip(self, tmp_path):
        p = tmp_path / 'llm.json'
        store = ConfigStore(str(p))
        store.write({'a': 1, 'b': 'x'})
        assert store.read() == {'a': 1, 'b': 'x'}
        assert json.loads(p.read_text(encoding='utf-8')) == {'a': 1, 'b': 'x'}

    def test_missing_returns_none(self, tmp_path):
        store = ConfigStore(str(tmp_path / 'nope.json'))
        assert store.read() is None
        assert store.exists() is False

    def test_corrupt_backs_up_and_returns_corrupt(self, tmp_path):
        p = tmp_path / 'llm.json'
        p.write_text('{ not valid json', encoding='utf-8')
        store = ConfigStore(str(p))

        assert store.read() is CORRUPT
        # 原文件被另存为 .bad-<ts>
        bads = [f for f in os.listdir(str(tmp_path)) if f.startswith('llm.json.bad-')]
        assert len(bads) == 1
        assert not p.exists()

    def test_atomic_write_no_partial_file(self, tmp_path, monkeypatch):
        p = tmp_path / 'llm.json'
        store = ConfigStore(str(p))
        store.write({'a': 1})

        def _boom(src, dst):
            raise OSError('模拟写一半失败')

        monkeypatch.setattr(os, 'replace', _boom)
        try:
            store.write({'b': 2})
        except OSError:
            pass

        # 目标文件仍是旧值，且无 .tmp 残留
        assert store.read() == {'a': 1}
        leftovers = [f for f in os.listdir(str(tmp_path)) if f.endswith('.tmp')]
        assert leftovers == []

    def test_cache_invalidation_on_external_change(self, tmp_path):
        p = tmp_path / 'llm.json'
        store = ConfigStore(str(p))
        store.write({'v': 1})
        assert store.read() == {'v': 1}

        # 外部直接改写 → mtime 变化 → 缓存失效
        p.write_text(json.dumps({'v': 2}), encoding='utf-8')
        # 显式推进 mtime，确保与缓存记录的 mtime 不同（Windows 下短间隔可能同 tick）
        st = os.stat(p)
        os.utime(p, (st.st_atime, st.st_mtime + 10))
        assert store.read() == {'v': 2}
