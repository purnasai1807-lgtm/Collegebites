from html import escape
import logging
from pathlib import Path
import smtplib
from email.message import EmailMessage
from typing import Optional

import httpx

from app.core.config import settings

logger = logging.getLogger("collegebites.email")
_LOGO_ASSET_PATH = Path(__file__).resolve().parent.parent / "assets" / "collegebites-logo.png"
BREVO_SMTP_EMAIL_ENDPOINT = "https://api.brevo.com/v3/smtp/email"


def _wrap_collegebites_email(
    *,
    subject: str,
    inner_html: str,
    subtitle: Optional[str] = None,
    logo_cid: Optional[str] = None,
) -> str:
    sub_text = subtitle or subject
    logo_block = (
        f'<img src="cid:{logo_cid}" alt="CollegeBites" width="44" height="44" '
        'style="display:block;border-radius:10px;border:1px solid #fdedce;background:#fdf8f0;" />'
        if logo_cid
        else (
            '<div style="width:40px;height:40px;line-height:40px;text-align:center;'
            'border-radius:10px;background:#fdedce;color:#76010d;font-weight:900;font-size:18px;">C</div>'
        )
    )
    return f"""<!doctype html>
<html lang="en">
  <head>
    <meta charset="utf-8" />
    <meta name="viewport" content="width=device-width,initial-scale=1" />
    <title>{escape(subject)}</title>
  </head>
  <body style="margin:0;padding:16px;background:#fdf8f0;font-family:Arial,Helvetica,sans-serif;color:#1e293b;">
    <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="max-width:560px;margin:0 auto;background:#ffffff;border:1px solid #e7d7c9;border-radius:16px;overflow:hidden;">
      <tr>
        <td style="background:#76010d;padding:20px 24px;color:#ffffff;">
          <table role="presentation" cellspacing="0" cellpadding="0" width="100%">
            <tr>
              <td width="54" style="vertical-align:middle;">{logo_block}</td>
              <td style="vertical-align:middle;">
                <div style="font-size:20px;font-weight:800;letter-spacing:-0.3px;color:#ffffff;">CollegeBites</div>
                <div style="font-size:12px;color:#fdedce;margin-top:2px;">{escape(sub_text)}</div>
              </td>
            </tr>
          </table>
        </td>
      </tr>
      <tr>
        <td style="padding:24px;font-size:14px;line-height:1.6;color:#1e293b;">
          {inner_html}
        </td>
      </tr>
      <tr>
        <td style="padding:14px 24px;background:#fdf8f0;border-top:1px solid #f1e3d3;font-size:11px;color:#5d010a;text-align:center;">
          CollegeBites Smart Campus Canteen &bull; Secure Account &amp; Order Notifications<br />
          This is an automated security email. Please do not reply or share verification codes with anyone.
        </td>
      </tr>
    </table>
  </body>
</html>"""


def _build_branded_html_email(subject: str, body_text: str, logo_cid: str | None) -> str:
    body_html = "<br />".join(escape(line) for line in body_text.strip().splitlines())
    return _wrap_collegebites_email(subject=subject, inner_html=body_html, logo_cid=logo_cid)


def render_verification_otp_template(otp_code: str, expiry_minutes: int) -> tuple[str, str, str]:
    """Return `(subject, text_body, html_body)` for account email verification OTP."""
    subject = "Verify Your CollegeBites Account"
    text_body = (
        "Welcome to CollegeBites!\n\n"
        f"Your 6-digit email verification code is: {otp_code}\n\n"
        f"This code expires in {expiry_minutes} minutes and can only be used once.\n"
        "Never share this code with anyone. CollegeBites staff will never ask for your code.\n\n"
        "If you did not request this verification, you can safely ignore this email."
    )
    inner_html = f"""
      <h2 style="margin:0 0 10px 0;font-size:20px;color:#380106;">Verify your email address</h2>
      <p style="margin:0 0 18px 0;color:#475569;">
        Use the one-time verification code below to confirm your email and activate your CollegeBites account.
      </p>
      <div style="margin:0 0 18px 0;padding:18px;border-radius:12px;background:#fdf8f0;border:2px dashed #76010d;text-align:center;">
        <div style="font-size:11px;font-weight:700;text-transform:uppercase;letter-spacing:1.4px;color:#76010d;margin-bottom:6px;">
          Email Verification Code
        </div>
        <div style="font-size:32px;font-weight:900;letter-spacing:8px;color:#380106;font-family:'Courier New',monospace;">
          {escape(otp_code)}
        </div>
      </div>
      <p style="margin:0 0 8px 0;font-size:13px;color:#334155;">
        <strong>Expires in {expiry_minutes} minutes</strong> &bull; Single-use code.
      </p>
      <p style="margin:0;font-size:12px;color:#64748b;">
        If you didn't start creating a CollegeBites account, you can safely ignore this email.
      </p>
    """
    return subject, text_body, _wrap_collegebites_email(
        subject=subject, subtitle="Account Verification", inner_html=inner_html
    )


