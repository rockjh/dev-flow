"""Example user-login business analysis content.

这些阅读层业务文案用于展示时序图、矩阵、生命线、review 和 gap 对账的形状。
不代表当前协议的完整入口分析、独立交互复核或宿主执行回执。
"""
from __future__ import annotations

from pathlib import Path

from toolkit.biz_flow_doc_generator.evidence import canonical_source_hash, digest
from toolkit.biz_flow_doc_generator.presentation import diagram_metrics

PASSWORD_MARK = "/auth/password-login"
OAUTH_MARK = "/auth/oauth2-login"


PASSWORD_PROOFS = (
    {"evidence_id": "S-app", "file": "app.py", "line": 16, "end_line": 16, "declaration_id": "app.py::app"},
    {"evidence_id": "S-login-entry", "file": "app.py", "line": 87, "end_line": 94, "declaration_id": "app.py::password_login"},
    {"evidence_id": "S-account-lookup", "file": "app.py", "line": 28, "end_line": 31, "declaration_id": "app.py::query_account_by_email"},
    {"evidence_id": "S-finish-login", "file": "app.py", "line": 76, "end_line": 83, "declaration_id": "app.py::finish_login"},
    {"evidence_id": "S-issue-session", "file": "app.py", "line": 51, "end_line": 54, "declaration_id": "app.py::issue_session"},
)

OAUTH_PROOFS = (
    {"evidence_id": "S-app", "file": "app.py", "line": 16, "end_line": 16, "declaration_id": "app.py::app"},
    {"evidence_id": "S-oauth-entry", "file": "app.py", "line": 98, "end_line": 114, "declaration_id": "app.py::oauth2_login"},
    {"evidence_id": "S-oauth-try", "file": "app.py", "line": 100, "end_line": 113, "declaration_id": "app.py::oauth2_login"},
    {"evidence_id": "S-oauth-exchange", "file": "app.py", "line": 41, "end_line": 44, "declaration_id": "app.py::exchange_oauth_code"},
    {"evidence_id": "S-oauth-userinfo", "file": "app.py", "line": 47, "end_line": 48, "declaration_id": "app.py::read_oauth_userinfo"},
    {"evidence_id": "S-oauth-account", "file": "app.py", "line": 61, "end_line": 73, "declaration_id": "app.py::load_or_create_account"},
    {"evidence_id": "S-oauth-query", "file": "app.py", "line": 28, "end_line": 31, "declaration_id": "app.py::query_account_by_email"},
    {"evidence_id": "S-oauth-write", "file": "app.py", "line": 34, "end_line": 38, "declaration_id": "app.py::write_account"},
    {"evidence_id": "S-oauth-finish", "file": "app.py", "line": 76, "end_line": 83, "declaration_id": "app.py::finish_login"},
    {"evidence_id": "S-oauth-session", "file": "app.py", "line": 51, "end_line": 54, "declaration_id": "app.py::issue_session"},
)

# 逐项 gap 对账按冻结证据所在位置绑定，避免复制事实或用套话关闭缺口。
PASSWORD_GAP_NOTES = {
    ("app.py", 29): ("resolved", "账号查询命中时返回账号、未命中时返回空值；两条出口都由登录入口接住，不会合并到后续会话写入。"),
    ("app.py", 90): ("resolved", "账号不存在时入口直接返回未认证结果并结束本次登录，不再比对密码或建立会话。"),
    ("app.py", 92): ("resolved", "密码不匹配时入口直接返回未认证结果并结束本次登录，不再建立会话。"),
    ("app.py", 77): ("resolved", "停用账号在密码校验通过后立即返回禁止登录结果，不登记会话记录。"),
    ("app.py", 79): ("resolved", "会话登记被异常处理包住：账号冲突时返回禁止登录结果，成功时返回成功状态和会话令牌。"),
}

