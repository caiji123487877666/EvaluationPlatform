"""按样本标签（Sample.tags）切片：报告页、对比页、样本筛选共用。

- 标签值可以是字符串、数字或列表；列表里的每个值各算一组（一个样本可同时属于多组）；
- 没有这个标签的样本归入「未标注」组（value = None）；
- 一个标签的取值过多时只保留样本最多的 MAX_VALUES 组，其余计入 omitted_values。
"""
from collections import Counter, defaultdict

from sqlalchemy import select

MAX_VALUES = 50
_CHUNK = 5000  # IN 列表分批，避免超出数据库参数个数上限


def tag_values(tags: dict | None, key: str) -> list[str | None]:
    v = (tags or {}).get(key)
    if isinstance(v, list):
        vals = list(dict.fromkeys(str(x) for x in v if x is not None and x != ""))
        return vals or [None]
    if v is None or v == "":
        return [None]
    return [str(v).lower() if isinstance(v, bool) else str(v)]


async def load_tags(db, sample_ids) -> dict[str, dict]:
    from app.models import Sample

    ids = list(sample_ids)
    out: dict[str, dict] = {}
    for i in range(0, len(ids), _CHUNK):
        rows = (await db.execute(select(Sample.id, Sample.tags)
                                 .where(Sample.id.in_(ids[i:i + _CHUNK])))).all()
        out.update({sid: tags or {} for sid, tags in rows})
    return out


def tag_keys(tags_by_sid: dict[str, dict]) -> list[dict]:
    """可用的标签：每个标签有多少样本标注、有多少种取值。按标注样本数降序。"""
    tagged: Counter = Counter()
    values: dict[str, set] = defaultdict(set)
    for tags in tags_by_sid.values():
        for key in tags:
            vals = [v for v in tag_values(tags, key) if v is not None]
            if vals:
                tagged[key] += 1
                values[key].update(vals)
    return [{"key": k, "tagged_samples": n, "n_values": len(values[k])}
            for k, n in sorted(tagged.items(), key=lambda kv: (-kv[1], kv[0]))]


def group(tags_by_sid: dict[str, dict], key: str, sample_ids) -> tuple[list[tuple[str | None, list[str]]], int]:
    """返回 ([(取值, 样本 id 列表)], 被省略的取值个数)。按样本数降序，未标注组放最后。"""
    groups: dict[str | None, list[str]] = defaultdict(list)
    for sid in sample_ids:
        for v in tag_values(tags_by_sid.get(sid), key):
            groups[v].append(sid)
    tagged = sorted(((v, s) for v, s in groups.items() if v is not None), key=lambda x: (-len(x[1]), x[0]))
    kept = tagged[:MAX_VALUES]
    if None in groups:
        kept.append((None, groups[None]))
    return kept, max(0, len(tagged) - MAX_VALUES)


def matches(tags: dict | None, key: str, value: str | None) -> bool:
    return value in tag_values(tags, key)
