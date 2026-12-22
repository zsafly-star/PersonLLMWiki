"""shell 域：spa（SPA 托管与 /shell 兼容跳转）、settings（设置页）、shared（legacy island）、weather。

四者构成一个域，允许域内互引，
禁止 import 其他域（v1.8.1 E1 起 modules/ 已归域删除；v2.1 裁撤 agent 域）。
"""