OAUTH_GAP_NOTES = {
    ("app.py", 101): ("resolved", "授权码过期分支在返回结果后结束本次登录，后续授权码与状态校验不再执行。"),
    ("app.py", 102): ("resolved", "过期授权码抛出登录异常，由入口的统一异常分支接住并返回失败结果。"),
    ("app.py", 103): ("resolved", "授权服务不可用分支结束本次登录，不再读取提供方身份。"),
    ("app.py", 104): ("resolved", "服务不可用抛出登录异常，由入口异常分支接住并返回失败结果。"),
    ("app.py", 105): ("resolved", "状态参数不匹配分支结束本次登录，不进入授权码兑换。"),
    ("app.py", 106): ("resolved", "状态不匹配抛出登录异常，由入口异常分支接住并返回失败结果。"),
    ("app.py", 42): ("resolved", "回调地址不匹配时授权码兑换直接结束，不返回访问令牌。"),
    ("app.py", 43): ("resolved", "回调地址不匹配抛出登录异常，沿调用方异常分支返回。"),
    ("app.py", 108): ("resolved", "提供方令牌无效分支结束本次登录，不读取用户身份。"),
    ("app.py", 109): ("resolved", "提供方令牌无效抛出登录异常，由入口异常分支接住并返回失败结果。"),
    ("app.py", 29): ("resolved", "账号查询命中时返回账号、未命中时返回空值；两条出口都由账号绑定流程接住。"),
    ("app.py", 64): ("resolved", "账号已存在时按新建绑定要求决定返回已有账号还是结束本次登录。"),
    ("app.py", 65): ("resolved", "已有账号且要求新建绑定时结束本次登录，不写入账号记录。"),
    ("app.py", 66): ("resolved", "重复绑定抛出登录异常，由入口异常分支接住并返回失败结果。"),
    ("app.py", 35): ("resolved", "账号记录已存在时终止写入并结束本次绑定。"),
    ("app.py", 36): ("resolved", "重复账号记录抛出登录异常，沿调用方异常分支返回。"),
    ("app.py", 100): ("resolved", "入口以统一异常处理接住授权与绑定阶段的登录异常，并返回对应失败结果。"),
    ("app.py", 77): ("resolved", "停用账号在会话登记前立即返回禁止登录结果，不登记会话记录。"),
    ("app.py", 79): ("resolved", "会话登记被异常处理包住：账号冲突时返回禁止登录结果，成功时返回成功状态和会话令牌。"),
}

FULL_DIAGRAM = """sequenceDiagram
autonumber
%% evidence:S-login-entry
actor C as HTTP 客户端
activate C
%% evidence:S-login-entry
%% evidence:S-app
participant E as app
%% evidence:S-account-lookup
%% evidence:S-login-entry
C->>E: 提交账号邮箱与登录密码
activate E
%% evidence:S-account-lookup
E->>E: 查询 ACCOUNTS_TABLE<br/>（进程内账号集合）
%% evidence:S-account-lookup
E-->>E: 返回账号或空值
%% evidence:S-account-lookup
%% evidence:S-6114b809beb20a5b4731
%% evidence:S-6e9c012162122fb67310
alt 账号邮箱未注册
%% evidence:S-login-entry
E-->>C: 返回账号不存在结果
%% evidence:S-account-lookup
else 账号邮箱已注册
%% evidence:S-login-entry
E->>E: 比对登录密码
%% evidence:S-login-entry
%% evidence:S-780d14f42e62609ad913
alt 密码不匹配
%% evidence:S-login-entry
E-->>C: 返回密码错误结果
%% evidence:S-login-entry
else 密码匹配
%% evidence:S-finish-login
E->>E: 检查账号停用状态
%% evidence:S-finish-login
%% evidence:S-86c3805ce82e2b1a4aab
alt 账号已停用
%% evidence:S-finish-login
E-->>C: 返回禁止登录结果
%% evidence:S-finish-login
else 账号可用
%% evidence:S-issue-session
%% evidence:S-75bc094908c87e622721
alt 会话登记成功
%% evidence:S-issue-session
E->>E: 写入 SESSIONS_TABLE<br/>（进程内会话集合）并登记会话令牌
%% evidence:S-issue-session
E-->>E: 返回会话令牌
%% evidence:S-finish-login
E-->>C: 返回成功状态和会话令牌
%% evidence:S-75bc094908c87e622721
else 会话登记冲突
%% evidence:S-75bc094908c87e622721
E-->>C: 返回禁止登录结果
%% evidence:S-75bc094908c87e622721
end
%% evidence:S-finish-login
end
%% evidence:S-login-entry
end
%% evidence:S-login-entry
end
deactivate E
deactivate C"""

