export const REDACTED = "[redacted]";

const PERSONAL_TOKEN_PATTERN = /ipt_[A-Za-z0-9_-]{5,}/g;
const BEARER_PATTERN = /(\bBearer\s+)[A-Za-z0-9._~+/=-]+/gi;
const SECRET_KEY_WORDS = new Set([
  "password",
  "passwd",
  "secret",
  "secrets",
  "token",
  "dsn",
  "key",
  "apikey",
  "authorization",
  "cookie",
  "overlay",
]);
const EMAIL_PATTERN = /[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}/g;
const JWT_PATTERN = /\beyJ[A-Za-z0-9_-]{6,}\.[A-Za-z0-9_-]{6,}\.[A-Za-z0-9_-]*/g;
const PROVIDER_KEY_PATTERN =
  /\b(?:sk|pk|rk)[-_][A-Za-z0-9_-]{10,}|\b(?:ghp|gho|ghs|github_pat)_[A-Za-z0-9_]{12,}|\bxox[abprs]-[A-Za-z0-9-]{10,}|\bAKIA[0-9A-Z]{16}\b/g;
const CREDENTIAL_URL_PATTERN = /\b([a-z][a-z0-9+.-]*:\/\/)[^\s/@:]+:[^\s/@]+@/gi;
const URL_SECRET_PARAMETER_PATTERN =
  /([?&][a-z_]*(?:token|key|secret|password|passwd|sid|session|code|signature|sig)[a-z_]*=)[^&#\s"']+/gi;
const LABELLED_SECRET_PATTERN =
  /\b(password|passwd|pwd|secret|api[_-]?key|access[_-]?token|auth[_-]?token|refresh[_-]?token|token|authorization)(["']?\s*[:=]\s*["']?)(?=[^\s"'&,;]*\d)[^\s"'&,;]{6,}/gi;
const PLAIN_KEYS =new Set(["target_token", "token_prefix"]);
const MINIMUM_LITERAL_LENGTH = 6;

function keyWords(key: string): string[] {
  return key
    .replace(/([a-z0-9])([A-Z])/g, "$1 $2")
    .toLowerCase()
    .split(/[^a-z0-9]+/)
    .filter((word) => word.length > 0);
}

export function isSecretKey(key: string): boolean {
  if (PLAIN_KEYS.has(key)) {
    return false;
  }
  return keyWords(key).some((word) => SECRET_KEY_WORDS.has(word));
}

class PlainText {
  constructor(readonly value: string) {}

  toJSON(): string {
    return this.value;
  }
}

export function plain(value: string): string {
  return new PlainText(value) as unknown as string;
}

export class Redactor {
  private readonly literals = new Set<string>();

  addLiteral(value: string | undefined | null): void {
    if (value && value.length >= MINIMUM_LITERAL_LENGTH) {
      this.literals.add(value);
    }
  }

  clearLiterals(): void {
    this.literals.clear();
  }

  text(input: string): string {
    let output = input;
    for (const literal of this.literals) {
      output = output.split(literal).join(REDACTED);
    }
    return output.replace(PERSONAL_TOKEN_PATTERN, REDACTED).replace(BEARER_PATTERN, `$1${REDACTED}`);
  }

  page(input: string): string {
    return this.text(input)
      .replace(CREDENTIAL_URL_PATTERN, `$1${REDACTED}@`)
      .replace(URL_SECRET_PARAMETER_PATTERN, `$1${REDACTED}`)
      .replace(LABELLED_SECRET_PATTERN, `$1$2${REDACTED}`)
      .replace(JWT_PATTERN, REDACTED)
      .replace(PROVIDER_KEY_PATTERN, REDACTED)
      .replace(EMAIL_PATTERN, REDACTED);
  }

  value<T>(input: T): T {
    return this.walk(input, false, (text) => this.text(text)) as T;
  }

  pageValue<T>(input: T): T {
    return this.walk(input, false, (text) => this.page(text)) as T;
  }

  private walk(input: unknown, forced: boolean, convert: (text: string) => string): unknown {
    if (input instanceof PlainText) {
      return convert(input.value);
    }
    if (typeof input === "string") {
      return forced ? REDACTED : convert(input);
    }
    if (Array.isArray(input)) {
      return input.map((entry) => this.walk(entry, forced, convert));
    }
    if (typeof input === "object" && input !== null) {
      const output: Record<string, unknown> = {};
      for (const [key, entry] of Object.entries(input)) {
        output[key] = this.walk(entry, forced || isSecretKey(key), convert);
      }
      return output;
    }
    return input;
  }
}
