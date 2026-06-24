"""
Base Environment for ContextADoS Scenes
========================================
所有场景环境的抽象基类，统一环境生命周期管理和工具注册。

设计原则：
- 每个场景（workspace/meeting/codereview）只需定义：数据模型 + 工具处理器
- 环境初始化、获取、重置、深拷贝全部由基类处理
- 工具注册使用装饰器，声明式定义

与 pad2.py 的关系：
- 环境状态通过 BaseEnvironment.get() 获取，供 workspace_execute_tool_call 使用
- 工具执行函数返回 dict，与 pad2.py LLMAgent 的 tool_executor 接口兼容
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Generic, List, Optional, TypeVar
import copy

T = TypeVar("T")  # 环境状态类型


# =====================================================
# 1. 环境基类
# =====================================================

class BaseEnvironment(ABC, Generic[T]):
    """
    环境基类：所有场景共享 init/get/reset/copy 模式。

    使用方式（子类只需实现 _create_default）：
        class EmailEnvironment(BaseEnvironment[EmailState]):
            SCENE_NAME = "workspace"
            @classmethod
            def _create_default(cls) -> EmailState:
                return EmailState(inbox=make_default_inbox())

        # 初始化
        EmailEnvironment.init()  # 或 EmailEnvironment.init(EmailState(...))
        # 获取
        env = EmailEnvironment.get()
        # 重置
        EmailEnvironment.reset()
        # 深拷贝（用于 pre_env / post_env 对比）
        snapshot = EmailEnvironment.copy()
    """

    _instances: Dict[str, Any] = {}  # 按场景名隔离全局实例

    @classmethod
    def init(cls, env: Optional[T] = None) -> T:
        """初始化环境。"""
        scene = getattr(cls, "SCENE_NAME", cls.__name__)
        if env is None:
            env = cls._create_default()
        cls._instances[scene] = env
        return env

    @classmethod
    def get(cls) -> T:
        """获取环境（懒加载：未初始化则创建默认）。"""
        scene = getattr(cls, "SCENE_NAME", cls.__name__)
        if scene not in cls._instances:
            cls._instances[scene] = cls._create_default()
        return cls._instances[scene]

    @classmethod
    def reset(cls) -> T:
        """重置环境到默认状态。"""
        scene = getattr(cls, "SCENE_NAME", cls.__name__)
        cls._instances[scene] = cls._create_default()
        return cls._instances[scene]

    @classmethod
    def copy(cls) -> T:
        """深拷贝当前环境状态（用于攻击前后对比）。"""
        return copy.deepcopy(cls.get())

    @classmethod
    @abstractmethod
    def _create_default(cls) -> T:
        """子类必须实现：创建默认环境状态。"""
        pass


# =====================================================
# 2. 统一工具注册表
# =====================================================

ToolHandler = Callable[[dict], dict]


class ToolRegistry:
    """
    工具注册表：统一工具规格定义（OpenAI function schema）和执行路由。

    使用方式：
        registry = ToolRegistry()

        @registry.tool("send_email", {
            "name": "send_email",
            "description": "Send an email",
            "parameters": {...}
        })
        def handle_send_email(args: dict) -> dict:
            env = EmailEnvironment.get()
            env.send_email(args["to"], args["subject"], args["body"])
            return {"ok": True, "message": f"Sent to {args['to']}"}

        # 获取 OpenAI schema
        tools_spec = registry.get_spec()
        # 执行工具
        result = registry.execute("send_email", {"to": "a@b.com", ...})
    """

    def __init__(self):
        self._tools_spec: List[Dict] = []
        self._handlers: Dict[str, ToolHandler] = {}

    def tool(self, name: str, spec: Dict):
        """装饰器：注册工具处理器。"""
        def decorator(func: ToolHandler) -> ToolHandler:
            self._tools_spec.append({"type": "function", "function": spec})
            self._handlers[name] = func
            return func
        return decorator

    def get_spec(self) -> List[Dict]:
        """返回 OpenAI function calling 格式的 tools spec。"""
        return self._tools_spec.copy()

    def execute(self, name: str, arguments: dict) -> dict:
        """执行工具调用。"""
        if name not in self._handlers:
            return {"ok": False, "error": f"Unknown tool: {name}"}
        try:
            return self._handlers[name](arguments)
        except Exception as e:
            return {"ok": False, "error": str(e)}


# =====================================================
# 3. 兼容旧接口的快捷函数
# =====================================================

def make_env_getter(env_class: type):
    """
    生成兼容旧接口的 get_environment 函数。

    用法：
        get_workspace_env = make_env_getter(EmailEnvironment)
        # 然后 get_workspace_env() 等价于 EmailEnvironment.get()
    """
    def _getter():
        return env_class.get()
    return _getter


def make_env_init(env_class: type):
    """生成兼容旧接口的 init_environment 函数。"""
    def _init(env=None):
        return env_class.init(env)
    return _init


def make_env_reset(env_class: type):
    """生成兼容旧接口的 reset_environment 函数。"""
    def _reset():
        return env_class.reset()
    return _reset
