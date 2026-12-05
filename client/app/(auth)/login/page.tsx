import { TriangleAlert } from "lucide-react";
import type { Metadata } from "next";
import { redirect } from "next/navigation";
import { connection } from "next/server";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { describeReturnPath, readCallbackUrl } from "@/lib/auth/callback-url";
import { getSessionUser } from "@/lib/auth/dal";
import { getLoginOptions } from "@/lib/auth/login-options";
import { loginNoticeFromSearch } from "@/lib/auth/login-notices";
import { toRoute } from "@/lib/routes";
import { loginAction } from "./actions";
import { LoginForm } from "./login-form";
import { LoginNotice, ReturnPathNote } from "./login-notice";

export const metadata: Metadata = {
  title: "Sign in",
};

export default async function LoginPage({ searchParams }: PageProps<"/login">) {
  await connection();
  const query = await searchParams;
  const callbackUrl = readCallbackUrl(query.callbackUrl);

  if (await getSessionUser()) {
    redirect(toRoute(callbackUrl));
  }

  const { passwordEnabled } = getLoginOptions();
  const notice = loginNoticeFromSearch(query.error, query.code);
  const returnPath = describeReturnPath(callbackUrl);

  return (
    <main className="flex flex-1 items-center justify-center p-6">
      <Card className="w-full max-w-sm">
        <CardHeader>
          <CardTitle>
            <h1 className="text-lg font-semibold">Sign in to Tessa</h1>
          </CardTitle>
          <CardDescription>Use your Tessa account to continue.</CardDescription>
        </CardHeader>
        <CardContent className="flex flex-col gap-5">
          {notice ? <LoginNotice code={notice} /> : null}
          {returnPath ? <ReturnPathNote path={returnPath} /> : null}
          {passwordEnabled ? (
            <LoginForm action={loginAction} callbackUrl={callbackUrl} autoFocusEmail />
          ) : (
            <Alert variant="destructive">
              <TriangleAlert aria-hidden="true" />
              <AlertTitle>Sign-in is not configured</AlertTitle>
              <AlertDescription>
                Password sign-in is turned off. Ask an administrator to check the web service
                settings.
              </AlertDescription>
            </Alert>
          )}
        </CardContent>
      </Card>
    </main>
  );
}