PASSWORD_MATRIX = (
    {"condition": "账号邮箱已注册", "behavior": "查询 ACCOUNTS_TABLE（进程内账号集合）并按密码哈希比对登录密码", "result": "继续校验停用状态",
     "evidence_refs": ["S-account-lookup", "S-login-entry"]},
    {"condition": "账号邮箱未注册", "behavior": "终止本次登录", "result": "返回账号不存在结果",
     "evidence_refs": ["S-account-lookup", "S-login-entry"]},
    {"condition": "密码不匹配", "behavior": "终止本次登录", "result": "返回密码错误结果",
     "evidence_refs": ["S-login-entry"]},
    {"condition": "账号已停用", "behavior": "拒绝登录", "result": "返回禁止登录结果",
     "evidence_refs": ["S-finish-login"]},
    {"condition": "会话登记遇到账号冲突", "behavior": "结束本次登录", "result": "返回禁止登录结果",
     "evidence_refs": ["S-finish-login"]},
    {"condition": "账号可用且会话登记成功", "behavior": "写入 SESSIONS_TABLE（进程内会话集合）并登记账号会话令牌", "result": "返回成功状态和会话令牌",
     "evidence_refs": ["S-issue-session", "S-finish-login"]},
)

PASSWORD_LIFELINES = (
    {"alias": "C", "name": "HTTP 客户端", "kind": "caller", "label": "登录客户端", "evidence_refs": ["S-login-entry"]},
    {"alias": "E", "name": "app", "kind": "service", "label": "用户认证应用", "evidence_refs": ["S-app"]},
)

PASSWORD_OVERVIEW_DIAGRAM = """sequenceDiagram
autonumber
%% subflow:credentials
%% evidence:S-login-entry
actor C as HTTP 客户端
activate C
%% evidence:S-login-entry
%% evidence:S-app
participant E as app
%% evidence:S-login-entry
C->>E: 账号与密码校验【子流程】
activate E
%% evidence:S-account-lookup
E-->>C: 进入会话建立【子流程】
deactivate E
%% subflow:session
%% evidence:S-login-entry
C->>E: 会话登记【子流程】
activate E
%% evidence:S-issue-session
E-->>C: 返回登录结果【子流程】
deactivate E
deactivate C"""

PASSWORD_CREDENTIALS_DIAGRAM = """sequenceDiagram
autonumber
%% evidence:S-login-entry
actor C as HTTP 客户端
activate C
%% evidence:S-login-entry
%% evidence:S-app
participant E as app
%% evidence:S-login-entry
C->>E: 提交账号邮箱与登录密码
activate E
%% evidence:S-account-lookup
E->>E: 查询 ACCOUNTS_TABLE<br/>（进程内账号集合）
%% evidence:S-6114b809beb20a5b4731
%% evidence:S-6e9c012162122fb67310
alt 邮箱未注册
%% evidence:S-login-entry
E-->>C: 返回账号不存在结果
%% evidence:S-account-lookup
else 邮箱已注册
%% evidence:S-login-entry
E->>E: 比对登录密码
%% evidence:S-780d14f42e62609ad913
alt 密码不匹配
%% evidence:S-login-entry
E-->>C: 返回密码错误结果
%% evidence:S-login-entry
else 密码匹配
%% evidence:S-login-entry
E->>E: 将已校验账号交给会话登记
%% evidence:S-login-entry
end
%% evidence:S-login-entry
end
deactivate E
deactivate C"""

PASSWORD_SESSION_DIAGRAM = """sequenceDiagram
autonumber
%% evidence:S-login-entry
actor C as HTTP 客户端
activate C
%% evidence:S-login-entry
%% evidence:S-app
participant E as app
%% evidence:S-finish-login
C->>E: 校验账号状态并登记会话
activate E
%% evidence:S-finish-login
E->>E: 检查账号停用状态
%% evidence:S-86c3805ce82e2b1a4aab
alt 账号已停用
%% evidence:S-finish-login
E-->>C: 返回禁止登录结果
%% evidence:S-finish-login
else 账号可用
%% evidence:S-75bc094908c87e622721
alt 会话登记成功
%% evidence:S-issue-session
E->>E: 写入 SESSIONS_TABLE<br/>（进程内会话集合）并登记会话令牌
%% evidence:S-finish-login
E-->>C: 返回成功状态和会话令牌
%% evidence:S-75bc094908c87e622721
else 会话登记冲突
%% evidence:S-finish-login
E-->>C: 返回禁止登录结果
%% evidence:S-finish-login
end
%% evidence:S-finish-login
end
deactivate E
deactivate C"""

PASSWORD_REVIEW = {
    "trigger": {"text": "客户端提交账号邮箱与登录密码的登录请求", "evidence_refs": ["S-login-entry"]},
    "purpose": {"text": "校验账号与登录密码，停用账号拒绝登录，通过后建立登录会话", "evidence_refs": ["S-login-entry"]},
    "input": {"text": "账号邮箱与登录密码", "evidence_refs": ["S-login-entry"]},
    "outcome": {"text": "返回成功状态和该账号的会话令牌", "evidence_refs": ["S-issue-session"]},
    "failure": {"text": "账号不存在、密码不匹配、账号停用或会话登记冲突时返回失败状态",
                "evidence_refs": ["S-login-entry", "S-finish-login"]},
}

