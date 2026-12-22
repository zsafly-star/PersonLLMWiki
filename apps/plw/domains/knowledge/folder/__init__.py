"""folder 域（v2.2）：/api/folders 零消费路由已裁撤，仅保留 Folder 模型供文章表外键与建表使用。"""
from .models import Folder

__all__ = ['Folder']
