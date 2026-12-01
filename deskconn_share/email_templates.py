# ruff: noqa: E501
"""Resend email templates. Sync them to Resend with: python -m deskconn_share.email_templates"""

import os

import resend

from deskconn_share.helpers import EMAIL_FROM, EMAIL_TEMPLATE_SHARE

_P = 'style="margin:0 0 16px;font-size:15px;line-height:1.6;"'

TEMPLATES: list[resend.Templates.CreateParams] = [
    {
        "name": "Deskconn Share",
        "alias": EMAIL_TEMPLATE_SHARE,
        "from": EMAIL_FROM,
        "subject": "{{{SENDER}}} shared {{{NAME}}} with you",
        "html": f"""<!doctype html>
<html>
<body style="margin:0;padding:0;background:#f4f5f7;font-family:-apple-system,Segoe UI,Roboto,Helvetica,Arial,sans-serif;color:#1f2937;">
  <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#f4f5f7;padding:32px 16px;">
    <tr><td align="center">
      <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:520px;background:#ffffff;border-radius:8px;overflow:hidden;">
        <tr><td style="background:#111827;padding:20px 32px;color:#ffffff;font-size:20px;font-weight:600;">Deskconn</td></tr>
        <tr><td style="padding:32px;">
          <h1 style="margin:0 0 16px;font-size:22px;font-weight:600;">{{{{{{SENDER}}}}}} shared something with you</h1>
          <p {_P}><strong>{{{{{{NAME}}}}}}</strong></p>
          <p {_P}><a href="{{{{{{LINK}}}}}}" style="display:inline-block;padding:12px 20px;background:#111827;color:#ffffff;border-radius:6px;text-decoration:none;font-weight:600;">Open</a></p>
          <p {_P}>Sign in to Deskconn with this email address to download. The sender's computer must be online.</p>
        </td></tr>
        <tr><td style="padding:20px 32px;border-top:1px solid #e5e7eb;font-size:12px;color:#6b7280;">
          Only you can open this share, after signing in with this email address.
        </td></tr>
      </table>
    </td></tr>
  </table>
</body>
</html>""",
        "text": "{{{SENDER}}} shared {{{NAME}}} with you.\n\nOpen: {{{LINK}}}\n\n"
        "Sign in to Deskconn with this email address to download. The sender's computer must be online.",
        "variables": [
            {"key": "SENDER", "type": "string"},
            {"key": "NAME", "type": "string"},
            {"key": "LINK", "type": "string"},
        ],
    },
]


def sync() -> None:
    """Create or update every template in Resend, then publish it."""
    for template in TEMPLATES:
        try:
            template_id = resend.Templates.get(template["alias"])["id"]
            resend.Templates.update({"id": template_id, **template})
            print(f"updated {template['alias']}")
        except resend.exceptions.ResendError:
            template_id = resend.Templates.create(template)["id"]
            print(f"created {template['alias']}")
        resend.Templates.publish(template_id)


if __name__ == "__main__":
    from dotenv import load_dotenv

    load_dotenv()
    resend.api_key = os.environ["RESEND_API_KEY"]
    sync()