def render_password_reset_otp_template(otp_code: str, expiry_minutes: int) -> tuple[str, str, str]:
    """Return `(subject, text_body, html_body)` for password-reset OTP."""
    subject = "CollegeBites — Password Reset Verification Code"
    text_body = (
        "A password reset was requested for your CollegeBites account.\n\n"
        f"Your 6-digit password reset code is: {otp_code}\n\n"
        f"This code expires in {expiry_minutes} minutes and can only be used once.\n"
        "After resetting your password, all existing signed-in sessions will be signed out for security.\n\n"
        "If you did not request a password reset, please ignore this email and keep your account secure."
    )
    inner_html = f"""
      <h2 style="margin:0 0 10px 0;font-size:20px;color:#380106;">Reset your password</h2>
      <p style="margin:0 0 18px 0;color:#475569;">
        We received a request to reset the password for your CollegeBites account. Enter the code below to continue.
      </p>
      <div style="margin:0 0 18px 0;padding:18px;border-radius:12px;background:#fef2f2;border:2px dashed #991b1b;text-align:center;">
        <div style="font-size:11px;font-weight:700;text-transform:uppercase;letter-spacing:1.4px;color:#991b1b;margin-bottom:6px;">
          Password Reset Code
        </div>
        <div style="font-size:32px;font-weight:900;letter-spacing:8px;color:#450a0a;font-family:'Courier New',monospace;">
          {escape(otp_code)}
        </div>
      </div>
      <p style="margin:0 0 8px 0;font-size:13px;color:#334155;">
        <strong>Expires in {expiry_minutes} minutes</strong> &bull; Single-use code.
      </p>
      <p style="margin:0;font-size:12px;color:#64748b;">
        For your protection, resetting your password signs out active sessions on other devices. If you didn't request this, no action is needed.
      </p>
    """
    return subject, text_body, _wrap_collegebites_email(
        subject=subject, subtitle="Password Reset Security Code", inner_html=inner_html
    )


def render_security_notification_template(title: str, message: str, detail_lines: Optional[list[str]] = None) -> tuple[str, str, str]:
    """Return `(subject, text_body, html_body)` for CollegeBites security notifications."""
    subject = f"CollegeBites Security Notice — {title}"
    details = detail_lines or []
    text_body = f"{title}\n\n{message}"
    if details:
        text_body += "\n\n" + "\n".join(f"- {d}" for d in details)
    text_body += "\n\nIf you did not perform this action, contact a campus administrator immediately."

    details_html = ""
    if details:
        li_html = "".join(f'<li style="margin-bottom:4px;">{escape(d)}</li>' for d in details)
        details_html = (
            f'<div style="margin:14px 0;padding:12px 16px;border-radius:10px;background:#f8fafc;'
            f'border:1px solid #e2e8f0;font-size:12px;color:#334155;">'
            f'<ul style="margin:0;padding-left:18px;">{li_html}</ul></div>'
        )
    inner_html = f"""
      <h2 style="margin:0 0 10px 0;font-size:18px;color:#380106;">{escape(title)}</h2>
      <p style="margin:0 0 12px 0;color:#475569;">{escape(message)}</p>
      {details_html}
      <p style="margin:12px 0 0 0;font-size:12px;color:#64748b;">
        If you did not perform this action, please reset your password immediately and contact campus canteen support.
      </p>
    """
    return subject, text_body, _wrap_collegebites_email(
        subject=subject, subtitle="Security Notification", inner_html=inner_html
    )


