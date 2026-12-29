# -*- coding: utf-8 -*-
"""harness 共享常量与单例：事件缓存上限、会话表、路径常量。"""
import os
import threading
import logging
log = logging.getLogger(__name__)
from .. import app_state as _st


_EVENTS_MAX = 4000          # 每会话事件缓存上限（前端重连回放用）

_QUEUE_MAX = 2000           # SSE 客户端队列上限

_IDLE_KILL_S = 15 * 60      # 活进程闲置回收阈值（秒）

_META_FILE = os.path.join(_st.STATE_DIR, "claude_harness.json")

_UPLOAD_DIR = os.path.join(_st.STATE_DIR, "harness_uploads")

_UPLOAD_MAX = 20 * 1024 * 1024





# ---------------------------------------------------------------------------
# 交互式提问
#   主入口是基座自带的 AskUserQuestion：宿主把它转成本工具的提问卡片（session._zcode_user_input），
#   不经 HTTP。自建的 ask_user（MCP server，src/harness/ask_mcp.py）留作后备——基座那条路报错、
#   模型按引导词改用它时才被调到，它反过来通过后端的提问端点找用户要答案：前端渲染可点卡片
#   → 用户提交 → 唤醒那边阻塞着的工具调用。
# ---------------------------------------------------------------------------
_SRC_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # 子包内取两级回到 src/



# ---------------------------------------------------------------------------
# 会话表 + 闲置回收
# ---------------------------------------------------------------------------
_sessions = {}              # sid -> HarnessSession（活/复活中的对象）

_sessions_lock = threading.Lock()



# ---- 技能描述汉化（新增技能自动翻译，免长期手工维护映射表）----
_SKILL_ZH_FILE = os.path.join(_st.STATE_DIR, "skill_zh_cache.json")
