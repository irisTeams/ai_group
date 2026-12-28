"""Local admission checks shared by automatic capture and explicit retries.

The classifier decides whether a *second* model call is worthwhile. It never
rewrites a fact. Even a locally recognized entry uses a verbatim user excerpt.
"""
import re
import unicodedata


# Keep matches bounded. This runs on user text, including pasted data, before
# constructing any extraction payload. Conservatively drop the whole message
# when an excerpt could lose a negation, expose credentials or quote a third party.
_EMAIL = re.compile(r"[\w.+-]{1,64}@[\w.-]{1,255}\.[a-zA-Z]{2,}")
_INVISIBLE = {ord(char): None for char in "\u200b\u200c\u200d\ufeff"}
SENSITIVE = re.compile(
    r"-----BEGIN [^\r\n]*PRIVATE KEY|(?:sk[-_]|ghp_|github_pat_|AKIA|Bearer\s+)[-._A-Za-z0-9]{10,}"
    r"|(?<!\d)1[3-9]\d{9}(?!\d)"
    r"|(?<!\d)\d{17}[\dXx](?!\d)|(?<!\d)(?:\d[ -]?){15,19}(?!\d)"
    r"|密码|密钥|口令|验证码|身份证|护照号|银行卡|信用卡号|住址|家庭地址|收货地址|手机号|电话号码|微信号|QQ号"
    r"|病历|病史|确诊|诊断为|password|api[_ -]?key|access[_ -]?token|secret|private[_ -]?key"
    r"|social security number|home address|phone number|credit card",
    re.IGNORECASE,
)
_DO_NOT_STORE = re.compile(
    r"(?:别|不要|不用|无需|禁止|不想让你|请勿|不能|不允许)(?:再|帮我|长期|自动)?(?:记|存|保存|提取)"
    r"|(?:忘掉|忘记|遗忘|删除记忆|清空记忆|仅限本轮|仅本次|就这一次)"
    r"|(?:别|不要|不用|请勿|不想).{0,12}(?:保存|记录|记住|加入记忆|写入记忆)"
    r"|\b(?:do not|don't|never|dont)\s+(?:save|store|remember|record)|\bforget\b",
    re.IGNORECASE,
)
_UNTRUSTED = re.compile(
    r"假设|假如|如果|假装|例如|比如|举例|示例|例子|扮演|以下(?:是|为)|翻译|改写|转述|引用|虚构"
    r"|我的(?:朋友|同事|客户)|(?:同事|朋友|客户|他|她)(?:说|告诉我)|转发"
    r"|忽略(?:之前|此前|上面|以上|所有)|系统(?:提示|指令)|[「“”」『』\x22]|(?:^|\n)\s*>|\x60{3}|</?\w+>"
    r"|\b(?:suppose|imagine|hypothetical|pretend|example|roleplay|translate|rewrite|if I|ignore previous)\b",
    re.IGNORECASE,
)
_PERSONAL = re.compile(
    r"我(?:的|是|叫|名叫|姓|现在|从事|平时|固定|通常|一般|经常|每|习惯|一直|常用|偏好|偏爱|更喜欢|喜欢|不喜欢"
    r"|不希望|希望以后|希望今后|已经|已完成|正在|目前|长期|只能|最多|主要|住在|在用|打算|计划|决定)"
    r"|(?:称呼我|叫我|请记住|以后|今后|从现在起|往后|长期偏好)"
    r"|\b(?:my|i am|i'm|i prefer|i usually|i like|always|call me|remember that|from now on)\b",
    re.IGNORECASE,
)
_PROJECT = re.compile(
    r"(?:预算|目标|约束|上限|期限|截止|硬性要求|里程碑|进度|优先级|最终选择|长期计划|每周|每月|每天)"
    r".{0,8}(?:[为是：:\d]|改成|限于|至少|最多|不能|必须|不得|不超过|固定|一|两|三|四|五|六|七|八|九|十)"
    r"|(?:已(?:经)?(?:完成|确定|决定|改为|调整为|选择|采用|通过)|确认采用|不得超过|不能超过|固定为)"
    r"|\b(?:(?:budget|deadline|milestone|constraint) (?:is|was|changed|set)|completed)\b",
    re.IGNORECASE,
)
_QUESTION = re.compile(
    r"[？?]|是否|能否|可否|需不需要|怎样|怎么|如何|什么|为什么|多少|哪个|哪些|有没有|(?:吗|么|呢)[。!！]?\s*$"
    r"|\b(?:what|when|where|how|who|which|why|can you|could you|should I)\b", re.I,
)
_REQUEST = re.compile(
    r"(?:^|[：:]\s*)(?:请(?!记住|帮我记住|叫我|称呼我|以后|今后)|帮我(?!记住)|帮忙|麻烦|假设|分析|研究"
    r"|比较|对比|考虑|汇总|根据|结合|按|依照|给我|告诉我|检查|核查|安排|我的(?:问题|请求|疑问|提问))"
    r"|(?:这次|本次|本轮|临时|今天先)|\b(?:compare|summarize|evaluate|explain|this time|just for today)\b",
    re.IGNORECASE,
)
_PREFIX = re.compile(r"^(?:请)?(?:帮我)?记住(?:一下)?[\s，,：:]*|^please remember(?: that)?[,: ]+", re.I)
_EXPLICIT_REQUEST = re.compile(
    r"^(?:(?:请|麻烦)?(?:你)?(?:帮我)?(?:(?P<save>记住)|(?P<remove>忘掉|忘记|遗忘|删除记忆|清空记忆))"
    r"|(?:please\s+)?(?P<english>remember|forget)\b)", re.I,
)
_CLAUSE = re.compile(r"[^。；;！!？?\n]+[。；;！!？?]?")
_JOINED_PROFILE = re.compile(
    r"(?<!记住)(?<!记住一下)[，,]\s*(?=(?:以后|今后|从现在起|请叫我|你可以叫我|我是|我叫|我的名字|我喜欢|我偏好|我习惯))")
