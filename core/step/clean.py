import re
from collections import defaultdict

import emoji

from astrbot.core.message.components import Plain

from ..config import PluginConfig
from ..model import OutContext, StepName, StepResult
from .base import BaseStep


class CleanStep(BaseStep):
    name = StepName.CLEAN

    # 成对的思维链标签
    _THINK_PAIR_RE = re.compile(
        r"<(think|thinking|reasoning|thought)\b[^>]*>.*?</\1\s*>",
        re.DOTALL | re.IGNORECASE,
    )
    # 残留的思维链闭合标签
    _THINK_CLOSE_RE = re.compile(
        r"</(?:think|thinking|reasoning|thought)\s*>",
        re.IGNORECASE,
    )
    # 未闭合的思维链开标签
    _THINK_OPEN_RE = re.compile(
        r"<(?:think|thinking|reasoning|thought)\b[^>]*>",
        re.IGNORECASE,
    )

    def __init__(self, config: PluginConfig):
        super().__init__(config)
        self.cfg = config.clean
        # 配置缺省时按开启处理
        strip_thinking = self.cfg.strip_thinking
        self.strip_thinking = True if strip_thinking is None else bool(strip_thinking)

    def _strip_thinking(self, text: str) -> tuple[str, list[str]]:
        """摘除正文里残留的思维链，返回 (清洗后文本, 被摘掉的内容)"""
        removed: list[str] = []

        def _drop(match: re.Match) -> str:
            removed.append(match.group(0))
            return ""

        # 1. 成对标签 <thinking>...</thinking>
        text = self._THINK_PAIR_RE.sub(_drop, text)

        # 2. 只有闭合标签：开标签被上游吞了，丢弃它前面的整段思考
        matches = list(self._THINK_CLOSE_RE.finditer(text))
        if matches:
            last = matches[-1]
            removed.append(text[: last.end()])
            text = text[last.end() :]

        # 3. 只有开标签：思考没收尾，丢弃其后的全部内容
        if match := self._THINK_OPEN_RE.search(text):
            removed.append(text[match.start() :])
            text = text[: match.start()]

        if not removed:
            return text, removed
        return text.strip(), removed

    async def handle(self, ctx: OutContext) -> StepResult:
        removed: dict[str, list[str]] = defaultdict(list)

        for seg in ctx.chain:
            if not isinstance(seg, Plain):
                continue

            # 思维链残留：模型泄漏的思考通常很长，必须在长度阈值前处理
            if self.strip_thinking:
                cleaned, dropped = self._strip_thinking(seg.text)
                if dropped:
                    chars = sum(len(d) for d in dropped)
                    preview = " ".join(d.strip() for d in dropped)
                    removed["思维链残留"].append(
                        f"{preview[:20]}…（共{chars}字）"
                        if len(preview) > 20
                        else f"{preview}（共{chars}字）"
                    )
                    seg.text = cleaned
                    if not seg.text:
                        continue

            if len(seg.text) >= self.cfg.text_threshold:
                continue

            # 中括号
            if self.cfg.bracket:
                matches = re.findall(r"\[.*?\]", seg.text)
                if matches:
                    removed["中括号内容"].extend(matches)
                    seg.text = re.sub(r"\[.*?\]", "", seg.text)

            # 圆括号
            if self.cfg.parenthesis:
                matches = re.findall(r"[（(].*?[）)]", seg.text)
                if matches:
                    removed["圆括号内容"].extend(matches)
                    seg.text = re.sub(r"[（(].*?[）)]", "", seg.text)

            # 情绪标签
            if self.cfg.emotion_tag:
                matches = re.findall(r"&&.*?&&", seg.text)
                if matches:
                    removed["情绪标签"].extend(matches)
                    seg.text = re.sub(r"&&.*?&&", "", seg.text)

            # Emoji
            if self.cfg.emoji:
                emojis = [c for c in seg.text if c in emoji.EMOJI_DATA]
                if emojis:
                    removed["Emoji"].extend(emojis)
                    seg.text = emoji.replace_emoji(seg.text, replace="")

            # 前缀
            if self.cfg.lead:
                for s in self.cfg.lead:
                    if seg.text.startswith(s):
                        removed["前缀"].append(s)
                        seg.text = seg.text[len(s) :]
                        break

            # 后缀
            if self.cfg.tail:
                for s in self.cfg.tail:
                    if seg.text.endswith(s):
                        removed["后缀"].append(s)
                        seg.text = seg.text[: -len(s)]
                        break

            # 标点
            if self.cfg.punctuation:
                matches = re.findall(self.cfg.punctuation, seg.text)
                if matches:
                    removed["标点字符"].extend(matches)
                    seg.text = re.sub(self.cfg.punctuation, "", seg.text)

        return StepResult(msg=self._build_msg(removed))

    def _build_msg(self, removed: dict[str, list[str]]) -> str:
        """消息构建（记录删了什么）"""
        if not removed:
            return ""

        parts: list[str] = []

        for k, items in removed.items():
            uniq = list(dict.fromkeys(items))  # 去重但保序
            if len(uniq) == 1:
                parts.append(f"{k}: {uniq[0]}")
            else:
                preview = "、".join(uniq[:3])
                more = f" 等{len(uniq)}项" if len(uniq) > 3 else ""
                parts.append(f"{k}: {preview}{more}")

        return "文本清理：" + "；".join(parts)