OAUTH_DIAGRAM = """sequenceDiagram
autonumber
%% evidence:S-oauth-entry
actor C as HTTP 客户端
activate C
%% evidence:S-oauth-entry
%% evidence:S-app
participant E as app
%% evidence:S-oauth-account
%% evidence:S-oauth-entry
C->>E: 提交授权码、状态参数与回调地址
activate E
%% evidence:S-oauth-entry
%% evidence:S-6e6027439cec1ef78720
%% evidence:S-1892162879dfccd6fe7c
alt 授权码已过期
%% evidence:S-oauth-entry
E-->>C: 返回授权过期结果
%% evidence:S-oauth-entry
%% evidence:S-5e436b9cd13bb8f06d1c
else 授权服务不可用
%% evidence:S-oauth-entry
E-->>C: 返回授权服务不可用结果
%% evidence:S-oauth-entry
%% evidence:S-1a3dc13791aa2a32e153
else 状态参数不匹配
%% evidence:S-oauth-entry
E-->>C: 返回状态校验失败结果
%% evidence:S-oauth-exchange
else 授权参数有效
%% evidence:S-oauth-exchange
E->>E: 模拟兑换授权码并校验回调地址
%% evidence:S-oauth-exchange
%% evidence:S-d4e810fa41e253b35d27
alt 回调地址不匹配
%% evidence:S-oauth-exchange
E-->>C: 返回回调地址校验失败
%% evidence:S-oauth-exchange
else 回调地址有效
%% evidence:S-oauth-userinfo
%% evidence:S-5cfb30cf1db212183cdc
alt 提供方令牌无效
%% evidence:S-5cfb30cf1db212183cdc
E-->>C: 返回身份校验失败结果
%% evidence:S-oauth-userinfo
else 提供方令牌有效
%% evidence:S-oauth-userinfo
E->>E: 读取模拟提供方用户身份
%% evidence:S-oauth-account
E->>E: 查询 ACCOUNTS_TABLE<br/>（进程内账号集合）
%% evidence:S-oauth-account
E-->>E: 返回已有账号或空值
%% evidence:S-oauth-account
%% evidence:S-6114b809beb20a5b4731
%% evidence:S-62771ac2495dacc55d73
%% evidence:S-1c1f71c1662ea7fa3a2d
%% evidence:S-76ff4a043e432d68d56f
alt 邮箱已绑定且要求新建绑定
%% evidence:S-oauth-account
E-->>C: 返回重复绑定结果
%% evidence:S-oauth-account
else 邮箱已绑定且复用账号
%% evidence:S-oauth-account
E->>E: 复用已有账号
%% evidence:S-oauth-finish
E->>E: 检查账号停用状态
%% evidence:S-oauth-finish
%% evidence:S-86c3805ce82e2b1a4aab
alt 账号已停用
%% evidence:S-oauth-finish
E-->>C: 返回禁止登录结果
%% evidence:S-oauth-finish
else 账号可用
%% evidence:S-oauth-finish
%% evidence:S-75bc094908c87e622721
alt 会话登记成功
%% evidence:S-oauth-finish
E->>E: 写入 SESSIONS_TABLE<br/>（进程内会话集合）并登记会话令牌
%% evidence:S-oauth-finish
E-->>E: 返回会话令牌
%% evidence:S-oauth-finish
E-->>C: 返回成功状态和会话令牌
%% evidence:S-75bc094908c87e622721
else 会话登记失败
%% evidence:S-75bc094908c87e622721
E-->>C: 返回会话登记冲突结果
%% evidence:S-75bc094908c87e622721
end
%% evidence:S-oauth-finish
end
%% evidence:S-oauth-write
else 邮箱未绑定
%% evidence:S-oauth-write
E->>E: 写入 ACCOUNTS_TABLE<br/>（进程内账号集合）并建立新账号记录
%% evidence:S-oauth-write
E-->>E: 返回新账号
%% evidence:S-oauth-finish
E->>E: 检查账号停用状态
%% evidence:S-oauth-finish
alt 新账号可用
%% evidence:S-oauth-finish
E->>E: 写入 SESSIONS_TABLE<br/>（进程内会话集合）并登记会话令牌
%% evidence:S-oauth-finish
E-->>E: 返回会话令牌
%% evidence:S-oauth-finish
E-->>C: 返回成功状态和会话令牌
%% evidence:S-oauth-finish
else 会话登记失败
%% evidence:S-oauth-finish
E-->>C: 返回会话登记冲突结果
%% evidence:S-oauth-finish
end
%% evidence:S-oauth-userinfo
end
%% evidence:S-oauth-account
end
%% evidence:S-oauth-exchange
end
%% evidence:S-oauth-entry
end
deactivate E
deactivate C"""