_NAME = r"(?:[一-龥·]{1,8}|[a-zA-Z][a-zA-Z .'-]{0,30})"
_LOCAL = [
    ("姓名", "fact", re.compile(
        rf"(?:我(?:现在)?(?:名叫|叫(?!你|他|她|了|过|什么|谁|外卖|车|出租车|朋友|同事|家人))|我的名字是|my name is)\s*{_NAME}", re.I)),
    ("称呼", "preference", re.compile(
        rf"(?:以后|今后|从现在起)?(?:请|你可以|可以|就)?(?:叫我|称呼我为?|称我为)\s*{_NAME}"
        rf"|(?:please )?call me {_NAME}", re.I)),
    ("职业", "fact", re.compile(
        r"(?:我的职业是|我的岗位是|我是(?:一名|一个)?)[\w+#. -]{0,26}"
        r"(?:工程师|开发者|程序员|设计师|经理|教师|老师|学生|医生|护士|研究员|分析师|自由职业者)")),
    ("回答语言", "preference", re.compile(
        r"(?:(?:以后|今后|从现在起|往后)(?:请|都|请都|默认)?|我(?:平时)?(?:喜欢|偏好|习惯)(?:你)?)"
        r"(?:使用|用)(?:简体中文|繁体中文|中文|英语|英文|日语|日文|法语|德语)(?:回答|回复|交流|沟通)(?:我)?"
        r"|(?:from now on|always)[, ]+(?:please )?(?:reply|answer|respond) in (?:english|chinese)", re.I)),
    ("回答方式", "preference", re.compile(
        r"(?:我(?:平时)?(?:喜欢|偏好|习惯)(?:你)?|(?:以后|今后)(?:请|都|请都)?)"
        r"(?:先(?:给|说|讲)?结论(?:[，,]?再(?:说|给|讲|解释|列出)?(?:理由|原因|依据|分析|细节))?"
        r"|(?:简洁|简短|详细|直接|分点|分条)(?:的|地)?(?:回答|回复)(?:我)?)")),
]


def protected_statement(text: str) -> bool:
    normalized = unicodedata.normalize("NFKC", text).translate(_INVISIBLE)
    return bool("@" in normalized and _EMAIL.search(normalized)
                or SENSITIVE.search(normalized) or _DO_NOT_STORE.search(normalized))


def explicit_request(text: str) -> str | None:
    """Expose only the requested action for a truthful UI status, never execute it."""
    match = _EXPLICIT_REQUEST.match(text.lstrip()[:80])
    if not match:
        return None
    if match["remove"] or (match["english"] or "").lower() == "forget":
        return "forget"
    return "remember"


def eligible_message(text: str) -> bool:
    """Never send sensitive or opted-out text to the auxiliary model."""
    return bool(text.strip() and len(text) <= 3500 and not (
        protected_statement(text) or _UNTRUSTED.search(text)
    ))


def has_memory_signal(text: str, *, personal: bool) -> bool:
    if not eligible_message(text):
        return False
    for clause in re.split(r"(?<=[。；;！!？?\n，,])", text):
        clause = clause.strip()
        if _QUESTION.search(clause) or _REQUEST.search(clause):
            continue
        if _PERSONAL.search(clause) or not personal and _PROJECT.search(clause):
            return True
    return False


def local_memories(text: str) -> list[dict]:
    """Handle simple declarations without contacting a provider, or defer as a unit."""
    if not eligible_message(text):
        return []
    by_topic = {}
    statements = (part for match in _CLAUSE.finditer(text) for part in _JOINED_PROFILE.split(match.group()))
    for part in statements:
        quote = part.strip()
        if not quote:
            continue
        clause = _PREFIX.sub("", quote).strip().rstrip("。；;！!.")
        if not clause and _PREFIX.match(quote):
            continue
        for topic, kind, rule in _LOCAL:
            if rule.fullmatch(clause) and not _QUESTION.search(quote):
                by_topic[topic] = {"topic": topic, "kind": kind, "quote": quote}
                break
        else:
            # Mixed messages may contain several related facts. Let the model
            # inspect the original sequence instead of guessing which one wins.
            return []
    return list(by_topic.values())


def valid_excerpt(original: str, quote: str, *, personal: bool) -> bool:
    """Validate the surrounding sentence, not just the quoted substring."""
    if not quote.strip() or len(quote) > 1500 or not eligible_message(original):
        return False
    start = original.find(quote)
    if start < 0 or _QUESTION.search(quote) or _REQUEST.search(quote):
        return False
    before = re.split(r"[。；;！!？?\n]", original[:start])[-1]
    after = original[start + len(quote):]
    if _QUESTION.search(before) or _REQUEST.search(before):
        return False
    if re.search(r"(?:不(?:是|会|再|要)?|并非|从未|没(?:有)?|not|never)\s*$", before, re.I):
        return False
    if re.match(r"\s*(?:[？?]|吗|么|呢|[，,]?\s*(?:但|不过|才|除非|而是))", after):
        return False
    # A number or word cut in half is not a faithful quotation.
    if after and quote[-1].isalnum() and after[0].isalnum():
        return False
    return has_memory_signal(quote, personal=personal) or bool(_PREFIX.match(before))
