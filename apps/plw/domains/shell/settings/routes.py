from flask import Blueprint, request, redirect
from common.response import success_response, error_response
from common.llm import LLMService
from common.llm_config import LLMConfigService
from common.embedding_config import EmbeddingConfigService
from common.paths import app_dir, repo_root
import os
import sys

settings_bp = Blueprint('settings', __name__)


@settings_bp.route('/settings')
def settings():
    return redirect('/app/settings', code=302)


@settings_bp.route('/api/llm/providers', methods=['GET'])
def get_providers():
    providers = LLMService.get_provider_list()
    models = LLMService.get_all_models()
    return success_response({
        'providers': providers,
        'models': models
    })


@settings_bp.route('/api/llm/configs', methods=['GET'])
def get_llm_configs():
    configs = LLMConfigService.get_all()
    return success_response(configs)


@settings_bp.route('/api/llm/configs', methods=['POST'])
def create_llm_config():
    data = request.get_json()
    if not data or 'provider' not in data:
        return error_response('缺少 provider')

    config = LLMConfigService.create(data)
    return success_response(config, '创建成功')


@settings_bp.route('/api/llm/configs/<int:config_id>', methods=['PUT'])
def update_llm_config(config_id):
    data = request.get_json()
    config = LLMConfigService.update(config_id, data)
    if config:
        return success_response(config, '更新成功')
    return error_response('配置不存在', 404)


@settings_bp.route('/api/llm/configs/<int:config_id>', methods=['DELETE'])
def delete_llm_config(config_id):
    success = LLMConfigService.delete(config_id)
    if success:
        return success_response(None, '删除成功')
    return error_response('配置不存在', 404)


@settings_bp.route('/api/llm/configs/<int:config_id>/test', methods=['POST'])
def test_llm_config(config_id):
    result = LLMConfigService.test_connection(config_id)
    if result['success']:
        return success_response(result)
    return error_response(result['message'])


# ──────────── Embedding 配置 ────────────

@settings_bp.route('/api/embedding/config', methods=['GET'])
def get_embedding_config():
    config = EmbeddingConfigService.get_dict()
    return success_response(config)


@settings_bp.route('/api/embedding/config', methods=['POST'])
def save_embedding_config():
    data = request.get_json() or {}
    config = EmbeddingConfigService.save(data)
    return success_response(config, '保存成功')


@settings_bp.route('/api/embedding/test', methods=['POST'])
def test_embedding_config():
    result = EmbeddingConfigService.test_connection()
    if result['success']:
        return success_response(result)
    return error_response(result['message'])


# ──────────── 关于 ────────────

_VERSIONS_URL = os.getenv(
    'VERSIONS_URL',
    'https://raw.githubusercontent.com/zsafly-star/PersonLLMWiki/main/versions.json'
)


def _get_app_dir():
    """获取 app 代码目录（apps/plw/）—— 锚点上溯（app_dir 找 app.py+config.py，v1.7.0 R5d）。"""
    return app_dir(__file__)


def _get_project_root():
    """获取项目根目录（仓库根，app 的上级）—— 锚点上溯（repo_root 找 VERSION）。"""
    return repo_root(__file__)


def _get_version_file():
    """获取 VERSION 文件路径"""
    return os.path.join(_get_project_root(), 'VERSION')


def _get_current_version():
    """读取当前版本号。

    sys.frozen（安装版）时优先读打包进去的 app_version.txt（含完整构建号），
    否则回退根目录 VERSION 文件（源码/zip 部署）。
    """
    if getattr(sys, 'frozen', False):
        bases = [getattr(sys, '_MEIPASS', ''), os.path.dirname(sys.executable)]
        for base in bases:
            if not base:
                continue
            vf = os.path.join(base, 'app_version.txt')
            if os.path.isfile(vf):
                with open(vf, 'r', encoding='utf-8') as f:
                    v = f.read().strip()
                if v:
                    return v
    vf = _get_version_file()
    if os.path.isfile(vf):
        with open(vf, 'r') as f:
            return f.read().strip()
    return '0.0.0'


def _is_dev_mode():
    """是否为开发模式（存在 .git 目录）"""
    return os.path.isdir(os.path.join(_get_project_root(), '.git')) or \
           os.path.isdir(os.path.join(_get_app_dir(), '.git'))


def _is_embedded_mode():
    """是否为 embedded 运行模式"""
    return 'runtime' in os.path.dirname(sys.executable).lower()


def _check_dependencies():
    """逐个检测关键依赖是否安装（浅检测，不深度导入避免触发包内部 bug）"""
    import importlib.util
    checks = {}
    deps = [
        ('flask', 'flask'),
        ('flask_sqlalchemy', 'flask-sqlalchemy'),
        ('openai', 'openai'),
        ('requests', 'requests'),
        ('markdown', 'markdown'),
        ('jieba', 'jieba'),
        ('fitz', 'pymupdf'),
        ('fastembed', 'fastembed'),
        ('fastmcp', 'fastmcp'),
        ('rank_bm25', 'rank-bm25'),
        ('apscheduler', 'APScheduler'),
    ]
    for module, pip_name in deps:
        checks[pip_name] = importlib.util.find_spec(module) is not None
    return checks


def _get_disk_info():
    """获取磁盘剩余空间（返回 MB）"""
    try:
        import shutil as _sh
        total, used, free = _sh.disk_usage(_get_project_root())
        return {
            'total_mb': round(total / 1024 / 1024),
            'free_mb': round(free / 1024 / 1024),
        }
    except Exception:
        return None


