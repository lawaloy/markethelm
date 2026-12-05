<!--
DRAFT - NOT LEGAL ADVICE. This document is a plain-language draft written from what
the MarketHelm code collects and stores today. It must be reviewed by a qualified
lawyer (including for GDPR/CCPA obligations) before any customer relies on it.
Values in double braces are filled from the MARKETHELM_OPERATOR_* settings at
runtime; unset values render as visible placeholders.
Bump LEGAL_DOCUMENTS_VERSION in markethelm/legal/__init__.py whenever this text changes.
-->

# Privacy Policy

This policy explains what {{operator_name}} ("we", "us") collects when you use this MarketHelm service, why, and the choices you have.

## What we collect

- **Account details.** Your email address, a one-way hash of your password (we never store the password itself), when you created the account, when you verified your email, and which version of these terms you accepted and when.
- **Watches and alert settings.** The symbols, conditions, and thresholds you watch, the email recipients and webhook URLs you enter for alerts.
- **Setup progress.** Whether you finished or skipped the first-run setup guide.
- **Alert history.** When each alert was sent, the channel used, and whether delivery succeeded.
- **Paper trading settings**, if you use them: simulated balances, positions, limits, and risk decisions.
- **Technical logs.** Server logs record requests (time, path, response status, and the IP address that connected) and errors. For rate limiting we store a one-way hash of your IP address for a short window.

We do not collect payment details, and we do not sell your personal information.

## Cookies and browser storage

MarketHelm does not set tracking or advertising cookies. Your browser stores your sign-in token, and your light or dark theme choice in local storage on your device. Signing out from all sessions revokes your token on the server.

## How we use it

- To run your account, sign you in, verify your email, and reset your password.
- To evaluate your watches and deliver the alerts you asked for.
- To keep the service secure, prevent abuse, and fix problems.
- To send service emails such as verification, password reset, and alerts. We do not send marketing email.

## Who we share it with

- **Email providers** (for example SMTP, SendGrid, or Mailgun, depending on configuration) receive your email address and the content of account and alert emails so they can deliver them.
- **Webhook services** you configure, such as Slack or Discord, receive the alert messages you route to them.
- **Market data providers** such as Finnhub receive requests for stock symbols. We do not send them your personal information.
- **AI summaries**, when enabled, send market data (not your personal information) to an AI provider to write market summaries.
- **Hosting and infrastructure providers** that store the service's database and logs on our behalf.
- Authorities, when the law requires it.

## How long we keep it

Account data, watches, and alert history are kept until you delete your account. Deleting your account permanently removes it and the data stored with it. Logs and backups are deleted after {{log_retention}}.

## Your choices and rights

- You can view and change your watches and alert settings, change your password, and delete your account in the app.
- Depending on where you live, you may have rights to access, correct, export, or delete your data, or to object to some uses. Contact us to make a request.

## Security

Passwords are hashed with scrypt, sessions can be revoked, and access to the service is rate limited. No system is perfectly secure; tell us right away if you think your account has been compromised.

## Children

The service is not meant for children, and we do not knowingly collect their data.

## Changes

We will update the version shown on this page when this policy changes and may ask you to review it again.

## Contact

Privacy questions or requests: {{operator_contact_email}}.
