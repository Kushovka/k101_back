"""
Email service for sending password reset emails.
Uses aiosmtplib for async SMTP operations.
"""
import logging
import secrets
from datetime import datetime, timedelta, timezone
from typing import Optional
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart

import aiosmtplib
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from config import settings
from models import PasswordResetToken, WebUser

logger = logging.getLogger(__name__)


class EmailService:
    """Service for sending emails"""

    @staticmethod
    async def send_email(
        to_email: str,
        subject: str,
        html_content: str,
        text_content: Optional[str] = None
    ) -> bool:
        """
        Отправляет email через SMTP.

        Args:
            to_email: Email получателя
            subject: Тема письма
            html_content: HTML содержимое
            text_content: Текстовое содержимое (fallback)

        Returns:
            True если успешно отправлено, False при ошибке
        """
        if not settings.smtp_username or not settings.smtp_password:
            logger.warning("SMTP credentials not configured. Skipping email send.")
            logger.info(f"[DEV MODE] Would send email to {to_email}: {subject}")
            return True  # В dev mode не падаем

        try:
            # Создаем сообщение
            message = MIMEMultipart("alternative")
            message["From"] = f"{settings.smtp_from_name} <{settings.smtp_from_email}>"
            message["To"] = to_email
            message["Subject"] = subject

            # Добавляем текстовую версию (fallback)
            if text_content:
                part1 = MIMEText(text_content, "plain", "utf-8")
                message.attach(part1)

            # Добавляем HTML версию
            part2 = MIMEText(html_content, "html", "utf-8")
            message.attach(part2)

            # Отправляем через SMTP
            async with aiosmtplib.SMTP(
                hostname=settings.smtp_host,
                port=settings.smtp_port,
                use_tls=False,  # Используем STARTTLS
            ) as smtp:
                await smtp.connect()
                await smtp.starttls()
                await smtp.login(settings.smtp_username, settings.smtp_password)
                await smtp.send_message(message)

            logger.info(f"✓ Email sent successfully to {to_email}")
            return True

        except Exception as e:
            logger.error(f"✗ Failed to send email to {to_email}: {e}", exc_info=True)
            return False

    @staticmethod
    async def send_password_reset_email(
        user: WebUser,
        reset_token: str
    ) -> bool:
        """
        Отправляет письмо для сброса пароля.

        Args:
            user: Пользователь
            reset_token: Токен для сброса пароля

        Returns:
            True если успешно отправлено
        """
        # Проверяем наличие email
        if not user.email:
            logger.error(f"Cannot send password reset email: user {user.username} has no email")
            return False

        # Формируем ссылку для сброса
        reset_url = f"{settings.frontend_url}/reset-password?token={reset_token}"

        html_content = f"""
        <!DOCTYPE html>
        <html>
        <head>
            <meta charset="UTF-8">
            <style>
                body {{ font-family: Arial, sans-serif; line-height: 1.6; color: #333; }}
                .container {{ max-width: 600px; margin: 0 auto; padding: 20px; }}
                .header {{ background: #dc3545; color: white; padding: 30px;
                          text-align: center; border-radius: 10px 10px 0 0; }}
                .content {{ background: #f9f9f9; padding: 30px; border-radius: 0 0 10px 10px; }}
                .button {{ display: inline-block; padding: 15px 30px; background: #dc3545;
                          color: white; text-decoration: none; border-radius: 5px;
                          font-weight: bold; margin: 20px 0; }}
            </style>
        </head>
        <body>
            <div class="container">
                <div class="header">
                    <h1>🔑 Сброс Пароля</h1>
                </div>
                <div class="content">
                    <p>Здравствуйте, <strong>{user.username}</strong>!</p>

                    <p>Вы запросили сброс пароля для вашего аккаунта K101.</p>

                    <p style="text-align: center;">
                        <a href="{reset_url}" class="button">
                            Сбросить Пароль
                        </a>
                    </p>

                    <p>Или скопируйте эту ссылку в браузер:</p>
                    <p style="word-break: break-all; color: #dc3545;">
                        {reset_url}
                    </p>

                    <p><strong>Внимание:</strong> Ссылка действительна в течение 1 часа.</p>

                    <p>Если вы не запрашивали сброс пароля, проигнорируйте это письмо.</p>
                </div>
            </div>
        </body>
        </html>
        """

        text_content = f"""
        Сброс Пароля - K101

        Здравствуйте, {user.username}!

        Вы запросили сброс пароля. Перейдите по ссылке:

        {reset_url}

        Ссылка действительна в течение 1 часа.

        Если вы не запрашивали сброс, проигнорируйте это письмо.
        """

        return await EmailService.send_email(
            to_email=user.email,
            subject="Сброс Пароля - K101",
            html_content=html_content,
            text_content=text_content
        )

    @staticmethod
    async def create_password_reset_token(
        user_id: int,
        db: AsyncSession
    ) -> str:
        """
        Создает токен для сброса пароля.

        Args:
            user_id: ID пользователя
            db: Database session

        Returns:
            Созданный токен (random string)
        """
        # Генерируем случайный токен
        token = secrets.token_urlsafe(32)

        # Создаем запись в БД
        reset_token = PasswordResetToken(
            user_id=user_id,
            token=token,
            expires_at=datetime.now(timezone.utc) + timedelta(hours=1),  # Действителен 1 час
            is_used=False
        )

        db.add(reset_token)
        await db.commit()

        logger.info(f"Created password reset token for user_id={user_id}")
        return token

    @staticmethod
    async def verify_password_reset_token(
        token: str,
        db: AsyncSession
    ) -> Optional[int]:
        """
        Проверяет токен сброса пароля и возвращает user_id если валидный.

        Args:
            token: Password reset token
            db: Database session

        Returns:
            user_id если токен валидный, None если нет
        """
        # Находим токен
        result = await db.execute(
            select(PasswordResetToken).where(
                PasswordResetToken.token == token,
                PasswordResetToken.is_used == False,
                PasswordResetToken.expires_at > datetime.now(timezone.utc)
            )
        )
        reset_token = result.scalar_one_or_none()

        if not reset_token:
            logger.warning(f"Invalid or expired password reset token: {token[:10]}...")
            return None

        # Помечаем токен как использованный
        reset_token.is_used = True
        await db.commit()

        logger.info(f"Password reset token verified for user_id={reset_token.user_id}")
        return reset_token.user_id
