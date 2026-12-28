"""Resolve explicit follow-up references using manifests, before loading any bodies."""
import re


_FILE = r"(?:附件|文件|文档|材料|图片|图像|照片|截图|\b(?:files?|documents?|attachments?|uploads?|images?|photos?)\b)"
_ALL = re.compile(r"(?:全部|所有|其余|其他)(?:的)?\s*" + _FILE
                  + r"|\b(?:all|other)\s+(?:(?:the|my|previous|uploaded)\s+)*" + _FILE)
_ONLY = re.compile(r"仅限|(?:只|仅)(?:需|要)?(?:看|读|查|用|以|基于|分析|核对|使用|依据|参考|考虑|处理|查看|对比|比较)"
                   r"|\b(?:only|solely|exclusively)\b")
_CURRENT = re.compile(r"(?:本轮|本次|这次|本条|当前|这份|这张|刚刚?上传|新上传)"
                      r"|\b(?:current|new|latest|this|these|just uploaded|attached)\b")
_NEGATIVE = (r"(?:不(?:要|必|再)?(?:看|用|读|参考|考虑|分析)|忽略|排除|跳过|"
             r"\b(?:ignore|skip|exclude|except|without|not|instead of|don't use|do not use)\b)")
_EXCLUDE = re.compile(_NEGATIVE + r"\s*(?:the\s+)?[《「“'\" ]*$")
_NEGATIVE_CLAUSE = re.compile(r"(?:^|[，,。;；]\s*)(?:请)?" + _NEGATIVE + r"[^，,。;；]*")
_COMPARE = re.compile(r"对比|比较|变化|差异|区别|\b(?:compare|contrast|changes?|differences?|diff|vs)\b")
_EARLIER = re.compile(r"上(?:一)?(?:轮|次|版)|前后|旧版|之前|同名|新旧|历次|\b(?:previous|prior|older?|last|earlier|versions?)\b")
_VERSIONS = re.compile(r"(?:所有|全部|各个?|历次)(?:的)?版本|历版|\ball (?:the )?versions\b")


def requested_rounds(text: str) -> set[int]:
    values = {int(value) for value in re.findall(r"(?:第|\brounds?(?:\s*#)?)\s*(\d{1,8})\s*(?:轮|\b)", text, re.I)}
    for group in re.findall(r"(?:第|\brounds?\s+)(\d{1,8}(?:\s*(?:、|和|与|,|&|and)\s*\d{1,8})+)", text, re.I):
        values.update(map(int, re.findall(r"\d{1,8}", group)))
    for numeral in re.findall(r"第\s*([一二三四五六七八九十])\s*轮", text):
        values.add("一二三四五六七八九十".index(numeral) + 1)
    return values


def _references(question: str, names: set[str]) -> tuple[set[str], set[str]]:
    named, excluded = set(), set()
    # Match the longest known name at each occurrence. A separately mentioned
    # short name still counts, e.g. "比较新报价.txt 和报价.txt".
    for name in sorted((name for name in names if name and name in question), key=lambda key: (-len(key), key)):
        start = question.find(name)
        while start != -1:
            before = question[max(0, start - 48):start]
            end = start + len(name)
            suffix = question[end:end + 1]
            if not (re.search(r"[a-z0-9_-]$", before) or re.match(r"[a-z0-9_-]", suffix)):
                (excluded if _EXCLUDE.search(before) else named).add(name)
            start = question.find(name, start + len(name))
        question = question.replace(name, "\0" * len(name))
    return named - excluded, excluded


def prior_attachments(previous: list, current, rounds: dict[str, int], question: str, requested: set[int]):
    """Leave anonymous follow-ups intact. Resolve explicit version selection before ranking."""
    if not previous:
        return []
    text = question.casefold()
    uploaded = {file.filename.casefold() for file in current}
    only = bool(_ONLY.search(text))
    if only and _NEGATIVE_CLAUSE.search(text):
        text = _NEGATIVE_CLAUSE.sub(" ", text)
        requested = requested_rounds(text)
    named, excluded = _references(text, uploaded | {file.filename.casefold() for file in previous})
    all_files = not only and any(not _EXCLUDE.search(text[max(0, match.start() - 48):match.start()])
                                 for match in _ALL.finditer(text))
    if only and not named and not requested and (_CURRENT.search(text) or excluded or
                                                 re.search(r"\.[a-z0-9]{2,8}(?![a-z0-9])", text)):
        return []
    all_versions = _VERSIONS.search(text)
    compare = _COMPARE.search(text) and _EARLIER.search(text)
    by_number = requested and (only or named or re.search(_FILE, text))
    per_name = {}
    if len(requested) > 1 and len(named) > 1:
        # "A from round 1 and B from round 2" is not a request for all
        # four combinations. Keep shared numbering for ambiguous lists.
        for clause in re.split(r"[,，;；和与]|\band\b", text):
            numbers = requested_rounds(clause)
            if numbers:
                for name in _references(clause, named)[0]:
                    per_name.setdefault(name, set()).update(numbers)
        if set(per_name) != named or set().union(*per_name.values()) != requested:
            per_name.clear()
    by_round = sorted(previous, key=lambda item: (item.filename.casefold() not in named, -rounds[item.id]))
    result, selected = [], {}
    for file in by_round:
        name, number = file.filename.casefold(), rounds[file.id]
        if name in excluded:
            continue
        if not all_files:
            if named and name not in named:
                continue
            if by_number:
                if number not in per_name.get(name, requested):
                    continue
            elif name in named and not all_versions:
                # A named upload supersedes an older namesake. A request for
                # changes also needs the preceding version, when available.
                count = (2 if compare else 1) - int(name in uploaded)
                seen = selected.setdefault(name, set())
                if number not in seen and len(seen) >= count:
                    continue
                seen.add(number)
        result.append(file)
    return result
