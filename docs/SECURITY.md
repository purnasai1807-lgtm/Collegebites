
# 🔐 CollegeBites Security Policy

## Our Commitment

Security is a fundamental part of CollegeBites.

We are committed to protecting customer information, payment transactions, cafeteria operations, and administrative data through secure development practices.

## Supported Versions

| Version | Security Support |
|---|---|
| Current Production Version | Supported |
| Main Development Branch | Supported |
| Older Versions | Not Guaranteed |

## Reporting a Security Vulnerability

If you discover a security vulnerability in CollegeBites, please report it privately to the project maintainers.

Please do not disclose security vulnerabilities through public GitHub Issues.

When reporting a vulnerability, include:

* Description of the vulnerability.
* Steps to reproduce the issue.
* Affected application component.
* Potential security impact.
* Screenshots or logs, with sensitive information removed.
* Suggested remediation, if available.

## Security Areas

CollegeBites focuses on protecting the following areas:

### 1. Authentication & Authorization
* Secure user authentication.
* Role-based access control.
* Protection of administrative operations.
* Restricted access to internal interfaces.

### 2. Payment Security
* Server-side payment verification.
* Secure payment status validation.
* Prevention of unauthorized paid-order creation.
* Protection against payment manipulation.

### 3. Customer Data Protection
* Protection of customer information.
* Restricted access to private receipts.
* Secure order information handling.
* Prevention of unauthorized data exposure.

### 4. QR & Token Security
* Server-side QR verification.
* Secure order identification.
* Validation of pickup operations.
* Prevention of unauthorized order collection.

### 5. Backend Security
* API request validation.
* Secure environment variable management.
* Database access protection.
* Appropriate error handling.
* Protection against unauthorized API requests.

### 6. Infrastructure Security
* Secure deployment configuration.
* Database credential protection.
* Redis connection security.
* Dependency updates.
* Monitoring and operational reliability.

### 7. Automated Dependency and Secret Scanning
* GitHub Actions runs Gitleaks on pushes, pull requests, and a weekly schedule.
* Python requirements and the frontend, mobile, and end-to-end npm lockfiles are audited in CI.
* High and critical dependency findings fail the security workflow; review and upgrade affected packages before promoting a release.
* A clean scan does not replace account-level security controls, production configuration review, or deployment verification.

## Responsible Disclosure

Security researchers and contributors are requested to:

* Act responsibly while investigating vulnerabilities.
* Avoid accessing other users' private information.
* Avoid disrupting production services.
* Never publish credentials or sensitive data.
* Allow maintainers reasonable time to investigate and address reported issues.

## Security Best Practices for Contributors

* Never commit API keys or passwords.
* Never upload production environment files.
* Use `.env.example` for configuration documentation.
* Validate all sensitive backend operations.
* Never trust payment status supplied only by the client.
* Review dependencies regularly.
* Follow secure coding practices.

## Important Notice

CollegeBites does not consider a feature secure merely because it is implemented.

Security controls should be tested and verified before being considered production-ready.

---

**CollegeBites Security Team**

Building a safer and smarter campus dining ecosystem.
