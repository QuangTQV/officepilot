import asyncio
import logging
import os
import re

import httpx
from aiogram import Bot, Dispatcher, F, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, Message
from dotenv import load_dotenv

from apps.core.app.logging import configure_logging
from apps.telegram_gateway.job_api import (
    DEFAULT_FILE_REQUEST,
    DEFAULT_IMAGE_REQUEST,
    ack_text,
    cancel_by_code,
    chat_file_error,
    confirm_by_code,
    format_job_status,
    needs_ack,
    parse_button_data,
    post_chat_file,
    post_document_upload,
    post_job_api,
    record_feedback,
)
from apps.telegram_gateway.rate_limit import allow_message

logger = logging.getLogger(__name__)
load_dotenv()
LINK_COMMAND = re.compile(r"^/link(?:@\w+)?\s+([A-HJ-NP-Z2-9]{8})\s*$", re.IGNORECASE)
CORE_API_URL = os.getenv("CORE_API_URL", "http://127.0.0.1:8000/api/v1").rstrip("/")


async def authorize_message(message: Message, bot_name: str, *, platform: str = "telegram") -> bool:
    if message.chat.type != "private":
        return False
    if message.from_user is None:
        return False
    if not allow_message(platform, message.from_user.id):
        await message.answer("Anh/chị gửi tin quá nhanh. Vui lòng chờ một phút rồi thử lại.")
        return False

    internal_token = os.getenv("INTERNAL_TOKEN", "")
    if not internal_token:
        logger.error("Telegram identity endpoint is not configured")
        await message.answer("Dịch vụ chưa được cấu hình. Vui lòng báo quản trị viên.")
        return False

    try:
        async with httpx.AsyncClient(timeout=10) as client:
            response = await client.post(
                f"{CORE_API_URL}/telegram/identity",
                headers={"X-Internal-Token": internal_token},
                json={
                    f"{platform}_user_id": message.from_user.id,
                    "bot": bot_name,
                    "platform": platform,
                },
            )
    except httpx.HTTPError:
        logger.warning("Telegram identity request could not reach Core API")
        await message.answer("Chưa kết nối được hệ thống nhân sự. Vui lòng thử lại sau.")
        return False

    if not response.is_success:
        logger.warning("Telegram identity request failed with HTTP %s", response.status_code)
        await message.answer("Không xác thực được tài khoản. Vui lòng thử lại sau.")
        return False

    result = response.json()
    if result.get("authorized"):
        return True
    if result.get("reason") == "unlinked":
        await message.answer(
            "Tài khoản Telegram chưa được liên kết với hồ sơ nhân viên. Vui lòng liên hệ HR."
        )
    elif result.get("reason") == "inactive":
        await message.answer("Tài khoản hiện không hoạt động. Vui lòng liên hệ HR.")
    else:
        await message.answer("Anh/chị chưa được cấp quyền sử dụng bot này.")
    return False


