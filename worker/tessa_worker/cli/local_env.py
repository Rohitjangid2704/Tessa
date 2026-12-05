"""Environment values for `tessa run`, read from a dotenv style file and the process environment.

On the platform the values of a target live encrypted in the database and come back through
`load_environment`. On the command line there is no database, so this module builds the very same
`ResolvedEnvironment` from two other places. A variable is looked up by the names the manifest
declares, and the order of precedence, lowest first, is:

1. the env file (`NAME=value` lines),
2. the process environment (a real variable of the same name wins over the file),
3. the explicit base URL, which replaces the origin of the URL variables of the interfaces.

Kinds, secrecy, required flags and value checks come from the manifest and from the platform's own
rules in `tessa_api.services.environment`, so a bundle behaves the same locally and on the platform.
"""

import re
from collections.abc import Mapping
from pathlib import Path
from urllib.parse import urlsplit

from tessa_api.schemas.bundle import BundleManifest
from tessa_api.schemas.enums import EnvVarKind
from tessa_api.services.environment import (
    DeclaredVariable,
    effective_secret,
    merge_declarations,
    normalise_value,
    resolve_kind,
    value_problem,
)
from tessa_worker.adapters.auth import EnvironmentValue, ResolvedEnvironment
from tessa_worker.mutation.override import (
    OverrideNotApplicableError,
    normalized_origin,
    override_environment,
    primary_origin,
)

ENV_LINE_PATTERN = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)$")
INLINE_COMMENT_PATTERN = re.compile(r"\s+#")
DOUBLE_QUOTE_ESCAPES = {"n": "\n", "r": "\r", "t": "\t", '"': '"', "\\": "\\"}
PASSWORD_SUFFIX = "_PASSWORD"
ENV_FILE_ENCODING = "utf-8-sig"


class LocalEnvironmentError(Exception):
    """The local environment cannot be built. The message names variables, never their values."""

    def __init__(
        self, message: str, missing: tuple[str, ...] = (), invalid: tuple[str, ...] = ()
    ) -> None:
        super().__init__(message)
        self.missing = missing
        self.invalid = invalid


class LocalEnvironment(ResolvedEnvironment):
    """A `ResolvedEnvironment` whose redactor also hides the password inside secret URLs.

    A DSN is secret as a whole, but a driver error may print only its password. The platform's
    oracle service registers that password separately; here every secret URL gets the same care.
    """

    def secrets(self) -> dict[str, str]:
        secrets = super().secrets()
        for name, value in list(secrets.items()):
            password = embedded_password(value)
            if password:
                secrets.setdefault(name + PASSWORD_SUFFIX, password)
        return secrets


def embedded_password(value: str) -> str | None:
    if "://" not in value:
        return None
    try:
        return urlsplit(value.strip()).password
    except ValueError:
        return None


def closed_value(rest: str) -> bool:
    stripped = rest.strip()
    return not stripped or stripped.startswith("#")


def parse_single_quoted(text: str) -> str | None:
    end = text.find("'", 1)
    if end == -1 or not closed_value(text[end + 1 :]):
        return None
    return text[1:end]


def parse_double_quoted(text: str) -> str | None:
    characters: list[str] = []
    index = 1
    while index < len(text):
        character = text[index]
        if character == '"':
            return "".join(characters) if closed_value(text[index + 1 :]) else None
        if character == "\\" and index + 1 < len(text):
            following = text[index + 1]
            characters.append(DOUBLE_QUOTE_ESCAPES.get(following, character + following))
            index += 2
            continue
        characters.append(character)
        index += 1
    return None


def parse_value(raw: str) -> str | None:
    text = raw.lstrip()
    if not text:
        return ""
    if text[0] == "'":
        return parse_single_quoted(text)
    if text[0] == '"':
        return parse_double_quoted(text)
    if text.startswith("#") and text != raw:
        return ""
    return INLINE_COMMENT_PATTERN.split(text, maxsplit=1)[0].strip()


