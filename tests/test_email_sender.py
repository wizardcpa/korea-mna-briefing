from __future__ import annotations

import os
import unittest
from unittest.mock import MagicMock, patch

from newsclipper.senders.email_sender import send_email_message


class EmailSenderTest(unittest.TestCase):
    def test_missing_email_env_raises(self) -> None:
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(RuntimeError):
                send_email_message("subject", "text", "<p>html</p>")

    def test_email_sender_uses_smtp(self) -> None:
        env = {
            "EMAIL_SMTP_HOST": "smtp.example.com",
            "EMAIL_SMTP_PORT": "587",
            "EMAIL_SMTP_USERNAME": "user@example.com",
            "EMAIL_SMTP_PASSWORD": "secret",
            "EMAIL_FROM": "from@example.com",
            "EMAIL_TO": "to@example.com",
            "EMAIL_USE_TLS": "true",
        }
        smtp = MagicMock()
        smtp.__enter__.return_value = smtp
        with patch.dict(os.environ, env, clear=True), patch("smtplib.SMTP", return_value=smtp) as smtp_cls:
            send_email_message("subject", "text", "<p>html</p>")

        smtp_cls.assert_called_once_with("smtp.example.com", 587, timeout=20)
        smtp.starttls.assert_called_once()
        smtp.login.assert_called_once_with("user@example.com", "secret")
        smtp.send_message.assert_called_once()


if __name__ == "__main__":
    unittest.main()