def build_bot(token: str, bot_name: str) -> tuple[Bot, Dispatcher]:
    bot = Bot(token=token)
    dispatcher = Dispatcher()
    router = Router(name=f"{bot_name}_router")

    @router.message(Command("link"))
    async def link_account(message: Message) -> None:
        if message.chat.type != "private":
            return
        if message.from_user is None or message.text is None:
            await message.answer(
                "Không đọc được yêu cầu liên kết. Hãy thử lại trong chat riêng với bot."
            )
            return
        if not allow_message("telegram", message.from_user.id):
            await message.answer("Anh/chị gửi tin quá nhanh. Vui lòng chờ một phút rồi thử lại.")
            return
        match = LINK_COMMAND.fullmatch(message.text.strip())
        if match is None:
            await message.answer("Cú pháp: /link MÃ_LIÊN_KẾT")
            return

        internal_token = os.getenv("INTERNAL_TOKEN", "")
        if not internal_token:
            logger.error("Telegram link endpoint is not configured")
            await message.answer("Dịch vụ liên kết chưa được cấu hình. Vui lòng báo quản trị viên.")
            return

        try:
            async with httpx.AsyncClient(timeout=10) as client:
                response = await client.post(
                    f"{CORE_API_URL}/telegram/link",
                    headers={"X-Internal-Token": internal_token},
                    json={
                        "code": match.group(1).upper(),
                        "telegram_user_id": message.from_user.id,
                    },
                )
        except httpx.HTTPError:
            logger.warning("Telegram link request could not reach Core API")
            await message.answer("Chưa kết nối được hệ thống nhân sự. Vui lòng thử lại sau.")
            return

        if response.is_success:
            await message.answer("Đã liên kết tài khoản Telegram với hồ sơ nhân viên.")
        elif response.status_code == 400:
            await message.answer("Mã liên kết không hợp lệ, đã dùng hoặc đã hết hạn.")
        elif response.status_code == 409:
            await message.answer("Tài khoản không thể liên kết. Vui lòng liên hệ quản trị viên.")
        else:
            logger.warning("Telegram link request failed with HTTP %s", response.status_code)
            await message.answer("Không thể hoàn tất liên kết. Vui lòng thử lại sau.")

    @router.message(Command("start"))
    async def start(message: Message) -> None:
        if await authorize_message(message, bot_name):
            await message.answer("Xin chào. Gửi /help để xem các lệnh hiện có.")

    @router.message(Command("help"))
    async def help_message(message: Message) -> None:
        if await authorize_message(message, bot_name):
            await message.answer(
                "Lệnh hiện có: /start, /help, /status, /cancel, /confirm, "
                "/new (bắt đầu cuộc trò chuyện mới). "
                "Anh/chị cũng có thể liên kết tài khoản bằng /link MÃ."
            )

    @router.message(Command("status"))
    async def status_message(message: Message) -> None:
        if not await authorize_message(message, bot_name) or message.from_user is None:
            return
        response = await post_job_api(
            "/jobs/status",
            {
                "platform": "telegram",
                "telegram_user_id": message.from_user.id,
                "bot": bot_name,
            },
        )
        if response is None or not response.is_success:
            await message.answer("Chưa lấy được trạng thái yêu cầu. Vui lòng thử lại sau.")
            return
        await message.answer(format_job_status(response.json()))

    @router.message(Command("confirm"))
    async def confirm_message(message: Message) -> None:
        if not await authorize_message(message, bot_name) or message.from_user is None:
            return
        parts = (message.text or "").split()
        if len(parts) > 2 or (
            len(parts) == 2 and not re.fullmatch(r"[A-HJ-NP-Z2-9]{8}", parts[1], re.IGNORECASE)
        ):
            await message.answer("Gửi /confirm để xác nhận thao tác đang chờ.")
            return
        code = parts[1] if len(parts) == 2 else None
        await message.answer(await confirm_by_code("telegram", message.from_user.id, code))

    @router.callback_query(F.data.startswith("fb:"))
    async def feedback_button(callback: CallbackQuery) -> None:
        chat = callback.message.chat if callback.message is not None else None
        if chat is None or chat.type != "private":
            await callback.answer()
            return
        if not allow_message("telegram", callback.from_user.id):
            await callback.answer("Anh/chị thao tác quá nhanh, vui lòng chờ.", show_alert=True)
            return
        recorded, text = await record_feedback(
            "telegram", callback.from_user.id, bot_name, callback.data
        )
        await callback.answer(text, show_alert=len(text) > 60)
        if not recorded:
            return  # keep the buttons so the person can try again
        try:
            await callback.message.edit_reply_markup(reply_markup=None)
        except Exception:
            logger.debug("Could not remove feedback buttons")

    @router.callback_query(F.data.startswith("op:"))
    async def confirmation_button(callback: CallbackQuery) -> None:
        parsed = parse_button_data(callback.data)
        chat = callback.message.chat if callback.message is not None else None
        if parsed is None or chat is None or chat.type != "private":
            await callback.answer()
            return
        if not allow_message("telegram", callback.from_user.id):
            await callback.answer("Anh/chị thao tác quá nhanh, vui lòng chờ.", show_alert=True)
            return
        action, code = parsed
        await callback.answer("Đang xử lý…")
        try:
            # Remove the buttons first so a second tap cannot run the action twice.
            await callback.message.edit_reply_markup(reply_markup=None)
        except Exception:
            logger.debug("Could not remove confirmation buttons")
        if action == "confirm":
            text = await confirm_by_code("telegram", callback.from_user.id, code)
        else:
            text = await cancel_by_code("telegram", callback.from_user.id, code)
        await callback.message.answer(text)

    @router.message(Command("cancel"))
    async def cancel_message(message: Message) -> None:
        if not await authorize_message(message, bot_name) or message.from_user is None:
            return
        response = await post_job_api(
            "/jobs/cancel",
            {
                "platform": "telegram",
                "telegram_user_id": message.from_user.id,
                "bot": bot_name,
            },
        )
        if response is None or not response.is_success:
            await message.answer("Chưa hủy được yêu cầu. Vui lòng thử lại sau.")
            return
        result = response.json()
        if not result["cancelled"]:
            await message.answer("Anh/chị không có yêu cầu đang chờ hoặc đang chạy.")
        elif result.get("stop_requested"):
            await message.answer("Đã yêu cầu dừng job đang chạy ở bước an toàn tiếp theo.")
        else:
            await message.answer("Đã hủy yêu cầu đang chờ.")

    async def submit_text(message: Message, text: str, attachments: list[dict]) -> None:
        payload = {
            "platform": "telegram",
            "telegram_user_id": message.from_user.id,
            "bot": bot_name,
            "chat_id": message.chat.id,
            "message_id": message.message_id,
            "request_text": text,
        }
        if attachments:
            payload["attachments"] = attachments
        response = await post_job_api("/jobs", payload)
        if response is None:
            await message.answer("Chưa gửi được yêu cầu vào hàng đợi. Vui lòng thử lại sau.")
        elif response.status_code == 429:
            await message.answer(
                "Anh/chị đang có ba yêu cầu chờ xử lý. Hãy đợi một yêu cầu hoàn tất rồi thử lại."
            )
        elif not response.is_success:
            await message.answer("Không thể tiếp nhận yêu cầu. Vui lòng thử lại sau.")
        else:
            result = response.json()
            if needs_ack(result):
                await message.answer(ack_text(result))

    @router.message()
    async def unsupported_message(message: Message) -> None:
        if not await authorize_message(message, bot_name) or message.from_user is None:
            return
        if message.document is not None or message.photo:
            if message.document is not None:
                file_id, size = message.document.file_id, message.document.file_size
                filename = message.document.file_name or "document.txt"
            else:
                largest = message.photo[-1]
                file_id, size, filename = largest.file_id, largest.file_size, "anh.jpg"
            if size and size > 20_000_000:
                await message.answer("File vượt giới hạn 20 MB.")
                return
            try:
                telegram_file = await message.bot.get_file(file_id)
                file_stream = await message.bot.download_file(telegram_file.file_path)
                content = file_stream.getvalue()
            except Exception:
                logger.warning("Telegram file download failed")
                await message.answer("Không tải được file. Vui lòng thử lại.")
                return
            caption = (message.caption or "").strip()
            if not caption and message.document is not None:
                # A bare document keeps the knowledge-base intake (UC-11).
                result = await post_document_upload(
                    "telegram", message.from_user.id, filename, content
                )
                if result is not None and result.is_success:
                    await message.answer(
                        "Đã nhận tài liệu và đưa vào kho tri thức. Muốn trợ lý đọc hoặc phân "
                        "tích file, hãy gửi lại file kèm chú thích yêu cầu."
                    )
                    return
                if result is None:
                    await message.answer("Chưa tiếp nhận được file. Vui lòng thử lại sau.")
                    return
                # No upload permission or a format the knowledge base does not take:
                # let the assistant read it instead.
            uploaded = await post_chat_file(
                "telegram", message.from_user.id, bot_name, filename, content
            )
            if uploaded is None or not uploaded.is_success:
                await message.answer(chat_file_error(uploaded))
                return
            info = uploaded.json()
            default = DEFAULT_IMAGE_REQUEST if message.photo else DEFAULT_FILE_REQUEST
            await submit_text(
                message,
                caption or default,
                [{"chat_file_id": info["id"], "filename": info["filename"], "kind": info["kind"]}],
            )
            return
        if message.text is None:
            await message.answer("Hiện chỉ nhận tin nhắn văn bản hoặc file tài liệu.")
            return
        await submit_text(message, message.text, [])

    dispatcher.include_router(router)
    return bot, dispatcher