def _is_provider_configured(name: str) -> bool:
    if name == "brevo":
        return bool(settings.BREVO_API_KEY.strip() and settings.effective_brevo_sender_email)
    if name == "resend":
        return bool(settings.RESEND_API_KEY.strip())
    if name == "sendgrid":
        return bool(settings.SENDGRID_API_KEY.strip())
    if name == "smtp":
        return bool((settings.SMTP_HOST or "").strip())
    return False


def configured_email_providers() -> list[str]:
    """Return ordered list of configured email providers for dispatch & failover."""
    explicit = (settings.EMAIL_PROVIDER or "").strip().lower()
    if explicit == "none":
        return []
    default_order = ("brevo", "resend", "sendgrid", "smtp")
    providers: list[str] = []
    if explicit:
        if _is_provider_configured(explicit):
            providers.append(explicit)
        if not settings.EMAIL_FAILOVER_ENABLED:
            return providers
    for candidate in default_order:
        if candidate not in providers and _is_provider_configured(candidate):
            providers.append(candidate)
    return providers


def resolve_email_provider() -> Optional[str]:
    """Return the active primary configured transactional email provider or None."""
    providers = configured_email_providers()
    return providers[0] if providers else None


def _looks_like_quota_error(status_code: int, body_text: str) -> bool:
    if status_code in (402, 429):
        return True
    low = (body_text or "").lower()
    return any(tok in low for tok in ("quota", "credit", "not enough", "daily limit", "rate limit", "limit exceeded"))


def _dispatch_via_brevo(
    to_email: str,
    subject: str,
    body_text: str,
    html_body: Optional[str] = None,
) -> tuple[bool, str]:
    api_key = settings.BREVO_API_KEY.strip()
    sender_email = settings.effective_brevo_sender_email
    sender_name = settings.effective_brevo_sender_name
    if not api_key or not sender_email:
        return False, "brevo_not_configured"
    rendered_html = html_body or _build_branded_html_email(subject, body_text, None)
    try:
        resp = httpx.post(
            BREVO_SMTP_EMAIL_ENDPOINT,
            headers={
                "api-key": api_key,
                "accept": "application/json",
                "content-type": "application/json",
            },
            json={
                "sender": {"name": sender_name, "email": sender_email},
                "to": [{"email": to_email}],
                "subject": subject,
                "htmlContent": rendered_html,
                "textContent": body_text,
            },
            timeout=12.0,
        )
        if 200 <= resp.status_code < 300:
            return True, "brevo"
        body_snippet = ""
        try:
            body_snippet = str(getattr(resp, "text", "") or "")[:240]
        except Exception:
            pass
        if _looks_like_quota_error(resp.status_code, body_snippet):
            logger.warning("Brevo email quota/rate limit reached (status=%s, subject=%s)", resp.status_code, subject)
            return False, "brevo_quota_exceeded"
        logger.error("Brevo email delivery rejected (status=%s, subject=%s)", resp.status_code, subject)
        return False, f"brevo_http_{resp.status_code}"
    except httpx.TimeoutException:
        logger.error("Brevo email delivery timed out (subject=%s)", subject)
        return False, "brevo_timeout"
    except httpx.HTTPError as exc:
        logger.error("Brevo email delivery failed (subject=%s): %s", subject, type(exc).__name__)
        return False, f"brevo_error:{type(exc).__name__}"


