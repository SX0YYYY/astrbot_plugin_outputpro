from __future__ import annotations

import random
import re
import shutil
from collections.abc import Mapping, MutableMapping
from pathlib import Path
from types import MappingProxyType, UnionType
from typing import Any, Union, get_args, get_origin, get_type_hints

from astrbot.api import logger
from astrbot.core.config.astrbot_config import AstrBotConfig
from astrbot.core.star.context import Context
from astrbot.core.utils.astrbot_path import get_astrbot_plugin_data_path


class ConfigNode:
    _SCHEMA_CACHE: dict[type, dict[str, type]] = {}
    _FIELDS_CACHE: dict[type, set[str]] = {}

    @classmethod
    def _schema(cls) -> dict[str, type]:
        return cls._SCHEMA_CACHE.setdefault(cls, get_type_hints(cls))

    @classmethod
    def _fields(cls) -> set[str]:
        return cls._FIELDS_CACHE.setdefault(
            cls,
            {k for k in cls._schema() if not k.startswith("_")},
        )

    @staticmethod
    def _is_optional(tp: type) -> bool:
        if get_origin(tp) in (Union, UnionType):
            return type(None) in get_args(tp)
        return False

    def __init__(self, data: MutableMapping[str, Any]):
        object.__setattr__(self, "_data", data)
        object.__setattr__(self, "_children", {})
        for key, tp in self._schema().items():
            if key.startswith("_"):
                continue
            if key in data:
                continue
            if hasattr(self.__class__, key):
                continue
            if self._is_optional(tp):
                continue
            logger.warning(f"[config:{self.__class__.__name__}] miss key: {key}")

    def __getattr__(self, key: str) -> Any:
        if key in self._fields():
            value = self._data.get(key)
            tp = self._schema().get(key)

            if isinstance(tp, type) and issubclass(tp, ConfigNode):
                children: dict[str, ConfigNode] = self.__dict__["_children"]
                if key not in children:
                    if not isinstance(value, MutableMapping):
                        raise TypeError(
                            f"[config:{self.__class__.__name__}] "
                            f"key {key} need dict but {type(value).__name__}"
                        )
                    children[key] = tp(value)
                return children[key]

            return value

        if key in self.__dict__:
            return self.__dict__[key]

        raise AttributeError(key)

    def __setattr__(self, key: str, value: Any) -> None:
        if key in self._fields():
            self._data[key] = value
            return
        object.__setattr__(self, key, value)

    def raw_data(self) -> Mapping[str, Any]:
        return MappingProxyType(self._data)

    def save_config(self) -> None:

        if not isinstance(self._data, AstrBotConfig):
            raise RuntimeError(
                f"{self.__class__.__name__}.save_config() only support AstrBotConfig"
            )
        self._data.save_config()


class PipelineConfig(ConfigNode):
    lock_order: bool
    steps: list[str]
    llm_steps: list[str]

    def is_enabled_step(self, step_name: str) -> bool:
        return step_name in self.steps

    def is_llm_step(self, step_name: str) -> bool:
        return step_name in self.llm_steps


class SummaryConfig(ConfigNode):
    quotes: list[str]
    quotes_files: list[str]


class ErrorConfig(ConfigNode):
    keywords: list[str]
    custom_msg: str
    forward_umo: str


class BlockConfig(ConfigNode):
    timeout: int
    block_reread: bool
    block_words: list[str]


class AtConfig(ConfigNode):
    at_str: bool
    at_prob: float


class CleanConfig(ConfigNode):
    text_threshold: int
    strip_thinking: bool
    bracket: bool
    parenthesis: bool
    emotion_tag: bool
    emoji: bool
    lead: list[str]
    tail: list[str]
    punctuation: str


class ReplaceConfig(ConfigNode):
    words: list[str]
    default_new_word: str


class FaceConfig(ConfigNode):
    custom_mapping: list[str]


class TTSConfig(ConfigNode):
    group_id: str
    character_id: str
    tts_provider_id: str
    threshold: int
    prob: float


