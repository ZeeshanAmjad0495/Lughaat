"""Translation of lexicon entries via DeepSeek.

The provider sits behind one narrow interface. DeepSeek's API is OpenAI-compatible,
so swapping providers later is a base-URL and model change rather than a refactor.

Three properties the rest of the system depends on:

* **Streamed.** Taj entries run to tens of thousands of characters; a reader should
  see prose appearing, not a spinner for ninety seconds.
* **Cached.** `translations` has a unique (entry_id, lang), and a cached translation
  is never regenerated. The corpus is immutable, so a translation cannot go stale.
* **Chunked.** Entries longer than roughly 3,000 words are split on paragraph
  boundaries, translated per chunk and joined. Splitting mid-sentence would strand a
  quoted verse from its translation.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import AsyncIterator, Iterable

import httpx

DEFAULT_BASE_URL = "https://api.deepseek.com"
DEFAULT_MODEL = "deepseek-chat"

#: Entries above this are chunked. Deliberately below any model's context limit —
#: the constraint is translation quality over a long span, not tokens.
MAX_WORDS_PER_CHUNK = 3000

#: Blank line, or a line that is only a poetry separator. Lisan sets hemistichs
#: apart with `...` and al-Sihah with `*`, and a chunk must never split a verse from
#: the prose introducing it.
PARAGRAPH_BREAK = re.compile(r"\n\s*\n")


class TranslationError(RuntimeError):
    """Raised when the provider is unreachable, unconfigured, or refuses."""


def load_env(path: Path | None = None) -> dict[str, str]:
    """Read KEY=VALUE lines from .env.

    Hand-rolled rather than adding python-dotenv: the file is ours, the format is
    trivial, and the ingestion pipeline is deliberately dependency-free.
    """
    path = path or Path(__file__).resolve().parents[1] / ".env"
    out: dict[str, str] = {}
    if not path.exists():
        return out
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        out[key.strip()] = value.strip().strip('"').strip("'")
    return out


@dataclass(frozen=True)
class ProviderConfig:
    api_key: str
    model: str
    base_url: str = DEFAULT_BASE_URL

    @property
    def configured(self) -> bool:
        return bool(self.api_key)


def load_config(env: dict[str, str] | None = None) -> ProviderConfig:
    """Resolve provider settings.

    With no argument, the process environment wins over .env. An explicitly supplied
    mapping is treated as the COMPLETE configuration and .env is not consulted —
    otherwise a caller asking for a specific config silently inherits whatever happens
    to be on disk, which is both surprising and untestable.

    Both spellings of the key are accepted: this repo's .env uses DEEP_SEEK_API_KEY,
    while DEEPSEEK_API_KEY is what the provider's own docs use.
    """
    merged = dict(env) if env is not None else {**load_env(), **os.environ}

    def pick(*names: str, default: str = "") -> str:
        for n in names:
            if merged.get(n):
                return merged[n]
        return default

    return ProviderConfig(
        api_key=pick("DEEP_SEEK_API_KEY", "DEEPSEEK_API_KEY"),
        model=pick("DEEP_SEEK_MODEL", "DEEPSEEK_MODEL", default=DEFAULT_MODEL),
        base_url=pick("DEEP_SEEK_BASE_URL", "DEEPSEEK_BASE_URL", default=DEFAULT_BASE_URL),
    )


# The instructions the spec asks for, stated as constraints rather than suggestions.
# The failure modes worth naming explicitly: a model asked to translate a lexicon
# tends to (a) paraphrase or summarise the shawahid instead of reproducing them,
# (b) translate technical grammatical vocabulary into loose English, losing the term,
# and (c) append its own explanation.
_SHARED_RULES = """\
Rules, all of them mandatory:

1. Translate the entry itself. Do not summarise, abridge, or add commentary,
   introductions, headings, or closing remarks of your own.
2. Quoted verse and proverbs (shawāhid) must be REPRODUCED IN THE ORIGINAL ARABIC on
   their own line, exactly as given, and followed on the next line by a translation in
   parentheses. Never replace a verse with a paraphrase.
3. Technical grammatical and lexicographical terms stay transliterated, followed once
   by a short gloss in parentheses — for example maṣdar (verbal noun), majāz
   (figurative usage), jamʿ (plural), muʿjam (dictionary). Do not translate them away.
4. Keep the entry's own structure: senses in the order given, each on its own line
   where the original separates them.
5. Names of transmitters and authorities (Ibn al-Aʿrābī, al-Aṣmaʿī, Abū ʿUbayd) are
   transliterated, not translated.
6. Where the Arabic is corrupt or unintelligible, render what is there and mark it
   [unclear]. Do not silently invent a reading.