OAUTH_OVERVIEW_DIAGRAM = """sequenceDiagram
autonumber
%% evidence:S-oauth-entry
actor C as HTTP 客户端
activate C
%% evidence:S-oauth-entry
%% evidence:S-app
participant E as app
%% subflow:authorize
%% evidence:S-oauth-entry
%% evidence:S-oauth-exchange
C->>E: 提交授权码、状态参数与回调地址<br/>授权参数校验与身份读取【子流程】
activate E
%% evidence:S-oauth-entry
alt 授权参数无效
%% evidence:S-oauth-entry
E-->>C: 返回授权校验失败结果
%% evidence:S-oauth-entry
else 授权参数有效
%% subflow:account
%% evidence:S-oauth-account
E->>E: 账号绑定与会话建立【子流程】
%% evidence:S-oauth-account
alt 账号或会话处理失败
%% evidence:S-oauth-account
E-->>C: 返回账号绑定或登录失败
%% evidence:S-oauth-finish
else 会话已建立
%% evidence:S-oauth-finish
E-->>C: 返回成功状态和会话令牌
%% evidence:S-oauth-finish
end
%% evidence:S-oauth-entry
end
deactivate E
deactivate C"""

OAUTH_AUTHORIZE_DIAGRAM = """sequenceDiagram
autonumber
%% evidence:S-oauth-entry
actor C as HTTP 客户端
activate C
%% evidence:S-oauth-entry
%% evidence:S-app
participant E as app
%% evidence:S-oauth-entry
C->>E: 提交授权码、状态参数与回调地址
activate E
%% evidence:S-6e6027439cec1ef78720
%% evidence:S-1892162879dfccd6fe7c
alt 授权码已过期
%% evidence:S-oauth-entry
E-->>C: 返回授权过期结果
%% evidence:S-5e436b9cd13bb8f06d1c
else 授权服务不可用
%% evidence:S-oauth-entry
E-->>C: 返回授权服务不可用结果
%% evidence:S-1a3dc13791aa2a32e153
else 状态参数不匹配
%% evidence:S-oauth-entry
E-->>C: 返回状态校验失败结果
%% evidence:S-oauth-exchange
else 授权参数有效
%% evidence:S-oauth-exchange
E->>E: 模拟兑换授权码并校验回调地址
%% evidence:S-d4e810fa41e253b35d27
alt 回调地址不匹配
%% evidence:S-oauth-exchange
E-->>C: 返回回调地址校验失败
%% evidence:S-5cfb30cf1db212183cdc
else 回调有效但令牌无效
%% evidence:S-oauth-entry
E-->>C: 返回身份校验失败结果
%% evidence:S-oauth-userinfo
else 回调和令牌都有效
%% evidence:S-oauth-userinfo
E->>E: 读取模拟提供方用户身份
%% evidence:S-oauth-userinfo
E-->>C: 返回提供方邮箱与显示名称
%% evidence:S-oauth-exchange
end
%% evidence:S-oauth-entry
end
deactivate E
deactivate C"""

