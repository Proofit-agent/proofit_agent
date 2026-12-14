from enum import Enum as _Enum

from . import event as _event, response as _response, state as _state
from .event import *  # noqa: F401,F403
from .response import *  # noqa: F401,F403
from .state import *  # noqa: F401,F403

# 저장한 상태를 다시 읽을 때 LangGraph가 허용할 형식 목록
CHECKPOINT_TYPES = [(m.__name__, name) for m in (_event, _response, _state) for name, t in vars(m).items()
                    if isinstance(t, type) and t.__module__ == m.__name__
                    and issubclass(t, (_event.Contract, _Enum))]