class T2IConfig(ConfigNode):
    threshold: int
    pillowmd_style_dir: str
    auto_page: bool
    clean_cache: bool


class ReplyConfig(ConfigNode):
    threshold: int
    include_at: bool


class ForwardConfig(ConfigNode):
    threshold: int
    node_name: str


class RecallConfig(ConfigNode):
    keywords: list[str]
    delay: int


class SplitConfig(ConfigNode):
    max_length: int
    char_list: list[str]
    base_count: int
    count_fluctuation_prob: float
    per_char_delay: float
    delay_scope_str: str
    show_typing: bool
    tail_punc: list[str]

    def __init__(self, data: MutableMapping[str, Any]):
        super().__init__(data)
        # 编译好的拆分正则
        self._split_pattern = self._build_split_pattern()
        self.split_re = re.compile(self._split_pattern)
        self.split_priority = self._build_split_priority()
        # 段尾标点清理正则
        if self.tail_punc:
            chars = re.escape("".join(self.tail_punc))
            self.tail_punc_re = re.compile(f"[{chars}]+$")
        else:
            self.tail_punc_re = None
        # 停顿时间范围
        try:
            self.min_delay, self.max_delay = map(float, self.delay_scope_str.split("~"))
        except Exception:
            self.min_delay, self.max_delay = 1, 20

    def sample_count(self) -> int:
        count = self.base_count
        if (
            count > 0
            and self.count_fluctuation_prob > 0
            and random.random() < self.count_fluctuation_prob
        ):
            count = max(1, count + random.choice((-1, 1)))
        return count

    def _build_split_pattern(self) -> str:
        if not self.char_list:
            return r"(?!x)x"
        tokens: list[str] = []
        for ch in self.char_list:
            if ch in ("\\n", "\n"):
                tokens.append("\n")
            elif ch == "\\s":
                tokens.append(r"\s")
            else:
                tokens.append(re.escape(ch))
        return f"[{''.join(tokens)}]+"

    def _build_split_priority(self) -> dict[str, int]:
        priority: dict[str, int] = {}
        for idx, ch in enumerate(self.char_list):
            if ch == "\\n":
                priority.setdefault("\n", idx)
            elif ch == "\\s":
                priority.setdefault(" ", idx)
            else:
                priority.setdefault(ch, idx)
        return priority


class TypoConfig(ConfigNode):
    error_rate: float
    tone_error_rate: float
    word_replace_rate: float
    correction_append_prob: float


class PluginConfig(ConfigNode):
    pipeline: PipelineConfig
    summary: SummaryConfig
    error: ErrorConfig
    block: BlockConfig
    at: AtConfig
    clean: CleanConfig
    replace: ReplaceConfig
    face: FaceConfig
    typo: TypoConfig
    tts: TTSConfig
    t2i: T2IConfig
    reply: ReplyConfig
    forward: ForwardConfig
    recall: RecallConfig
    split: SplitConfig

    _plugin_name: str = "astrbot_plugin_outputpro"

    def __init__(self, cfg: AstrBotConfig, context: Context):
        super().__init__(cfg)
        self.context = context
        self.admins_id: list[str] = context.get_config().get("admins_id", [])
        self.data_dir = Path(get_astrbot_plugin_data_path()) / self._plugin_name

        # Migrate saved step values to the keys used by the WebUI options.
        pipeline = self.pipeline
        steps = [name.partition("(")[0].strip() for name in pipeline.steps]
        llm_steps = [name.partition("(")[0].strip() for name in pipeline.llm_steps]
        if steps != pipeline.steps or llm_steps != pipeline.llm_steps:
            pipeline.steps = steps
            pipeline.llm_steps = llm_steps
            self.save_config()

        if not self.summary.quotes_files:
            default_file = "files/summary/quotes_files/default_quotes.json"
            target = self.data_dir / default_file
            if not target.is_file():
                source = Path(__file__).resolve().parents[1] / target.name
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, target)
            self.summary.quotes_files = [default_file]
            self.save_config()