def parse_env_text(text: str) -> dict[str, str]:
    """Parse `NAME=value` lines; the last assignment of a name wins.

    Blank lines and lines starting with `#` are skipped, an optional `export ` prefix is allowed,
    values may be single or double quoted (double quotes understand \\n, \\r, \\t, \\" and \\\\),
    and an unquoted value ends at a whitespace followed by `#`. A value never spans lines. A broken
    line is reported by its number only, because the line may hold a secret.
    """
    values: dict[str, str] = {}
    broken: list[int] = []
    for number, line in enumerate(text.splitlines(), start=1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        matched = ENV_LINE_PATTERN.match(line)
        value = parse_value(matched.group(2)) if matched is not None else None
        if matched is None or value is None:
            broken.append(number)
            continue
        values[matched.group(1)] = value
    if broken:
        shown = ", ".join(str(number) for number in broken[:20])
        raise LocalEnvironmentError(
            f"the env file has lines that are not NAME=value (line {shown}); "
            "check quotes and that each value stays on one line"
        )
    return values


def read_env_file(path: Path) -> dict[str, str]:
    try:
        text = path.read_text(encoding=ENV_FILE_ENCODING)
    except FileNotFoundError:
        raise LocalEnvironmentError(f"the env file {path} does not exist") from None
    except (OSError, UnicodeDecodeError) as error:
        raise LocalEnvironmentError(
            f"the env file {path} cannot be read ({type(error).__name__})"
        ) from None
    return parse_env_text(text)


def declared_variables(manifest: BundleManifest) -> dict[str, DeclaredVariable]:
    return merge_declarations(
        DeclaredVariable(
            name=variable.name,
            kind=variable.kind.value,
            secret=variable.secret,
            required=variable.required,
            purpose=variable.purpose,
            interfaces=tuple(variable.interfaces),
        )
        for variable in manifest.environment
    )


def chosen_value(name: str, from_file: Mapping[str, str], process_env: Mapping[str, str]) -> str:
    return process_env.get(name) or from_file.get(name) or ""


def collect_values(
    declared: Mapping[str, DeclaredVariable],
    from_file: Mapping[str, str],
    process_env: Mapping[str, str],
) -> tuple[dict[str, EnvironmentValue], list[str]]:
    values: dict[str, EnvironmentValue] = {}
    invalid: list[str] = []
    for name, variable in declared.items():
        raw = chosen_value(name, from_file, process_env)
        if not raw:
            continue
        kind = resolve_kind(name, variable.kind)
        secret = effective_secret(kind, variable.secret)
        problem = value_problem(kind, secret, raw)
        if problem is not None:
            invalid.append(f"{name}: {problem[1]}")
            continue
        values[name] = EnvironmentValue(
            name=name,
            kind=kind,
            secret=secret,
            interface_ids=tuple(variable.interfaces),
            value=normalise_value(kind, raw),
        )
    return values, invalid


def apply_base_url(
    manifest: BundleManifest,
    declared: Mapping[str, DeclaredVariable],
    values: dict[str, EnvironmentValue],
    base_url: str,
) -> dict[str, EnvironmentValue]:
    """Point the interfaces at `base_url`, the way the platform's base URL override does.

    When a URL variable of an interface already has a value, the platform override applies as it
    is: every URL variable on the same origin is moved to the new origin and keeps its path. When
    none has a value yet, every declared URL variable that is linked to an interface and has no
    value gets `base_url` itself; an app that spans several origins needs an env file instead.
    """
    if normalized_origin(base_url) is None:
        raise LocalEnvironmentError(
            "the base URL must be an http or https address such as http://localhost:3000"
        )
    current = ResolvedEnvironment(values.values())
    if primary_origin(manifest, current) is not None:
        try:
            overridden = override_environment(manifest, current, base_url)
        except OverrideNotApplicableError as error:
            raise LocalEnvironmentError(str(error)) from None
        return {value.name: value for value in overridden.all_values()}
    filled = dict(values)
    for name, variable in declared.items():
        kind = resolve_kind(name, variable.kind)
        if kind is EnvVarKind.url and variable.interfaces and name not in filled:
            filled[name] = EnvironmentValue(
                name=name,
                kind=kind,
                secret=effective_secret(kind, variable.secret),
                interface_ids=tuple(variable.interfaces),
                value=base_url.strip().rstrip("/"),
            )
    if len(filled) == len(values):
        raise LocalEnvironmentError(
            "a base URL was given but the bundle declares no URL variable linked to an interface"
        )
    return filled


def failure_message(missing: list[str], invalid: list[str]) -> str:
    parts: list[str] = []
    if missing:
        parts.append("missing required variables: " + ", ".join(missing))
    if invalid:
        parts.append("invalid values: " + "; ".join(invalid))
    return (
        "the local environment is incomplete ("
        + " | ".join(parts)
        + "); set them in the env file or as process environment variables"
    )


def load_local_environment(
    *,
    manifest: BundleManifest,
    env_file: Path | None,
    process_env: Mapping[str, str],
    base_url: str | None,
) -> ResolvedEnvironment:
    """Build the environment of a local run without a database or a vault.

    Only the variables the manifest declares are read; an empty value counts as not set. The
    returned object is a `LocalEnvironment`, a `ResolvedEnvironment`, so `build_adapter_context`,
    `AccessResolver` and the seed and oracle code accept it unchanged. Raises
    `LocalEnvironmentError` for an unreadable env file, a malformed line, a value the platform
    would refuse (for example a URL without a scheme), a bad base URL, or required variables that
    have no value; the error lists variable names and problems, never values.
    """
    declared = declared_variables(manifest)
    from_file = read_env_file(env_file) if env_file is not None else {}
    values, invalid = collect_values(declared, from_file, process_env)
    if base_url is not None and not invalid:
        values = apply_base_url(manifest, declared, values, base_url)
    missing = [
        name for name, variable in declared.items() if variable.required and name not in values
    ]
    if missing or invalid:
        raise LocalEnvironmentError(
            failure_message(missing, invalid), missing=tuple(missing), invalid=tuple(invalid)
        )
    ordered = [values[name] for name in declared if name in values]
    return LocalEnvironment(ordered)
