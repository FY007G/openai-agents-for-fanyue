"""EmailSender — sends emails via SMTP.

Migrated from the agent service to the gateway: the gateway is now the
single execution point for outreach actions (email delivery). Reads SMTP
configuration from gateway.env.
"""
import logging
import smtplib
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from typing import Any

from src import config

logger = logging.getLogger(__name__)


class EmailSender:
    """Email delivery client. MVP: SMTP-based."""

    def __init__(
        self,
        smtp_host: str | None = None,
        smtp_port: int = 587,
        smtp_user: str | None = None,
        smtp_password: str | None = None,
        from_address: str | None = None,
        use_tls: bool = True,
    ):
        self._host = smtp_host or config.SMTP_HOST
        self._port = smtp_port or config.SMTP_PORT
        self._user = smtp_user or config.SMTP_USER
        self._password = smtp_password or config.SMTP_PASSWORD
        self._from = from_address or config.SMTP_FROM_ADDRESS
        self._use_tls = use_tls

    async def send(
        self,
        to: str,
        subject: str,
        body: str,
        content_type: str = "html",
    ) -> dict[str, Any]:
        """Send an email and return a result dict.

        Returns: {"success": bool, "message_id": str|None, "error": str|None}
        """
        logger.info("[EmailSender] Sending to=%s subject=%s", to, subject[:80])

        if not self._host or not self._user:
            logger.warning(
                "[EmailSender] SMTP not configured (host=%s user=%s), skipping send",
                self._host, self._user,
            )
            return {"success": False, "message_id": None, "error": "SMTP not configured"}

        try:
            msg = MIMEMultipart("alternative")
            msg["From"] = self._from
            msg["To"] = to
            msg["Subject"] = subject

            if content_type == "html":
                msg.attach(MIMEText(body, "html", "utf-8"))
            else:
                msg.attach(MIMEText(body, "plain", "utf-8"))

            with smtplib.SMTP(self._host, self._port) as server:
                if self._use_tls:
                    server.starttls()
                server.login(self._user, self._password)
                server.sendmail(self._from, [to], msg.as_string())

            logger.info("[EmailSender] Sent successfully to=%s", to)
            return {"success": True, "message_id": None, "error": None}

        except smtplib.SMTPException as e:
            logger.error("[EmailSender] SMTP error sending to=%s: %s", to, e)
            return {"success": False, "message_id": None, "error": str(e)}
        except Exception as e:
            logger.error("[EmailSender] Unexpected error sending to=%s: %s", to, e)
            return {"success": False, "message_id": None, "error": str(e)}
