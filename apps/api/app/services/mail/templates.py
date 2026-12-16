"""The three transactional emails: E1 code, E2 password reset, E3 invitation.

Every value goes through ``_escaped`` before it reaches HTML, so user-controlled
text (organisation names, people's names) can't add markup or links. Values in
subject lines are also cut to one line. Links come only from FRONTEND_URL.
"""

from __future__ import annotations

import html
import re
from string import Template
from typing import Literal
from urllib.parse import urlsplit

from app.config import settings
from app.services.mail.base import EmailMessage

CodePurpose = Literal["signin", "signup"]

_FONT = "-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif"
_MONO = "'SFMono-Regular',Consolas,'Liberation Mono',Menlo,monospace"
_INK = "#14161a"
_MUTED = "#6b7280"
_ACCENT = "#2f4fe0"
_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]+")
_SUBJECT_VALUE_LIMIT = 80
_FOOTER = "VoicEra · An initiative of AI4Inclusion"
# Served by the frontend from public/email/; 69x96 px, drawn a little taller than
# the name's capitals (optically balanced) and sharp on high-density screens.
_LOGO_PATH = "/email/voicera-logo.png"
_LOGO_WIDTH, _LOGO_HEIGHT = 14, 19
_BRAND_LINE_HEIGHT = 24

_LAYOUT = Template(
    """<!DOCTYPE html>
<html lang="en">
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>$title</title></head>
<body style="margin:0;padding:0;background:#f3f4f6;">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="background:#f3f4f6;">
<tr><td align="center" style="padding:24px 12px;">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="max-width:560px;background:#ffffff;border:1px solid #e5e7eb;border-radius:12px;">
<tr><td style="padding:32px;font-family:$font;color:$ink;">
$brand
$body
</td></tr>
</table>
<p style="max-width:560px;margin:16px auto 0;font-family:$font;font-size:12px;line-height:18px;color:$muted;text-align:center;">$footer<br>$reason</p>
</td></tr>
</table>
</body>
</html>"""
)


def _escaped(value: object) -> str:
    return html.escape(str(value), quote=True)


