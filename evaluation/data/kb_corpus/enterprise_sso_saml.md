# Enterprise Single Sign-On (SSO), SAML 2.0, and SCIM Provisioning

## Supported Identity Providers

SupportPilot Enterprise supports Single Sign-On (SSO) via **SAML 2.0** and **OpenID Connect (OIDC)**. Tested identity providers include Okta, Microsoft Entra ID (Azure AD), Google Workspace, OneLogin, and Ping Identity. SAML SSO is available exclusively on the Enterprise plan.

## SAML 2.0 Configuration Parameters

To configure SAML 2.0 in your Identity Provider (IdP), navigate to **Workspace Settings > Security > Single Sign-On** and copy the Service Provider (SP) metadata:
- **ACS URL (Assertion Consumer Service)**: `https://app.supportpilot.ai/api/v1/auth/sso/saml/acs/{org_slug}`
- **SP Entity ID / Audience URI**: `https://app.supportpilot.ai/saml/metadata/{org_slug}`
- **NameID Format**: `urn:oasis:names:tc:SAML:1.1:nameid-format:emailAddress`
- **Required SAML Attributes**: `email` (required), `first_name` (optional), `last_name` (optional), and `role` (optional; defaults to `customer` if omitted).

Upload your IdP XML metadata URL or X.509 signing certificate (PEM format) into SupportPilot, then click **Test SAML Connection** before enabling enforcement.

## Just-in-Time (JIT) Provisioning and SCIM 2.0

When **Just-in-Time (JIT) Provisioning** is enabled, users authenticating via SSO for the first time automatically have a SupportPilot account created under your organization with the mapped role (`admin`, `agent`, or `customer`).

For automated lifecycle management, SupportPilot provides a **SCIM 2.0** endpoint at `https://app.supportpilot.ai/scim/v2`:
- Bearer SCIM tokens are generated under **Workspace Settings > Security > SCIM** and never expire unless rotated.
- SCIM supports creating users, updating profile attributes, mapping IdP groups to SupportPilot roles, and automatically deactivating (`is_active = false`) offboarded employees within **60 seconds** of IdP deprovisioning.

## Enforcing SSO-Only Login and Break-Glass Access

Once SAML SSO is verified, admins can enable **Require SSO for All Members**, which disables password-based login (`/api/v1/auth/login`) for non-admin users in that organization.

To prevent lockouts during an IdP outage, SupportPilot maintains one designated **break-glass admin** bypass URL (`https://app.supportpilot.ai/login?sso_bypass=1`). Break-glass login requires the admin's Argon2 password plus TOTP multi-factor authentication (MFA) and emits a high-priority audit alert.

## X.509 Certificate Rotation

When your IdP signing certificate approaches expiration, SupportPilot supports dual-certificate staging. Add the new secondary X.509 certificate under **SSO Certificates** at least 24 hours before switching your IdP, verify test logins, and then remove the expired certificate with zero downtime.
