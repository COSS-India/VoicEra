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

# Colours, radii and fonts follow the web app's "Signal" tokens (frontend globals.css).
# Plus Jakarta Sans and IBM Plex Mono load only in clients that allow web fonts
# (Apple Mail, iOS); the rest use the system fonts after them.
_FONT = "'Plus Jakarta Sans',-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif"
_MONO = "'IBM Plex Mono','SFMono-Regular',Consolas,'Liberation Mono',Menlo,monospace"
_FONTS_URL = (
    "https://fonts.googleapis.com/css2?family=IBM+Plex+Mono:wght@600"
    "&family=Plus+Jakarta+Sans:wght@400;600;700&display=swap"
)
_CANVAS = "#fbfaf7"
_LINE = "#e8e4dc"
_HAIRLINE = "#f1eee8"
_INK = "#14161a"
_BODY = "#4c5460"
_MUTED = "#6b7280"
_ACCENT = "#1f4ee8"
_PALE = "#eef1fe"
_BLUE_SOFT = "#dde4fc"
_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]+")
_SUBJECT_VALUE_LIMIT = 80
_FOOTER = "VoicEra · An initiative of AI4Inclusion"
# Served by the frontend from public/email/; 80x105 px (5x) for a 16x21 slot. The black
# mark has a white outline: invisible on the white card, and it keeps the mark readable
# where a client forces dark mode (Gmail and Outlook apps recolour the page, not images).
_LOGO_PATH = "/email/voicera-logo.png"
_LOGO_WIDTH, _LOGO_HEIGHT = 16, 21
_BRAND_LINE_HEIGHT = 24
# Fills the inbox preview after the preheader so it doesn't run on into the body text.
_PREVIEW_FILLER = "&#847;&zwnj;&nbsp;" * 80

