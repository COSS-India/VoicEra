import { apiFetch } from "@/lib/api/http";
import type {
  AuthOptions,
  CodeSent,
  LoginResponse,
  OrganisationSummary,
  ResetLinkCheck,
  ResetPasswordResult,
  SignupVerification,
  UserOrganisationsResponse,
  UserProfile,
} from "@/lib/api-types";

export async function login(email: string, password: string): Promise<LoginResponse> {
  return apiFetch<LoginResponse>(
    "/users/login",
    { method: "POST", body: JSON.stringify({ email, password }) },
    false,
  );
}

/** Create an organisation. With email verification on, pass the token from
 * `verifySignUpCode`; an existing account then needs no password. */
export async function signup(
  email: string,
  password: string | undefined,
  organisationName: string,
  name?: string,
  emailVerificationToken?: string,
): Promise<LoginResponse> {
  return apiFetch<LoginResponse>(
    "/users/signup",
    {
      method: "POST",
      body: JSON.stringify({
        email,
        ...(password ? { password } : {}),
        organisation_name: organisationName,
        ...(name ? { name } : {}),
        ...(emailVerificationToken ? { email_verification_token: emailVerificationToken } : {}),
      }),
    },
    false,
  );
}

export async function getMe(): Promise<UserProfile> {
  return apiFetch<UserProfile>("/users/me");
}

/** Every organisation the current user belongs to (for the account page's org switcher). */
export async function getUserOrganisations(): Promise<OrganisationSummary[]> {
  const res = await apiFetch<UserOrganisationsResponse>("/users/organisations");
  return res.organisations;
}

export async function switchOrganisation(orgId: string): Promise<LoginResponse> {
  return apiFetch<LoginResponse>("/users/switch-organisation", {
    method: "POST",
    body: JSON.stringify({ org_id: orgId }),
  });
}

export async function getUserByEmail(email: string): Promise<UserProfile> {
  return apiFetch<UserProfile>(`/users/${encodeURIComponent(email)}`);
}

export async function forgotPassword(email: string): Promise<{ status: string; message: string }> {
  return apiFetch(
    "/users/forgot-password",
    { method: "POST", body: JSON.stringify({ email }) },
    false,
  );
}

export async function resetPassword(token: string, newPassword: string): Promise<ResetPasswordResult> {
  return apiFetch<ResetPasswordResult>(
    "/users/reset-password",
    { method: "POST", body: JSON.stringify({ token, new_password: newPassword }) },
    false,
  );
}

/** Whose reset link this is, before the new-password form is shown. Throws `link_expired`. */
export async function checkResetLink(token: string): Promise<ResetLinkCheck> {
  return apiFetch<ResetLinkCheck>(
    "/users/reset-password/check",
    { method: "POST", body: JSON.stringify({ token }) },
    false,
  );
}

/** Which email features this instance offers (codes and resets need email set up). */
export async function getAuthOptions(): Promise<AuthOptions> {
  return apiFetch<AuthOptions>("/users/auth-options", {}, false);
}

/** Email a sign-in code. The reply is the same whether or not the address has an account. */
export async function requestSignInCode(email: string): Promise<CodeSent> {
  return apiFetch<CodeSent>("/users/login-code", { method: "POST", body: JSON.stringify({ email }) }, false);
}

/** Sign in with an emailed code. Throws `wrong_code` (with `tries_left`), `code_expired` or `locked`. */
export async function verifySignInCode(email: string, code: string): Promise<LoginResponse> {
  return apiFetch<LoginResponse>(
    "/users/login-code/verify",
    { method: "POST", body: JSON.stringify({ email, code }) },
    false,
  );
}

/** Email a code that confirms the address before sign-up. Every address gets one. */
export async function requestSignUpCode(email: string): Promise<CodeSent> {
  return apiFetch<CodeSent>("/users/signup-code", { method: "POST", body: JSON.stringify({ email }) }, false);
}

/** Trade a right sign-up code for a one-time verification token. Throws `wrong_code` or `code_expired`. */
export async function verifySignUpCode(email: string, code: string): Promise<SignupVerification> {
  return apiFetch<SignupVerification>(
    "/users/signup-code/verify",
    { method: "POST", body: JSON.stringify({ email, code }) },
    false,
  );
}