7. Output plain prose. No markdown, no bullet characters, no bold."""

SYSTEM_PROMPTS: dict[str, str] = {
    "en": (
        "You are a translator of classical Arabic lexicography. You render entries "
        "from works such as Lisān al-ʿArab and al-Ṣiḥāḥ into precise, readable English "
        "for a scholarly reader.\n\n" + _SHARED_RULES
    ),
    "ur": (
        "آپ کلاسیکی عربی لغت کے مترجم ہیں۔ آپ لسان العرب اور الصحاح جیسی کتابوں کے "
        "مواد کو صاف، عالمانہ اردو میں منتقل کرتے ہیں۔\n\n"
        "تمام ہدایات لازمی ہیں:\n\n"
        "1. صرف اندراج کا ترجمہ کریں۔ اپنی طرف سے تبصرہ، تمہید یا اختتامیہ شامل نہ کریں۔\n"
        "2. شواہد (اشعار و امثال) کو اصل عربی میں الگ سطر پر جوں کا توں نقل کریں، اور "
        "اگلی سطر میں قوسین کے اندر اردو ترجمہ دیں۔ شعر کا خلاصہ ہرگز نہ لکھیں۔\n"
        "3. نحوی اور لغوی اصطلاحات کو اصل صورت میں رکھیں اور پہلی بار قوسین میں مختصر "
        "وضاحت دیں، مثلاً مصدر، مجاز، جمع۔\n"
        "4. اندراج کی اپنی ترتیب برقرار رکھیں۔\n"
        "5. راویوں اور ائمہ کے نام ترجمہ نہ کریں۔\n"
        "6. اگر عبارت مخدوش ہو تو جو موجود ہے وہی لکھیں اور [غیر واضح] لکھ دیں۔\n"
        "7. سادہ نثر لکھیں۔ مارک ڈاؤن یا فہرست کے نشانات استعمال نہ کریں۔"
    ),
}


def chunk_text(text: str, max_words: int = MAX_WORDS_PER_CHUNK) -> list[str]:
    """Split on paragraph boundaries, packing up to `max_words` per chunk.

    A paragraph longer than the budget is emitted whole rather than cut: splitting
    inside one would separate a verse from the prose that introduces it, which rule 2
    of the prompt exists to prevent.
    """
    text = text.strip()
    if not text:
        return []
    paragraphs = [p.strip() for p in PARAGRAPH_BREAK.split(text) if p.strip()]
    if not paragraphs:
        return []

    chunks: list[str] = []
    current: list[str] = []
    budget = 0
    for para in paragraphs:
        n = len(para.split())
        if current and budget + n > max_words:
            chunks.append("\n\n".join(current))
            current, budget = [], 0
        current.append(para)
        budget += n
    if current:
        chunks.append("\n\n".join(current))
    return chunks


def _user_prompt(chunk: str, part: int, total: int) -> str:
    if total == 1:
        return f"Translate this dictionary entry:\n\n{chunk}"
    # Tell the model where it is, or each chunk reads like a fresh entry and it
    # re-introduces the headword every time.
    return (
        f"Translate part {part} of {total} of a single long dictionary entry. "
        f"This is a continuation of the same entry, so do not re-introduce it or add "
        f"a heading; continue the prose directly.\n\n{chunk}"
    )


class DeepSeekTranslator:
    """Streaming client for an OpenAI-compatible chat-completions endpoint."""

    def __init__(self, config: ProviderConfig, *, timeout: float = 180.0) -> None:
        self.config = config
        self._timeout = timeout

    @property
    def model(self) -> str:
        return self.config.model

    async def stream(self, text: str, lang: str) -> AsyncIterator[str]:
        """Yield translated text fragments in order."""
        if lang not in SYSTEM_PROMPTS:
            raise TranslationError(f"unsupported language {lang!r}")
        if not self.config.configured:
            raise TranslationError(
                "no API key configured — set DEEP_SEEK_API_KEY in .env"
            )

        chunks = chunk_text(text)
        if not chunks:
            return

        async with httpx.AsyncClient(timeout=self._timeout) as client:
            for i, chunk in enumerate(chunks, start=1):
                if i > 1:
                    yield "\n\n"
                async for piece in self._stream_one(client, chunk, lang, i, len(chunks)):
                    yield piece

    async def _stream_one(
        self, client: httpx.AsyncClient, chunk: str, lang: str, part: int, total: int
    ) -> AsyncIterator[str]:
        payload = {
            "model": self.config.model,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPTS[lang]},
                {"role": "user", "content": _user_prompt(chunk, part, total)},
            ],
            "stream": True,
            # Lexicography is not a creative task; near-deterministic output also makes
            # a cached translation reproducible if it ever needs regenerating.
            "temperature": 0.2,
        }
        try:
            async with client.stream(
                "POST",
                f"{self.config.base_url.rstrip('/')}/chat/completions",
                headers={
                    "Authorization": f"Bearer {self.config.api_key}",
                    "Content-Type": "application/json",
                },
                json=payload,
            ) as response:
                if response.status_code != 200:
                    body = (await response.aread()).decode("utf-8", "replace")[:400]
                    raise TranslationError(f"provider returned {response.status_code}: {body}")
                async for line in response.aiter_lines():
                    piece = _parse_sse_line(line)
                    if piece:
                        yield piece
        except httpx.HTTPError as exc:
            raise TranslationError(f"could not reach the provider: {exc}") from exc


def _parse_sse_line(line: str) -> str | None:
    """Extract the content delta from one `data:` line, if it carries text."""
    line = line.strip()
    if not line.startswith("data:"):
        return None
    data = line[5:].strip()
    if not data or data == "[DONE]":
        return None
    try:
        event = json.loads(data)
    except json.JSONDecodeError:
        return None
    choices = event.get("choices") or []
    if not choices:
        return None
    delta = choices[0].get("delta") or {}
    content = delta.get("content")
    return content if isinstance(content, str) and content else None


def join_stream(pieces: Iterable[str]) -> str:
    """Assemble streamed fragments into the text that gets cached."""
    return "".join(pieces).strip()