def _dispatch_via_smtp(
    to_email: str,
    subject: str,
    body_text: str,
    html_body: Optional[str] = None,
) -> tuple[bool, str]:
    host = (settings.SMTP_HOST or "").strip()
    if not host:
        return False, "smtp_not_configured"

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = settings.effective_smtp_from
    msg["To"] = to_email
    msg.set_content(body_text)

    if html_body:
        msg.add_alternative(html_body, subtype="html")
    else:
        logo_bytes = _LOGO_ASSET_PATH.read_bytes() if _LOGO_ASSET_PATH.is_file() else None
        logo_cid = "collegebites-logo" if logo_bytes else None
        rendered = _build_branded_html_email(subject, body_text, logo_cid)
        msg.add_alternative(rendered, subtype="html")
        if logo_bytes and logo_cid:
            html_part = msg.get_payload()[1]
            html_part.add_related(
                logo_bytes,
                maintype="image",
                subtype="png",
                cid=f"<{logo_cid}>",
                filename="collegebites-logo.png",
            )

    smtp_user = settings.effective_smtp_user
    use_ssl = bool(settings.SMTP_SECURE or settings.SMTP_PORT == 465)
    try:
        if use_ssl:
            with smtplib.SMTP_SSL(host, settings.SMTP_PORT, timeout=12) as smtp:
                if smtp_user and settings.SMTP_PASSWORD:
                    smtp.login(smtp_user, settings.SMTP_PASSWORD)
                smtp.send_message(msg)
        else:
            with smtplib.SMTP(host, settings.SMTP_PORT, timeout=12) as smtp:
                smtp.ehlo()
                try:
                    smtp.starttls()
                    smtp.ehlo()
                except smtplib.SMTPNotSupportedError:
                    pass
                if smtp_user and settings.SMTP_PASSWORD:
                    smtp.login(smtp_user, settings.SMTP_PASSWORD)
                smtp.send_message(msg)
        return True, "smtp"
    except (smtplib.SMTPException, OSError) as exc:
        logger.error("SMTP delivery failed (subject=%s): %s", subject, type(exc).__name__)
        return False, f"smtp_error:{type(exc).__name__}"


def _dispatch_via_resend(
    to_email: str,
    subject: str,
    body_text: str,
    html_body: Optional[str] = None,
) -> tuple[bool, str]:
    api_key = settings.RESEND_API_KEY.strip()
    if not api_key:
        return False, "resend_not_configured"
    rendered_html = html_body or _build_branded_html_email(subject, body_text, None)
    try:
        resp = httpx.post(
            "https://api.resend.com/emails",
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            json={
                "from": settings.effective_smtp_from,
                "to": [to_email],
                "subject": subject,
                "text": body_text,
                "html": rendered_html,
            },
            timeout=12.0,
        )
        if 200 <= resp.status_code < 300:
            return True, "resend"
        body_snippet = ""
        try:
            body_snippet = str(getattr(resp, "text", "") or "")[:240]
        except Exception:
            pass
        if _looks_like_quota_error(resp.status_code, body_snippet):
            logger.warning("Resend email quota/rate limit reached (status=%s, subject=%s)", resp.status_code, subject)
            return False, "resend_quota_exceeded"
        logger.error("Resend email delivery rejected (status=%s, subject=%s)", resp.status_code, subject)
        return False, f"resend_http_{resp.status_code}"
    except httpx.HTTPError as exc:
        logger.error("Resend email delivery failed (subject=%s): %s", subject, type(exc).__name__)
        return False, f"resend_error:{type(exc).__name__}"


def _dispatch_via_sendgrid(
    to_email: str,
    subject: str,
    body_text: str,
    html_body: Optional[str] = None,
) -> tuple[bool, str]:
    api_key = settings.SENDGRID_API_KEY.strip()
    if not api_key:
        return False, "sendgrid_not_configured"
    rendered_html = html_body or _build_branded_html_email(subject, body_text, None)
    try:
        resp = httpx.post(
            "https://api.sendgrid.com/v3/mail/send",
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            json={
                "personalizations": [{"to": [{"email": to_email}]}],
                "from": {"email": settings.effective_smtp_from, "name": settings.effective_brevo_sender_name},
                "subject": subject,
                "content": [
                    {"type": "text/plain", "value": body_text},
                    {"type": "text/html", "value": rendered_html},
                ],
            },
            timeout=12.0,
        )
        if 200 <= resp.status_code < 300:
            return True, "sendgrid"
        body_snippet = ""
        try:
            body_snippet = str(getattr(resp, "text", "") or "")[:240]
        except Exception:
            pass
        if _looks_like_quota_error(resp.status_code, body_snippet):
            logger.warning("SendGrid email quota/rate limit reached (status=%s, subject=%s)", resp.status_code, subject)
            return False, "sendgrid_quota_exceeded"
        logger.error("SendGrid email delivery rejected (status=%s, subject=%s)", resp.status_code, subject)
        return False, f"sendgrid_http_{resp.status_code}"
    except httpx.HTTPError as exc:
        logger.error("SendGrid email delivery failed (subject=%s): %s", subject, type(exc).__name__)
        return False, f"sendgrid_error:{type(exc).__name__}"


