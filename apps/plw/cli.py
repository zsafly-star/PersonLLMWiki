"""PLW 命令行入口（v1.10.0 P4）。

刻意**不走 bootstrap**：不开调度器、不起内置 MCP。
只用 Config + db，因此可以在安装版运行的同时安全地在隔离数据目录里跑。

用法（工作目录 apps/plw）：
    python cli.py reindex [--no-prune]
    python cli.py import-wechat <url>
"""
import argparse
import sys


def _build_app():
    from flask import Flask

    from config import Config
    from extensions import db

    app = Flask('plw-cli')
    app.config.from_object(Config)
    db.init_app(app)

    # 让 create_all 认识所有表（新增模型记得加到这里）
    from domains.knowledge.artifact.models import Artifact, ArtifactDerived  # noqa: F401
    from domains.knowledge.wiki.models import WikiPage  # noqa: F401

    with app.app_context():
        db.create_all()
    return app


def cmd_reindex(args):
    from domains.knowledge.artifact import index as artifact_index

    result = artifact_index.reindex(prune=not args.no_prune)
    print(f"reindex: created={result['created']} updated={result['updated']} "
          f"pruned={result['pruned']} total={result['total']}")
    return 0


def cmd_import_wechat(args):
    return _run_import(args, 'wechat')


def cmd_import_web(args):
    return _run_import(args, 'web')


def _run_import(args, kind):
    from domains.knowledge.artifact.ingest import IngestError, ingest_web, ingest_wechat

    ingest = ingest_wechat if kind == 'wechat' else ingest_web
    try:
        result = ingest(url=args.url)
    except IngestError as exc:
        print(f'导入失败: {exc}')
        return 2
    print(f"artifact: {result['id']}  status={result['status']}")
    print(f"title   : {result['title']}")
    if result['article_rel']:
        print(f"article : {result['article_rel']}")
    for err in result['errors']:
        print(f"  ! {err}")
    return 0


def main(argv=None):
    try:
        sys.stdout.reconfigure(encoding='utf-8')
    except (AttributeError, ValueError):
        pass

    parser = argparse.ArgumentParser(prog='plw', description='PersonLLMWiki 命令行')
    sub = parser.add_subparsers(dest='cmd', required=True)

    p_re = sub.add_parser('reindex', help='从 resource/artifacts 重建产物索引')
    p_re.add_argument('--no-prune', action='store_true', help='不删除目录已消失的行')
    p_re.set_defaults(func=cmd_reindex)

    p_imp = sub.add_parser('import-wechat', help='导入一篇公众号文章（快照 + 派生文本）')
    p_imp.add_argument('url')
    p_imp.set_defaults(func=cmd_import_wechat)

    p_web = sub.add_parser('import-web', help='导入一个网页快照（快照 + 派生文本）')
    p_web.add_argument('url')
    p_web.set_defaults(func=cmd_import_web)

    args = parser.parse_args(argv)
    app = _build_app()
    with app.app_context():
        return args.func(args)


if __name__ == '__main__':
    raise SystemExit(main())