OAUTH_ACCOUNT_DIAGRAM = """sequenceDiagram
autonumber
%% evidence:S-oauth-entry
actor C as HTTP 客户端
activate C
%% evidence:S-oauth-account
%% evidence:S-app
participant E as app
%% evidence:S-oauth-account
%% evidence:S-oauth-entry
C->>E: 提交已校验身份与新建绑定要求
activate E
%% evidence:S-oauth-account
E->>E: 查询 ACCOUNTS_TABLE<br/>（进程内账号集合）
%% evidence:S-oauth-account
E-->>E: 返回已有账号或空值
%% evidence:S-6114b809beb20a5b4731
%% evidence:S-62771ac2495dacc55d73
%% evidence:S-1c1f71c1662ea7fa3a2d
alt 邮箱已绑定且要求新建绑定
%% evidence:S-oauth-account
E-->>C: 返回重复绑定结果
%% evidence:S-oauth-account
else 邮箱已绑定且复用账号
%% evidence:S-oauth-account
E->>E: 复用已有账号并检查停用状态
%% evidence:S-86c3805ce82e2b1a4aab
alt 账号已停用
%% evidence:S-oauth-finish
E-->>C: 返回禁止登录结果
%% evidence:S-75bc094908c87e622721
else 账号可用但会话登记冲突
%% evidence:S-oauth-finish
E-->>C: 返回会话登记冲突结果
%% evidence:S-oauth-finish
else 账号可用且会话登记成功
%% evidence:S-oauth-finish
E->>E: 写入 SESSIONS_TABLE<br/>（进程内会话集合）并登记会话令牌
%% evidence:S-oauth-finish
E-->>E: 返回会话令牌
%% evidence:S-oauth-finish
E-->>C: 返回成功状态和会话令牌
%% evidence:S-oauth-finish
end
%% evidence:S-oauth-write
else 邮箱未绑定
%% evidence:S-76ff4a043e432d68d56f
alt 登记前发现重复账号
%% evidence:S-oauth-entry
E-->>C: 返回重复绑定结果
%% evidence:S-oauth-write
else 尚无账号记录
%% evidence:S-oauth-write
E->>E: 写入 ACCOUNTS_TABLE<br/>（进程内账号集合）并建立新账号记录
%% evidence:S-oauth-write
E-->>E: 返回新账号
%% evidence:S-oauth-finish
E->>E: 写入 SESSIONS_TABLE<br/>（进程内会话集合）并登记会话令牌
%% evidence:S-oauth-finish
E-->>E: 返回会话令牌
%% evidence:S-oauth-finish
E-->>C: 返回成功状态和会话令牌
%% evidence:S-oauth-finish
end
%% evidence:S-oauth-account
end
deactivate E
deactivate C"""

OAUTH_MATRIX = (
    {"condition": "授权码已过期", "behavior": "终止本次登录", "result": "返回授权过期结果",
     "evidence_refs": ["S-oauth-entry"]},
    {"condition": "授权服务不可用", "behavior": "终止本次登录", "result": "返回授权服务不可用结果",
     "evidence_refs": ["S-oauth-entry"]},
    {"condition": "状态参数不匹配", "behavior": "终止本次登录", "result": "返回状态校验失败结果",
     "evidence_refs": ["S-oauth-entry"]},
    {"condition": "回调地址与登记值不一致", "behavior": "终止授权码兑换", "result": "返回回调地址不合法结果",
     "evidence_refs": ["S-oauth-exchange"]},
    {"condition": "提供方令牌无效", "behavior": "终止本次登录", "result": "返回身份校验失败结果",
     "evidence_refs": ["S-oauth-entry"]},
    {"condition": "要求绑定已有邮箱或登记前发现重复账号", "behavior": "终止本次登录", "result": "返回重复绑定结果",
     "evidence_refs": ["S-oauth-account"]},
    {"condition": "邮箱已绑定且不要求新建绑定", "behavior": "复用 ACCOUNTS_TABLE（进程内账号集合）中的已有账号", "result": "继续建立登录会话",
     "evidence_refs": ["S-oauth-account"]},
    {"condition": "邮箱未绑定", "behavior": "写入 ACCOUNTS_TABLE（进程内账号集合）并建立新账号记录", "result": "继续建立登录会话",
     "evidence_refs": ["S-oauth-write"]},
    {"condition": "账号已停用", "behavior": "拒绝登录", "result": "返回禁止登录结果",
     "evidence_refs": ["S-oauth-finish"]},
    {"condition": "会话登记遇到账号冲突", "behavior": "结束本次登录", "result": "返回禁止登录结果",
     "evidence_refs": ["S-oauth-finish"]},
    {"condition": "账号可用且会话登记成功", "behavior": "写入 SESSIONS_TABLE（进程内会话集合）并登记账号会话令牌", "result": "返回成功状态和会话令牌",
     "evidence_refs": ["S-oauth-finish"]},
)

OAUTH_LIFELINES = (
    {"alias": "C", "name": "HTTP 客户端", "kind": "caller", "label": "登录客户端", "evidence_refs": ["S-oauth-entry"]},
    {"alias": "E", "name": "app", "kind": "service", "label": "用户认证应用", "evidence_refs": ["S-app"]},
)