def send_password_reset_email(to_email: str, reset_url: str, expiry_minutes: int) -> tuple[bool, str]:
    """Deliver a secure single-use password reset link via the configured transactional email provider."""
    subject = "CollegeBites — Password Reset Request"
    body_text = (
        "A password reset was requested for your CollegeBites account.\n\n"
        f"Reset link (valid for {expiry_minutes} minutes, single use):\n{reset_url}\n\n"
        "If you did not request this reset, you can safely ignore this email — your password will remain unchanged."
    )
    return send_email(to_email, subject, body_text)


def send_verification_otp_email(to_email: str, otp_code: str, expiry_minutes: int) -> tuple[bool, str]:
    """Send 6-digit account verification OTP email using branded CollegeBites template."""
    subject, text_body, html_body = render_verification_otp_template(otp_code, expiry_minutes)
    return send_email(to_email, subject, text_body, html_body=html_body)


def send_password_reset_otp_email(to_email: str, otp_code: str, expiry_minutes: int) -> tuple[bool, str]:
    """Send 6-digit password reset OTP email using branded CollegeBites template."""
    subject, text_body, html_body = render_password_reset_otp_template(otp_code, expiry_minutes)
    return send_email(to_email, subject, text_body, html_body=html_body)


def send_security_notification_email(
    to_email: str,
    title: str,
    message: str,
    detail_lines: Optional[list[str]] = None,
) -> tuple[bool, str]:
    """Send a CollegeBites security notification email (suppressed when EMAIL_OTP_ONLY=True)."""
    if settings.EMAIL_OTP_ONLY:
        return False, "email_otp_only_mode"
    subject, text_body, html_body = render_security_notification_template(title, message, detail_lines)
    return send_email(to_email, subject, text_body, html_body=html_body)


def _dispatch_single_provider(
    provider: str,
    to_email: str,
    subject: str,
    body_text: str,
    *,
    html_body: Optional[str] = None,
) -> tuple[bool, str]:
    if provider == "brevo":
        return _dispatch_via_brevo(to_email, subject, body_text, html_body=html_body)
    if provider == "resend":
        return _dispatch_via_resend(to_email, subject, body_text, html_body=html_body)
    if provider == "sendgrid":
        return _dispatch_via_sendgrid(to_email, subject, body_text, html_body=html_body)
    if provider == "smtp":
        return _dispatch_via_smtp(to_email, subject, body_text, html_body=html_body)
    return False, f"unknown_provider:{provider}"


def send_email(
    to_email: str,
    subject: str,
    body_text: str,
    *,
    html_body: Optional[str] = None,
) -> tuple[bool, str]:
    """Send transactional emails with automatic multi-provider failover (`brevo -> resend -> sendgrid -> smtp`)."""
    if not to_email:
        return False, "missing_recipient"
    providers = configured_email_providers()
    if not providers:
        if settings.is_production:
            logger.error("No email provider configured in production; cannot deliver email (%s)", subject)
        return False, "email_provider_not_configured"

    last_detail = "email_delivery_failed"
    for idx, provider in enumerate(providers):
        ok, detail = _dispatch_single_provider(provider, to_email, subject, body_text, html_body=html_body)
        if ok:
            if idx > 0:
                logger.info("Email delivered via failover provider=%s (subject=%s)", provider, subject)
            return True, provider
        last_detail = detail
        if idx + 1 < len(providers):
            logger.warning(
                "Email provider=%s failed (%s); failing over to next configured provider=%s",
                provider,
                detail,
                providers[idx + 1],
            )
    return False, last_detail
