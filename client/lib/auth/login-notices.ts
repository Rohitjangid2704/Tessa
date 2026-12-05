import {
  formatRetryDelay,
  isLoginErrorCode,
  loginErrorMessages,
  type LoginErrorCode,
} from "./login-errors";

export type LoginNoticeCode = LoginErrorCode;

export type LoginNoticeText = {
  title: string;
  description: string;
};

export type LoginNoticeOptions = {
  retryAfterSeconds?: number | null;
};

function firstValue(value: string | string[] | undefined): string | undefined {
  return Array.isArray(value) ? value[0] : value;
}

export function loginNoticeFromSearch(
  error: string | string[] | undefined,
  code: string | string[] | undefined,
): LoginNoticeCode | null {
  const errorValue = firstValue(error);
  if (!errorValue) {
    return null;
  }
  switch (errorValue) {
    case "CredentialsSignin": {
      const codeValue = firstValue(code);
      return isLoginErrorCode(codeValue) ? codeValue : "invalid_credentials";
    }
    default:
      return "service_unavailable";
  }
}

export function describeLoginNotice(
  code: LoginNoticeCode,
  { retryAfterSeconds = null }: LoginNoticeOptions = {},
): LoginNoticeText {
  switch (code) {
    case "rate_limited":
      return {
        title: "Too many sign-in attempts",
        description:
          retryAfterSeconds === null
            ? loginErrorMessages.rate_limited
            : `Too many sign-in attempts. Try again in ${formatRetryDelay(retryAfterSeconds)}.`,
      };
    case "invalid_credentials":
      return { title: "Sign-in failed", description: loginErrorMessages.invalid_credentials };
    case "service_unavailable":
      return {
        title: "Sign-in is unavailable",
        description: loginErrorMessages.service_unavailable,
      };
  }
}
