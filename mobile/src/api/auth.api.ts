import { mobileApi, ownerMobileApi } from "./client";

export const authApi = {
  login: async (payload: { identifier: string; password: string; device_info?: string }) =>
    (await mobileApi.post("/auth/login", payload)).data,

  mfaEnroll: async (mfa_challenge_token: string) =>
    (await mobileApi.post("/auth/mfa/enroll", { mfa_challenge_token })).data,

  mfaEnrollConfirm: async (payload: { mfa_challenge_token: string; code: string }) =>
    (await mobileApi.post("/auth/mfa/enroll/confirm", payload)).data,

  mfaVerify: async (payload: { mfa_challenge_token: string; code?: string; recovery_code?: string }) =>
    (await mobileApi.post("/auth/mfa/verify", payload)).data,

  getOwnerOverview: async () => (await ownerMobileApi.get("/analytics/overview")).data,

  ownerLogout: async () => (await ownerMobileApi.post("/auth/logout")).data,

  register: async (payload: {
    full_name: string;
    email?: string | null;
    phone?: string | null;
    password: string;
    college_id_number?: string | null;
    department?: string | null;
    dietary_preference?: string | null;
    referral_code?: string | null;
  }) => (await mobileApi.post("/auth/register", payload)).data,

  requestPasswordReset: async (payload: { identifier: string }) =>
    (await mobileApi.post("/auth/password-reset/request", payload)).data,

  confirmPasswordReset: async (payload: { token: string; new_password: string }) =>
    (await mobileApi.post("/auth/password-reset/confirm", payload)).data,

  changePassword: async (payload: { current_password: string; new_password: string }) =>
    (await mobileApi.post("/auth/change-password", payload)).data,

  me: async () => (await mobileApi.get("/auth/me")).data,

  logout: async () => (await mobileApi.post("/auth/logout")).data,
};
