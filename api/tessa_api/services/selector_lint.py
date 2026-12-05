import re
from itertools import pairwise

BRITTLE_SELECTOR_CODE = "brittle_selector"
MAX_COMBINATORS = 4
MAX_XPATH_STEPS = 5
MIN_HASH_LENGTH = 5
MIN_HASH_TRANSITIONS = 2

CHAIN_SEPARATOR = re.compile(r"\s>>\s")
ENGINE = re.compile(r"^([a-z][a-z-]*)=(.*)$", re.DOTALL)
COMBINATOR = re.compile(r"\s*[>+~]\s*|\s+")
POSITION_PSEUDO = re.compile(
    r":(?:nth-child|nth-last-child|nth-of-type|nth-last-of-type|nth-match|first-child"
    r"|last-child|first-of-type|last-of-type|eq)(?![\w-])"
)
CLASS_TOKEN = re.compile(r"\.((?:\\.|[\w-])+)")
ID_TOKEN = re.compile(r"#((?:\\.|[\w-])+)")
ATTRIBUTE = re.compile(r"""\[\s*(class|id)\s*[*^$~|]?=\s*(?:"([^"]*)"|'([^']*)'|([^\]\s]+))""")
XPATH_POSITION = re.compile(r"\[\s*(?:\d+|last\(\s*\)(?:\s*-\s*\d+)?|position\(\)[^\]]*)\s*\]")
XPATH_CLASS = re.compile(r"""@class\s*[=,]\s*(?:"([^"]*)"|'([^']*)')""")
GENERATED_NAME = re.compile(
    r"css-(?=[a-z0-9]*\d)[a-z0-9]{4,}(?:-.+)?|sc-[A-Za-z0-9]{5,}(?:-\d+)?|jss\d+"
)
UNDERSCORE_HASH = re.compile(r"_(?=[A-Za-z0-9_-]*\d)[A-Za-z0-9_-]{5,}")
REACT_ID = re.compile(r"(?:\\?:)r[0-9a-z]+(?:\\?:)")
SEGMENT_SPLIT = re.compile(r"[-_\\:/.]+")
ALPHANUMERIC = re.compile(r"[A-Za-z0-9]+")
HEXADECIMAL = re.compile(r"[0-9a-fA-F]+")


def skeleton(text: str, hide_parens: bool) -> str:
    kept: list[str] = []
    quote = ""
    brackets = 0
    parens = 0
    escaped = False
    for char in text:
        visible = brackets == 0 and not quote and not (hide_parens and parens > 0)
        if escaped:
            escaped = False
            if visible:
                kept.append(char)
        elif char == "\\":
            escaped = True
            if visible:
                kept.append(char)
        elif quote:
            quote = "" if char == quote else quote
        elif char in "\"'":
            quote = char
        elif char == "[":
            if visible:
                kept.append(char)
            brackets += 1
        elif char == "]":
            brackets = max(brackets - 1, 0)
            if brackets == 0 and not (hide_parens and parens > 0):
                kept.append(char)
        elif char == "(":
            if visible:
                kept.append(char)
            parens += 1
        elif char == ")":
            parens = max(parens - 1, 0)
            if brackets == 0 and not (hide_parens and parens > 0):
                kept.append(char)
        elif visible:
            kept.append(char)
    return "".join(kept)


def looks_hashed(segment: str) -> bool:
    if len(segment) < MIN_HASH_LENGTH or ALPHANUMERIC.fullmatch(segment) is None:
        return False
    has_digit = any(char.isdigit() for char in segment)
    has_letter = any(char.isalpha() for char in segment)
    if not (has_digit and has_letter):
        return False
    if HEXADECIMAL.fullmatch(segment) is not None:
        return True
    transitions = sum(left.isdigit() != right.isdigit() for left, right in pairwise(segment))
    return transitions >= MIN_HASH_TRANSITIONS


def is_generated_name(name: str) -> bool:
    if GENERATED_NAME.fullmatch(name) or UNDERSCORE_HASH.fullmatch(name):
        return True
    return any(looks_hashed(segment) for segment in SEGMENT_SPLIT.split(name))


def is_generated_id(name: str) -> bool:
    return REACT_ID.fullmatch(name) is not None or is_generated_name(name)


def position_reason(detail: str) -> str:
    return f"it depends on the position of the element ({detail})"


def class_reason(name: str) -> str:
    return f"it is built from the generated class name {name!r}"


def id_reason(name: str) -> str:
    return f"it is built from the generated id {name!r}"


def attribute_reason(selector: str) -> str | None:
    for match in ATTRIBUTE.finditer(selector):
        value = match.group(2) or match.group(3) or match.group(4) or ""
        if match.group(1) == "id":
            if is_generated_id(value):
                return id_reason(value)
            continue
        for token in value.split():
            if is_generated_name(token):
                return class_reason(token)
    return None


def css_reason(selector: str) -> str | None:
    shallow = skeleton(selector, hide_parens=False)
    position = POSITION_PSEUDO.search(shallow)
    if position is not None:
        return position_reason(position.group(0))
    for match in CLASS_TOKEN.finditer(shallow):
        if is_generated_name(match.group(1)):
            return class_reason(match.group(1))
    for match in ID_TOKEN.finditer(shallow):
        if is_generated_id(match.group(1)):
            return id_reason(match.group(1))
    from_attribute = attribute_reason(selector)
    if from_attribute is not None:
        return from_attribute
    for alternative in skeleton(selector, hide_parens=True).split(","):
        compounds = [part for part in COMBINATOR.split(alternative.strip()) if part]
        if len(compounds) - 1 >= MAX_COMBINATORS:
            return f"it is a chain of {len(compounds)} nested elements"
    return None


def xpath_reason(path: str) -> str | None:
    position = XPATH_POSITION.search(path)
    if position is not None:
        return position_reason(position.group(0))
    for match in XPATH_CLASS.finditer(path):
        for token in (match.group(1) or match.group(2) or "").split():
            if is_generated_name(token):
                return class_reason(token)
    if path.startswith("/") and not path.startswith("//"):
        return "it is an absolute path from the document root"
    steps = [step for step in skeleton(path, hide_parens=True).split("/") if step]
    if len(steps) >= MAX_XPATH_STEPS:
        return f"it is a chain of {len(steps)} steps"
    return None


def part_reason(part: str) -> str | None:
    part = part.strip()
    if not part or part[0] in "\"'" or part.startswith("internal:"):
        return None
    if part.startswith(("/", "(/", "..")):
        return xpath_reason(part)
    engine = ENGINE.match(part)
    if engine is None:
        return css_reason(part)
    name, body = engine.groups()
    if name == "xpath":
        return xpath_reason(body.strip())
    if name == "css":
        return css_reason(body)
    if name == "nth":
        return position_reason(f"nth={body}")
    if name == "id" and is_generated_id(body.strip()):
        return id_reason(body.strip())
    return None


def brittle_selector_reason(selector: str) -> str | None:
    for part in CHAIN_SEPARATOR.split(selector.strip()):
        reason = part_reason(part)
        if reason is not None:
            return reason
    return None


def brittle_selector_message(selector: str, reason: str) -> str:
    return (
        f"Selector {selector!r} is brittle because {reason}; address the element by role and "
        "name, or give it a stable data-testid"
    )