# Light only, like the web app. Outlook for Windows renders with Word: it gets a fixed
# 560 px column (it ignores max-width), system fonts, and 96 dpi so images don't rescale.
# The Apple data-detector rule sits in its own <style> because Gmail drops a whole block
# over one selector it doesn't support.
_LAYOUT = Template(
    """<!DOCTYPE html>
<html lang="en" dir="ltr" xmlns:o="urn:schemas-microsoft-com:office:office">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="x-apple-disable-message-reformatting">
<meta name="format-detection" content="telephone=no, date=no, address=no, email=no, url=no">
<meta name="color-scheme" content="light">
<meta name="supported-color-schemes" content="light">
<title>$title</title>
<!--[if mso]><noscript><xml><o:OfficeDocumentSettings><o:PixelsPerInch>96</o:PixelsPerInch></o:OfficeDocumentSettings></xml></noscript>
<style>td,p,a,h1,span{font-family:'Segoe UI',Arial,sans-serif !important;}.code{font-family:Consolas,'Courier New',monospace !important;}</style><![endif]-->
<!--[if !mso]><!--><link href="$fonts_url" rel="stylesheet"><!--<![endif]-->
<style>
@media only screen and (max-width:480px){.card{padding:28px 20px 12px !important;}.code{font-size:28px !important;letter-spacing:6px !important;}}
</style>
<style>
:root{color-scheme:light;supported-color-schemes:light;}
a[x-apple-data-detectors]{color:inherit !important;text-decoration:none !important;font:inherit !important;}
</style>
</head>
<body style="margin:0;padding:0;word-spacing:normal;background-color:$canvas;">
<div style="display:none;max-height:0;max-width:0;overflow:hidden;mso-hide:all;font-size:1px;line-height:1px;color:$canvas;opacity:0;">$preheader $filler</div>
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" bgcolor="$canvas" style="background-color:$canvas;">
<tr><td align="center" style="padding:32px 12px;">
<!--[if mso]><table role="presentation" width="560" align="center" cellpadding="0" cellspacing="0" border="0"><tr><td><![endif]-->
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="max-width:560px;margin:0 auto;">
<tr><td class="card" bgcolor="#ffffff" style="padding:36px 32px 20px;background-color:#ffffff;border:1px solid $line;border-radius:11px;font-family:$font;color:$ink;">
$brand
$body
</td></tr>
<tr><td align="center" style="padding:20px 16px 0;font-family:$font;font-size:12px;line-height:18px;color:$muted;">$footer<br>$reason</td></tr>
</table>
<!--[if mso]></td></tr></table><![endif]-->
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
        '<table role="presentation" cellpadding="0" cellspacing="0" border="0" style="margin:0 0 28px;"><tr>'
        '<td style="padding-right:9px;vertical-align:middle;line-height:0;font-size:0;">'
        f'<img src="{_escaped(logo)}" alt="" width="{_LOGO_WIDTH}" height="{_LOGO_HEIGHT}" style="display:block;border:0;"></td>'
        f'<td style="vertical-align:middle;font-size:18px;line-height:{_BRAND_LINE_HEIGHT}px;mso-line-height-rule:exactly;'
        f'font-weight:700;letter-spacing:-0.2px;color:{_INK};">VoicEra</td>'
        "</tr></table>"
    )


def _heading(text: str) -> str:
    return (
        f'<h1 style="margin:0 0 12px;font-size:24px;line-height:32px;font-weight:600;letter-spacing:-0.4px;'
        f'color:{_INK};">{_escaped(text)}</h1>'
    )


def _paragraph(text_html: str, *, small: bool = False) -> str:
    size = "font-size:13px;line-height:20px;" if small else "font-size:15px;line-height:24px;"
    return f'<p style="margin:0 0 16px;{size}color:{_MUTED if small else _BODY};">{text_html}</p>'


def _button(label: str, url: str) -> str:
    """Ink button like the app's primary action. Outlook for Windows ignores padding on
    links, so the hidden em spaces and mso-text-raise rebuild it there and keep the
    whole button clickable (pattern from goodemailcode.com/email-code/link-button)."""
    return (
        '<table role="presentation" cellpadding="0" cellspacing="0" border="0" style="margin:8px 0 20px;"><tr><td>'
        f'<a href="{_escaped(url)}" style="display:inline-block;padding:0.8em 1.5em;background-color:{_INK};'
        f'border-radius:6px;font-family:{_FONT};font-size:15px;line-height:20px;font-weight:600;color:#ffffff;'
        f'text-decoration:none;mso-padding-alt:0;text-underline-color:{_INK};">'
        '<!--[if mso]><i style="mso-font-width:150%;mso-text-raise:160%;" hidden>&emsp;</i>'
        '<span style="mso-text-raise:80%;"><![endif]-->'
        f"{_escaped(label)}"
        '<!--[if mso]></span><i style="mso-font-width:150%;" hidden>&emsp;&#8203;</i><![endif]-->'
        "</a></td></tr></table>"
    )


def _code_box(code: str) -> str:
    # The left padding is wider by the letter spacing, which also follows the last digit.
    return (
        f'<p class="code" style="margin:0 0 16px;padding:18px 16px 18px 24px;background-color:{_PALE};'
        f'border:1px solid {_BLUE_SOFT};border-radius:9px;text-align:center;font-family:{_MONO};'
        f'font-size:32px;line-height:40px;font-weight:600;letter-spacing:8px;color:{_INK};">{_escaped(code)}</p>'
    )


def _written_out(url: str) -> str:
    link = f'<a href="{_escaped(url)}" style="color:{_ACCENT};word-break:break-all;">{_escaped(url)}</a>'
    return (
        f'<p style="margin:8px 0 16px;padding-top:16px;border-top:1px solid {_HAIRLINE};font-size:13px;'
        f'line-height:20px;color:{_MUTED};">Button not working? Paste this into your browser:<br>{link}</p>'
    )


def _page(title: str, body: str, *, preheader: str, reason: str) -> str:
    """Wrap a body built from the escaping helpers above in the shared layout.
    ``preheader`` is the inbox preview line; it never appears in the opened email."""
    return _LAYOUT.substitute(
        title=_escaped(title),
        preheader=_escaped(preheader),
        filler=_PREVIEW_FILLER,
        brand=_brand(),
        body=body,
        footer=_escaped(_FOOTER),
        reason=_escaped(reason),
        fonts_url=_escaped(_FONTS_URL),
        font=_FONT,
        canvas=_CANVAS,
        line=_LINE,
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
    body = _heading(heading) + _paragraph(_escaped(intro)) + _code_box(code) + _paragraph(_escaped(note), small=True)
    return EmailMessage(
        to=to,
        subject=f"{code} is your VoicEra code",
        html=_page(heading, body, preheader=intro, reason=reason),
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
        html=_page("Reset your password", body, preheader=note, reason=reason),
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
    intro = f"{inviter} added you as {role_label}. Accept to build and test voice agents with the team."
    body = (
        _heading(heading)
        + _paragraph(
            f'{_escaped(inviter)} added you as <strong style="color:{_INK};">{_escaped(role_label)}</strong>. '
            "Accept to build and test voice agents with the team."
        )
        + _button("Accept invitation", url)
        + _paragraph(_escaped(note), small=True)
        + _written_out(url)
    )
    return EmailMessage(
        to=to,
        subject=f"{inviter} invited you to {org_name} on VoicEra",
        html=_page(heading, body, preheader=intro, reason=reason),
        text=_text(heading, f"{intro}\n{url}", note, reason=reason),
        tag="invitation",
    )