OAUTH_REVIEW = {
    "trigger": {"text": "客户端提交授权码、状态参数与回调地址的 OAuth2 登录请求", "evidence_refs": ["S-oauth-entry"]},
    "purpose": {"text": "校验授权结果与提供方身份，绑定或复用账号后建立登录会话", "evidence_refs": ["S-oauth-entry"]},
    "input": {"text": "授权码、状态参数、回调地址与新建绑定要求", "evidence_refs": ["S-oauth-entry"]},
    "outcome": {"text": "返回成功状态和该账号的会话令牌", "evidence_refs": ["S-oauth-finish"]},
    "failure": {"text": "授权码过期、授权服务不可用、状态或回调地址不匹配、提供方令牌无效、重复绑定、账号停用或会话登记冲突时返回失败状态",
                "evidence_refs": ["S-oauth-entry", "S-oauth-exchange", "S-oauth-account", "S-oauth-finish"]},
}


def _sources(root: Path, proofs) -> list[dict]:
    lines = (root / "app.py").read_text(encoding="utf-8").splitlines()
    return [{**proof, "source_id": "project", "content_hash": canonical_source_hash(
        "\n".join(lines), proof["line"], proof["end_line"])} for proof in proofs]


def _branch_sources(facts, sources: list[dict]) -> list[dict]:
    """把分支冻结事实的源码证明带入样例分析，供阅读层图逐项引用。"""
    known = {proof["evidence_id"] for proof in sources}
    branch_refs = {ref for branch in facts.get("branches", []) for ref in branch.get("evidence_refs", [])}
    return sources + [{**proof, "source_id": "project"} for proof in facts["sources"]
                      if proof["evidence_id"] in branch_refs and proof["evidence_id"] not in known]


def _bind_branch_refs(rows: list[dict], facts, row_by_line: dict[int, int]) -> list[dict]:
    """按分支发生的位置绑定解释该条件的业务行。"""
    source_lines = {proof["evidence_id"]: proof["line"] for proof in facts["sources"]}
    for branch in facts["branches"]:
        for ref in branch["evidence_refs"]:
            row = rows[row_by_line[source_lines[ref]]]
            row["evidence_refs"] = sorted({*row["evidence_refs"], ref})
    return rows


def _assessments(facts, proofs, notes) -> list[dict]:
    locations: dict[str, set[tuple[str, int, int]]] = {}
    for proof in facts["sources"]:
        locations.setdefault(proof["evidence_id"], set()).add((proof["file"], proof["line"], proof["end_line"]))
    assessments = []
    for gap in facts["gaps"]:
        spots = {location for ref in gap["evidence_refs"] for location in locations.get(ref, ())}
        note = next((notes[(file, line)] for file, line, _ in sorted(spots) if (file, line) in notes), None)
        assert note is not None, f"样例未覆盖的冻结缺口：{gap['code']} {sorted(spots)}"
        conclusion, explanation = note
        assessments.append({"finding_ids": [gap["finding_id"]], "conclusion": conclusion, "explanation": explanation,
                            "evidence_refs": sorted({proof["evidence_id"] for proof in proofs
                                                     if any(proof["file"] == file and proof["line"] <= line and proof["end_line"] >= end
                                                            for file, line, end in spots)})})
    return assessments


def password_analysis(facts, root: Path) -> dict:
    """构造密码登录入口的样例分析：业务文案是样例内容，绑定值与来源证明来自冻结事实。"""
    rows = _bind_branch_refs([{**row, "visibility": row.get("visibility", "business")}
                              for row in PASSWORD_MATRIX], facts, {29: 0, 90: 1, 92: 2, 77: 3, 79: 4})
    flow = {
        "title": "密码登录与会话建立",
        "lifelines": [dict(item) for item in PASSWORD_LIFELINES],
        "sources": _branch_sources(facts, _sources(root, PASSWORD_PROOFS)),
        "diagram": FULL_DIAGRAM,
        "matrix": rows,
        "gap_assessments": _assessments(facts, PASSWORD_PROOFS, PASSWORD_GAP_NOTES),
        "unknowns": [],
        "presentation": {
            "decision": "split",
            "complexity": {**diagram_metrics(FULL_DIAGRAM), "rationale": "账号校验与会话登记具有独立的分支和结果边界。"},
            "overview": {
                "diagram": PASSWORD_OVERVIEW_DIAGRAM,
                "evidence_refs": sorted({ref for row in rows for ref in row["evidence_refs"]}),
                "matrix": [],
            },
            "subflows": [
                {"id": "credentials", "title": "账号与密码校验", "purpose": "查询账号并校验登录密码。", "input": "账号邮箱与登录密码",
                 "evidence_refs": sorted({ref for row in rows[:3] for ref in row["evidence_refs"]}),
                 "diagram": PASSWORD_CREDENTIALS_DIAGRAM,
                 "matrix": [{**rows[index], "covers": [index]} for index in range(3)],
                 "outcome": "返回账号校验结果。", "failure": "账号不存在或密码不匹配。"},
                {"id": "session", "title": "会话登记", "purpose": "检查账号状态并登记登录会话。", "input": "已通过密码校验的账号",
                 "evidence_refs": sorted({ref for row in rows[3:] for ref in row["evidence_refs"]}),
                 "diagram": PASSWORD_SESSION_DIAGRAM,
                 "matrix": [{**rows[index], "covers": [index]} for index in range(3, 6)],
                 "outcome": "返回成功状态和会话令牌。", "failure": "账号停用或会话登记冲突。"},
            ],
        },

    }
    return {"entry_id": facts["entry_id"], "source_fingerprint": facts["source_fingerprint"],
            "facts_hash": digest(facts), "review": {key: dict(value) for key, value in PASSWORD_REVIEW.items()},
            "annotations": [], "business_flow": flow}