async def main() -> None:
    configure_logging()
    from apps.telegram_gateway.discord_gateway import (
        build_discord_client,
        resolve_discord_bot_token,
    )
    from apps.workers.heartbeats import heartbeat_loop

    bot_configs = [
        ("TELEGRAM_EMP_BOT_TOKEN", "employee"),
        ("TELEGRAM_EXEC_BOT_TOKEN", "executive"),
    ]
    bots: list[tuple[Bot, Dispatcher]] = []
    for variable, bot_name in bot_configs:
        token = os.getenv(variable, "")
        if token:
            bots.append(build_bot(token, bot_name))
    discord_clients = []
    discord_token = resolve_discord_bot_token()
    if discord_token:
        discord_clients.append((build_discord_client("unified"), discord_token))
    if not bots and not discord_clients:
        raise RuntimeError("Configure at least one Telegram or Discord bot token")

    try:
        tasks = [dispatcher.start_polling(bot) for bot, dispatcher in bots]
        tasks.extend(client.start(token) for client, token in discord_clients)
        tasks.append(heartbeat_loop("telegram_gateway"))
        await asyncio.gather(*tasks)
    finally:
        close_tasks = [bot.session.close() for bot, _ in bots]
        close_tasks.extend(client.close() for client, _ in discord_clients)
        await asyncio.gather(*close_tasks)


if __name__ == "__main__":
    asyncio.run(main())