def _one_line(value: str, limit: int = _SUBJECT_VALUE_LIMIT) -> str:
    """Collapse line breaks and control characters, and cut long values."""
    text = " ".join(_CONTROL_CHARS.sub(" ", value or "").split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _host() -> str:
    return urlsplit(settings.FRONTEND_URL).netloc or settings.FRONTEND_URL


def _brand() -> str:
    """The logo and name. The image has no alt text because the name sits beside it,
    so clients that block images still show "VoicEra" once."""
    logo = f"{settings.FRONTEND_URL.rstrip('/')}{_LOGO_PATH}"
    return (
        '<table role="presentation" cellpadding="0" cellspacing="0" border="0" style="margin:0 0 24px;"><tr>'
        '<td style="padding-right:10px;vertical-align:middle;line-height:0;font-size:0;">'
        f'<img src="{_escaped(logo)}" alt="" width="{_LOGO_WIDTH}" height="{_LOGO_HEIGHT}" style="display:block;border:0;"></td>'
        f'<td style="vertical-align:middle;font-size:18px;line-height:{_BRAND_LINE_HEIGHT}px;mso-line-height-rule:exactly;'
        'font-weight:700;">VoicEra</td>'
        "</tr></table>"
    )


def _heading(text: str) -> str:
    return f'<h1 style="margin:0 0 12px;font-size:24px;line-height:32px;">{_escaped(text)}</h1>'


def _paragraph(text_html: str, *, small: bool = False) -> str:
    style = f"font-size:13px;line-height:20px;color:{_MUTED};" if small else "font-size:15px;line-height:24px;"
    return f'<p style="margin:0 0 16px;{style}">{text_html}</p>'


def _button(label: str, url: str) -> str:
    return (
        '<table role="presentation" cellpadding="0" cellspacing="0" border="0" style="margin:8px 0 16px;">'
        f'<tr><td style="background:{_ACCENT};border-radius:8px;">'
        f'<a href="{_escaped(url)}" style="display:inline-block;padding:12px 22px;font-size:15px;'
        f'font-weight:600;color:#ffffff;text-decoration:none;">{_escaped(label)}</a></td></tr></table>'
    )


def _written_out(url: str) -> str:
    link = f'<a href="{_escaped(url)}" style="color:{_ACCENT};word-break:break-all;">{_escaped(url)}</a>'
    return _paragraph(f"Button not working? Paste this into your browser:<br>{link}", small=True)


def _page(title: str, body: str, reason: str) -> str:
    """Wrap a body built from the escaping helpers above in the shared layout."""
    return _LAYOUT.substitute(
        title=_escaped(title),
        brand=_brand(),
        body=body,
        footer=_escaped(_FOOTER),
        reason=_escaped(reason),
        font=_FONT,
        ink=_INK,
        muted=_MUTED,
    )


def _text(*parts: str, reason: str) -> str:
    return "\n\n".join([*parts, f"{_FOOTER}\n{reason}"]) + "\n"


def code_email(to: str, code: str, purpose: CodePurpose, *, expires_minutes: int) -> EmailMessage:
    """E1: a 6-digit sign-in or sign-up code."""
    if purpose == "signup":
        heading = "Confirm your email"
        intro = "Enter this code on the VoicEra sign-up page to verify your email address."
        note = (
            f"This code expires in {expires_minutes} minutes and can only be used once. "
            "Don't share it with anyone. If you didn't request this code, you can ignore this email."
        )
        reason = "This email was sent because this address was entered during a VoicEra sign-up."
    else:
        heading = "Your sign-in code"
        intro = "Enter this code on the VoicEra page you came from."
        note = (
            f"It expires in {expires_minutes} minutes and works once. Don't share it with anyone. "
            "If you didn't ask for it, ignore this email: nobody can sign in without the code."
        )
        reason = f"You got this email because this address was entered on {_host()}."
    code_box = (
        f'<p style="margin:0 0 16px;padding:16px;background:#eef3ff;border-radius:8px;text-align:center;'
        f'font-family:{_MONO};font-size:32px;font-weight:700;letter-spacing:8px;">{_escaped(code)}</p>'
    )
    body = _heading(heading) + _paragraph(_escaped(intro)) + code_box + _paragraph(_escaped(note), small=True)
    return EmailMessage(
        to=to,
        subject=f"{code} is your VoicEra code",
        html=_page(heading, body, reason),
        text=_text(f"{heading}: {code}", intro, note, reason=reason),
        tag="sign-up-code" if purpose == "signup" else "sign-in-code",
    )


def reset_email(to: str, url: str, *, expires_hours: int) -> EmailMessage:
    """E2: a password reset link."""
    hours = f"{expires_hours} hour" + ("" if expires_hours == 1 else "s")
    intro = f"Someone asked to reset the password for {to}. Choose a new one here:"
    note = f"This link works once and expires in {hours}. If you didn't ask, ignore this email; your password stays the same."
    reason = f"You got this email because this address was entered on {_host()}."
    body = (
        _heading("Reset your password")
        + _paragraph(_escaped(intro))
        + _button("Choose a new password", url)
        + _paragraph(_escaped(note), small=True)
        + _written_out(url)
    )
    return EmailMessage(
        to=to,
        subject="Reset your VoicEra password",
        html=_page("Reset your password", body, reason),
        text=_text("Reset your password", f"{intro}\n{url}", note, reason=reason),
        tag="password-reset",
    )


def invitation_email(
    to: str, *, inviter: str, org_name: str, role_label: str, url: str, expires_days: int
) -> EmailMessage:
    """E3: an invitation to join an organisation."""
    inviter = _one_line(inviter)
    org_name = _one_line(org_name)
    heading = f"You're invited to {org_name}"
    note = f"The invitation works once, only for {to}, and expires in {expires_days} days."
    reason = f"You got this email because {inviter} invited this address to their VoicEra organisation."
    body = (
        _heading(heading)
        + _paragraph(
            f"{_escaped(inviter)} added you as <strong>{_escaped(role_label)}</strong>. "
            "Accept to build and test voice agents with the team."
        )
        + _button("Accept invitation", url)
        + _paragraph(_escaped(note), small=True)
        + _written_out(url)
    )
    return EmailMessage(
        to=to,
        subject=f"{inviter} invited you to {org_name} on VoicEra",
        html=_page(heading, body, reason),
        text=_text(
            heading,
            f"{inviter} added you as {role_label}. Accept to build and test voice agents with the team.\n{url}",
            note,
            reason=reason,
        ),
        tag="invitation",
    )