def oauth_analysis(facts, root: Path) -> dict:
    """构造 OAuth2 登录入口的样例分析；业务文案是样例内容，来源证明来自冻结事实。"""
    rows = _bind_branch_refs([{**row, "visibility": row.get("visibility", "business")}
                              for row in OAUTH_MATRIX], facts, {
        100: 0, 101: 0, 103: 1, 105: 2, 42: 3, 108: 4,
        29: 5, 64: 5, 65: 5, 35: 5, 77: 8, 79: 9,
    })
    authorize = sorted({ref for row in rows[0:5] for ref in row["evidence_refs"]})
    account = sorted({ref for row in rows[5:8] for ref in row["evidence_refs"]})
    session = sorted({ref for row in rows[8:11] for ref in row["evidence_refs"]})
    flow = {
        "title": "OAuth2 登录与账号绑定",
        "lifelines": [dict(item) for item in OAUTH_LIFELINES],
        "sources": _branch_sources(facts, _sources(root, OAUTH_PROOFS)),
        "diagram": OAUTH_DIAGRAM,
        "matrix": rows,
        "gap_assessments": _assessments(facts, OAUTH_PROOFS, OAUTH_GAP_NOTES),
        "unknowns": [],
        "presentation": {
            "decision": "split",
            "complexity": {**diagram_metrics(OAUTH_DIAGRAM), "rationale": "授权校验与账号会话建立具有独立输入、结果和失败边界。"},
            "overview": {"diagram": OAUTH_OVERVIEW_DIAGRAM,
                          "evidence_refs": sorted({ref for branch in facts["branches"]
                                                     for ref in branch.get("evidence_refs", [])}),
                          "matrix": []},
            "subflows": [
                {"id": "authorize", "title": "授权参数校验与身份读取", "purpose": "校验授权码、状态与回调地址，换取提供方身份。",
                 "input": "授权码、状态参数与回调地址", "evidence_refs": authorize,
                 "diagram": OAUTH_AUTHORIZE_DIAGRAM,
                 "matrix": [{**rows[index], "covers": [index], "evidence_refs": rows[index]["evidence_refs"]} for index in range(5)],
                 "outcome": "返回提供方邮箱与显示名称。", "failure": "授权码过期、授权服务不可用、状态或回调地址不匹配。"},
                {"id": "account", "title": "账号绑定与会话建立", "purpose": "复用或建立账号，登记会话并返回登录结果。",
                 "input": "已校验身份与新建绑定要求", "evidence_refs": account + session,
                 "diagram": OAUTH_ACCOUNT_DIAGRAM,
                 "matrix": [{**rows[index], "covers": [index], "evidence_refs": rows[index]["evidence_refs"]} for index in range(5, 11)],
                 "outcome": "返回成功状态和会话令牌。", "failure": "重复绑定、账号停用或会话登记冲突。"},
            ],
        },
    }
    return {"entry_id": facts["entry_id"], "source_fingerprint": facts["source_fingerprint"],
            "facts_hash": digest(facts), "review": {key: dict(value) for key, value in OAUTH_REVIEW.items()},
            "annotations": [], "business_flow": flow}


def analysis_for(facts, root: Path) -> dict:
    return oauth_analysis(facts, root) if OAUTH_MARK in facts["entry_id"] else password_analysis(facts, root)
