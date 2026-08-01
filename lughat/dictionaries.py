"""Registry of dictionaries in the corpus.

Adding a dictionary means adding a row here and a parser module. Nothing else in
the pipeline needs to change.

`died_hijri` is load-bearing: results are presented in chronological order of the
author's death, so the reader sees the lexical tradition develop.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class DictionaryMeta:
    slug: str
    book_id: int | None
    title_ar: str
    title_en: str
    author: str
    died_hijri: int | None
    parser: str  # module under ingest.parsers
    language: str = "ar"
    source: str = "turath:books-v3"


REGISTRY: tuple[DictionaryMeta, ...] = (
    DictionaryMeta(
        slug="al-sihah",
        book_id=23235,
        title_ar="الصحاح تاج اللغة وصحاح العربية",
        title_en="al-Ṣiḥāḥ",
        author="أبو نصر إسماعيل بن حماد الجوهري",
        died_hijri=393,
        parser="sihah",
    ),
    DictionaryMeta(
        slug="lisan-al-arab",
        book_id=1687,
        title_ar="لسان العرب",
        title_en="Lisān al-ʿArab",
        author="ابن منظور الأنصاري الإفريقي",
        died_hijri=711,
        parser="lisan",
    ),
)

BY_SLUG = {d.slug: d for d in REGISTRY}
