import io
import zipfile

import pytest
from flask import Flask

from common import skill_import as importer, skill_loader
from config import Config
from domains.shell.hub import hub_bp


class _FakeResponse:
    def __init__(self, content, content_type='application/zip', status_code=200):
        self.status_code = status_code
        self.headers = {
            'Content-Type': content_type,
            'Content-Length': str(len(content)),
        }
        self._content = content

    def iter_content(self, chunk_size=64 * 1024):
        for i in range(0, len(self._content), chunk_size):
            yield self._content[i:i + chunk_size]

    def close(self):
        pass


def _zip_bytes(entries):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as zf:
        for name, content in entries.items():
            zf.writestr(name, content)
    return buf.getvalue()


@pytest.fixture
def isolated_skills(tmp_path, monkeypatch):
    skills_dir = tmp_path / 'shared' / 'skills'
    skills_dir.mkdir(parents=True)
    monkeypatch.setattr(Config, 'SKILLS_DIR', str(skills_dir))
    return skills_dir


def test_resolve_skillhub_page_url():
    url, meta = importer.resolve_skill_download_url('https://skillhub.cn/skills/demo-skill')
    assert url == 'https://api.skillhub.cn/api/v1/download?slug=demo-skill'
    assert meta == {'slug': 'demo-skill'}

    url2, _ = importer.resolve_skill_download_url(
        'https://skillhub.tencent.com/skills/demo-skill?namespace=team'
    )
    assert url2 == 'https://api.skillhub.cn/api/v1/download?slug=demo-skill&namespace=team'

    url3, meta3 = importer.resolve_skill_download_url(
        'https://skillhub.cn/skills/user_84aa03cf/doc-to-markdown'
    )
    assert url3 == 'https://api.skillhub.cn/api/v1/download?slug=%40user_84aa03cf%2Fdoc-to-markdown'
    assert meta3 == {'slug': 'doc-to-markdown', 'namespace': 'user_84aa03cf'}


def test_resolve_rejects_invalid_url():
    with pytest.raises(importer.SkillImportError):
        importer.resolve_skill_download_url('file:///tmp/a.zip')
    with pytest.raises(importer.SkillImportError):
        importer.resolve_skill_download_url('https://skillhub.cn/not-a-skill')


def test_import_zip_from_skillhub_page(isolated_skills, monkeypatch):
    payload = _zip_bytes({
        'demo-skill/SKILL.md': '---\nname: demo-skill\ndescription: 示例技能\n---\n# Demo\n',
        'demo-skill/scripts/run.py': 'print("ok")\n',
        '__MACOSX/demo-skill/._SKILL.md': 'junk',
    })
    calls = []

    def fake_get(url, **kwargs):
        calls.append((url, kwargs))
        return _FakeResponse(payload, 'application/zip')

    monkeypatch.setattr(importer.requests, 'get', fake_get)

    result = importer.import_skill_from_url('https://skillhub.cn/skills/demo-skill')

    assert calls[0][0] == 'https://api.skillhub.cn/api/v1/download?slug=demo-skill'
    assert result['name'] == 'demo-skill'
    assert result['kind'] == 'dir'
    assert result['imported'] is True
    installed = isolated_skills / 'demo-skill'
    assert (installed / 'SKILL.md').is_file()
    assert (installed / 'scripts' / 'run.py').read_text(encoding='utf-8') == 'print("ok")\n'
    assert not (installed / '__MACOSX').exists()
    assert skill_loader.get_skill_entry('demo-skill') is not None

    with pytest.raises(FileExistsError):
        importer.import_skill_from_url('https://skillhub.cn/skills/demo-skill')


def test_import_raw_markdown(isolated_skills, monkeypatch):
    text = '---\nname: raw-skill\ndescription: 直链技能\n---\n# Raw\n'
    monkeypatch.setattr(
        importer.requests,
        'get',
        lambda url, **kwargs: _FakeResponse(text.encode('utf-8'), 'text/markdown'),
    )
    result = importer.import_skill_from_url('https://example.com/demo/SKILL.md')
    assert result['name'] == 'raw-skill'
    assert result['kind'] == 'file'
    assert (isolated_skills / 'raw-skill.md').read_text(encoding='utf-8') == text
    assert skill_loader.get_skill_entry('raw-skill') is not None


def test_import_rejects_zip_slip(isolated_skills, monkeypatch):
    payload = _zip_bytes({
        'SKILL.md': '---\nname: evil\ndescription: bad\n---\n# Evil\n',
        '../escape.txt': 'oops',
    })
    monkeypatch.setattr(
        importer.requests,
        'get',
        lambda url, **kwargs: _FakeResponse(payload, 'application/zip'),
    )
    with pytest.raises(importer.SkillImportError, match='越界'):
        importer.import_skill_from_url('https://example.com/evil.zip')
    assert not (isolated_skills / 'evil').exists()


def test_import_rejects_html_page(isolated_skills, monkeypatch):
    html = b'<html><body>not a skill</body></html>'
    monkeypatch.setattr(
        importer.requests,
        'get',
        lambda url, **kwargs: _FakeResponse(html, 'text/html'),
    )
    with pytest.raises(importer.SkillImportError, match='网页'):
        importer.import_skill_from_url('https://example.com/skill')


def test_import_route_handles_success_and_errors(isolated_skills, monkeypatch):
    from domains.shell.hub import routes as hub_routes

    app = Flask(__name__)
    app.register_blueprint(hub_bp)
    client = app.test_client()

    empty = client.post('/api/hub/skills/import', json={'url': '   '})
    assert empty.get_json()['code'] == 400

    monkeypatch.setattr(
        hub_routes,
        'import_skill_from_url',
        lambda url: {
            'name': 'demo', 'entry': 'demo', 'kind': 'dir', 'path': str(isolated_skills / 'demo'),
            'files': ['SKILL.md'], 'source_url': url, 'download_url': url, 'imported': True,
        },
    )
    ok = client.post('/api/hub/skills/import', json={'url': 'https://skillhub.cn/skills/demo'})
    body = ok.get_json()
    assert body['code'] == 200
    assert body['data']['name'] == 'demo'

    monkeypatch.setattr(
        hub_routes, 'import_skill_from_url',
        lambda url: (_ for _ in ()).throw(FileExistsError('技能已存在：demo')),
    )
    conflict = client.post('/api/hub/skills/import', json={'url': 'https://skillhub.cn/skills/demo'})
    assert conflict.get_json()['code'] == 409
    assert '已存在' in conflict.get_json()['message']
