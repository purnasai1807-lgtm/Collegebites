from datetime import datetime
from typing import Optional
from uuid import UUID

from pydantic import BaseModel, EmailStr, Field, model_validator

from app.schemas.common import ORMModel


class RegisterCustomerRequest(BaseModel):
    full_name: str = Field(min_length=2, max_length=160)
    email: Optional[EmailStr] = None
    phone: Optional[str] = Field(default=None, min_length=8, max_length=20)
    password: str = Field(min_length=8, max_length=128)
    college_id_number: Optional[str] = Field(default=None, max_length=64)
    department: Optional[str] = Field(default=None, max_length=120)
    dietary_preference: Optional[str] = Field(default=None, max_length=32)
    referral_code: Optional[str] = Field(default=None, max_length=24)
    email_verification_token: Optional[str] = Field(default=None, max_length=256)

    @model_validator(mode="after")
    def validate_contact(self):
        if not self.email and not self.phone:
            raise ValueError("Either email or phone number is required")
        return self


class LoginRequest(BaseModel):
    identifier: str = Field(min_length=3, max_length=160)  # email or phone
    password: str = Field(min_length=1, max_length=128)
    device_info: Optional[str] = Field(default=None, max_length=255)
    portal: Optional[str] = Field(default=None, pattern="^(student|staff|admin|owner)$")


class RefreshTokenRequest(BaseModel):
    refresh_token: str = Field(min_length=16)


class ChangePasswordRequest(BaseModel):
    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=8, max_length=128)


class PasswordResetRequest(BaseModel):
    identifier: str = Field(min_length=3, max_length=160)


class PasswordResetRequestResponse(BaseModel):
    message: str
    email_delivery_configured: bool
    expires_in_minutes: int


class PasswordResetConfirmRequest(BaseModel):
    token: str = Field(min_length=16, max_length=256)
    new_password: str = Field(min_length=8, max_length=128)


class EmailOtpStatusResponse(BaseModel):
    configured: bool
    provider: Optional[str] = None
    backup_providers_count: int = 0
    expiry_minutes: int
    max_attempts: int
    resend_cooldown_seconds: int


class EmailOtpSendRequest(BaseModel):
    email: EmailStr
    purpose: str = Field(pattern="^(register_verify|password_reset)$")


class EmailOtpSendResponse(BaseModel):
    sent: bool
    configured: bool
    message: str
    expires_in_minutes: int
    resend_cooldown_seconds: int


class EmailOtpVerifyRequest(BaseModel):
    email: EmailStr
    purpose: str = Field(pattern="^(register_verify|password_reset)$")
    otp_code: str = Field(min_length=6, max_length=12)


class EmailOtpVerifyResponse(BaseModel):
    verified: bool
    purpose: str
    account_activated: bool = False
    verification_token: Optional[str] = None
    message: str


class EmailOtpPasswordResetConfirmRequest(BaseModel):
    email: EmailStr
    new_password: str = Field(min_length=8, max_length=128)
    otp_code: Optional[str] = Field(default=None, max_length=12)
    verification_token: Optional[str] = Field(default=None, max_length=256)


class UserOut(ORMModel):
    id: UUID
    email: Optional[str]
    phone: Optional[str]
    full_name: str
    user_kind: str
    is_active: bool
    is_verified: bool
    must_change_password: bool = False
    password_changed_at: Optional[datetime] = None
    mfa_enabled: bool = False
    mfa_required: bool = False
    last_login_at: Optional[datetime] = None
    roles: list[str] = []
    permissions: list[str] = []
    assigned_canteen_id: Optional[UUID] = None
    assigned_counter_id: Optional[UUID] = None
    created_at: datetime


class TokenResponse(BaseModel):
    access_token: Optional[str] = None
    refresh_token: Optional[str] = None
    token_type: str = "bearer"
    expires_in_seconds: int = 0
    user: Optional[UserOut] = None
    mfa_required: bool = False
    mfa_setup_required: bool = False
    mfa_challenge_token: Optional[str] = None
    recovery_codes: Optional[list[str]] = None


class MfaEnrollRequest(BaseModel):
    mfa_challenge_token: str = Field(min_length=16, max_length=1024)


class MfaEnrollResponse(BaseModel):
    secret: str
    otpauth_uri: str
    issuer: str
    account_email: str


class MfaEnrollConfirmRequest(BaseModel):
    mfa_challenge_token: str = Field(min_length=16, max_length=1024)
    code: str = Field(min_length=6, max_length=12)


class MfaVerifyRequest(BaseModel):
    mfa_challenge_token: str = Field(min_length=16, max_length=1024)
    code: Optional[str] = Field(default=None, max_length=12)
    recovery_code: Optional[str] = Field(default=None, max_length=24)

    @model_validator(mode="after")
    def validate_code_present(self):
        if not (self.code and self.code.strip()) and not (self.recovery_code and self.recovery_code.strip()):
            raise ValueError("Either a 6-digit authenticator code or a recovery code is required")
        return self


class StaffCreateRequest(BaseModel):
    full_name: str = Field(min_length=2, max_length=160)
    email: EmailStr
    phone: Optional[str] = Field(default=None, min_length=8, max_length=20)
    password: str = Field(min_length=8, max_length=128)
    employee_code: str = Field(min_length=2, max_length=48)
    designation: str = Field(min_length=2, max_length=120)
    role_names: list[str] = Field(min_length=1)
    assigned_canteen_id: Optional[UUID] = None
    assigned_counter_id: Optional[UUID] = None
    assigned_kitchen_id: Optional[UUID] = None


class OwnerCreateRequest(BaseModel):
    full_name: str = Field(min_length=2, max_length=160)
    email: EmailStr
    phone: Optional[str] = Field(default=None, min_length=8, max_length=20)
    password: str = Field(min_length=8, max_length=128)


class UserRoleAssignRequest(BaseModel):
    role_names: list[str] = Field(min_length=1)
    canteen_id: Optional[UUID] = None
    is_active: Optional[bool] = None


class AdminUpdateUserEmailRequest(BaseModel):
    email: EmailStr


class AdminResetUserPasswordRequest(BaseModel):
    new_password: str = Field(min_length=8, max_length=128)
    must_change_password: bool = True
