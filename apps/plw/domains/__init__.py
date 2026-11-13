"""业务域包。

v1.8.0 D2 起，业务模块按域收拢到 domains/ 下，方向规则：
domains/** 可依赖 common/**、config、extensions 与同域模块，
禁止依赖其他域 domains.<other>/**。
"""