def _get_mcp_services():
    """获取 MCP 服务清单"""
    from config import Config
    bin_dir = Config.MCP_DIR
    services = []
    if os.path.isdir(bin_dir):
        for name in sorted(os.listdir(bin_dir)):
            svc_path = os.path.join(bin_dir, name)
            if os.path.isdir(svc_path):
                has_json = os.path.isfile(os.path.join(svc_path, 'service.json'))
                services.append({'name': name, 'has_config': has_json})
    return services


@settings_bp.route('/api/settings/version', methods=['GET'])
def get_version_info():
    """返回当前版本信息和环境诊断"""
    project_root = _get_project_root()
    from config import Config
    resource_path = getattr(Config, 'RESOURCE_BASE_PATH', '') or os.path.join(project_root, 'resource')

    # 检测数据目录可写性
    data_writable = os.access(resource_path, os.W_OK) if os.path.isdir(resource_path) else None

    return success_response({
        'current': _get_current_version(),
        'python_version': '%d.%d.%d' % sys.version_info[:3],
        'python_path': sys.executable,
        'mode': 'embedded' if _is_embedded_mode() else ('dev' if _is_dev_mode() else 'standalone'),
        'versions_url': _VERSIONS_URL,
        'can_online_update': not _is_dev_mode(),
        # 环境诊断
        'dependencies': _check_dependencies(),
        'disk': _get_disk_info(),
        'data_writable': data_writable,
        'project_root': project_root,
        'mcp_services': _get_mcp_services(),
    })


# ──────────── 路径设置 ────────────

def _read_saved_resource_path():
    """读取锚点 .env 中已保存的 RESOURCE_BASE_PATH（尚未重启时可能与运行期不同）。"""
    from config import Config
    env_path = os.path.join(Config.USER_DATA_DIR, '.env')
    if not os.path.isfile(env_path):
        return ''
    try:
        with open(env_path, 'r', encoding='utf-8') as f:
            for line in f:
                s = line.strip()
                if s.startswith('RESOURCE_BASE_PATH='):
                    return s.split('=', 1)[1].strip().strip('"').strip("'")
    except OSError:
        return ''
    return ''


@settings_bp.route('/api/settings/path', methods=['GET'])
def get_path():
    """返回当前生效的资源路径 + 固定锚点目录（数据目录均在资源路径下）"""
    from config import Config
    active = getattr(Config, 'RESOURCE_BASE_PATH', '')
    saved = _read_saved_resource_path() or active
    pending = bool(saved and active and os.path.normcase(os.path.abspath(saved))
                   != os.path.normcase(os.path.abspath(active)))
    return success_response({
        'resource_path': active,
        'saved_resource_path': saved,
        'restart_required': pending,
        'data_dir': getattr(Config, 'USER_DATA_DIR', ''),
        'instance_path': getattr(Config, 'INSTANCE_PATH', ''),
        'mcp_dir': getattr(Config, 'MCP_DIR', ''),
        'skills_dir': getattr(Config, 'SKILLS_DIR', ''),
        'shared_dir': getattr(Config, 'SHARED_DIR', ''),
    })


@settings_bp.route('/api/settings/path', methods=['POST'])
def save_path():
    """保存资源路径到锚点 .env 并创建内容目录（重启后全量生效）"""
    from config import Config

    data = request.get_json(silent=True) or {}
    path = (data.get('resource_path') or '').strip()

    if not path:
        return error_response('路径不能为空')

    # 转为绝对路径
    path = os.path.abspath(path)

    # .env 固定写入用户数据目录（锚点）
    env_path = os.path.join(Config.USER_DATA_DIR, '.env')
    os.makedirs(Config.USER_DATA_DIR, exist_ok=True)

    lines = []
    found = False
    if os.path.isfile(env_path):
        with open(env_path, 'r', encoding='utf-8') as f:
            for line in f:
                if line.strip().startswith('RESOURCE_BASE_PATH='):
                    lines.append('RESOURCE_BASE_PATH=' + path + '\n')
                    found = True
                else:
                    lines.append(line)

    if not found:
        lines.append('RESOURCE_BASE_PATH=' + path + '\n')

    # 先写入临时文件再原子替换，避免文件锁定问题
    import tempfile
    tmp_fd, tmp_path = tempfile.mkstemp(dir=Config.USER_DATA_DIR, suffix='.tmp')
    try:
        with os.fdopen(tmp_fd, 'w', encoding='utf-8') as f:
            f.writelines(lines)
        os.replace(tmp_path, env_path)
    except Exception:
        try:
            os.unlink(tmp_path)
        except Exception:
            pass
        raise

    # 创建所需子目录（仅用户内容；其余数据目录在重启启动时创建/播种）
    subdirs = ['article', 'img', 'attachments', 'wiki']
    created = []
    for sub in subdirs:
        d = os.path.join(path, sub)
        os.makedirs(d, exist_ok=True)
        created.append(d)

    # 不在当前进程内热切换：数据库引擎/应用配置在启动时已快照，只切一部分会导致
    # 读写分裂（如内容写新目录、DB 仍读旧目录）。仅持久化 .env，重启后整体生效；
    # 旧目录数据不搬迁、不删除，新目录将是独立的一套数据。
    active = getattr(Config, 'RESOURCE_BASE_PATH', '')
    changed = bool(active) and os.path.normcase(os.path.abspath(path)) \
        != os.path.normcase(os.path.abspath(active))

    return success_response({
        'resource_path': path,
        'active_resource_path': active,
        'restart_required': changed,
        'created_dirs': created,
    }, '路径已保存，重启应用后生效；新目录使用独立数据，旧目录数据不会被搬迁或删除'
       if changed else '路径未变化，已确保资源目录存在')
