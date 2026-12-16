import asyncio
import logging
import os
import re

import httpx
from aiogram import Bot, Dispatcher, Router
from aiogram.filters import Command
from aiogram.types import Message
from dotenv import load_dotenv

from apps.telegram_gateway.job_api import (
    confirm_browser_action,
    confirm_hr_handoff,
    confirm_latest_browser_action,
    confirm_leave_submission,
    confirm_mcp_tool,
    format_handoff_confirmation,
    format_job_status,
    format_leave_confirmation,
    post_document_upload,
    post_job_api,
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
        await message.answer("Bạn gửi tin quá nhanh. Vui lòng chờ một phút rồi thử lại.")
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
        await message.answer("Bạn chưa được cấp quyền sử dụng bot này.")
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
            await message.answer("Bạn gửi tin quá nhanh. Vui lòng chờ một phút rồi thử lại.")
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
                "Lệnh hiện có: /start, /help, /status, /cancel, /confirm. "
                "Bạn cũng có thể liên kết tài khoản bằng /link MÃ."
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
        if len(parts) == 2:
            mcp_response = await confirm_mcp_tool("telegram", message.from_user.id, parts[1])
            if mcp_response is not None and mcp_response.status_code != 404:
                if mcp_response.is_success:
                    result = mcp_response.json()
                    await message.answer(
                        "Đã thực hiện thao tác MCP đã xác nhận.\n"
                        + str(result.get("untrusted_result", "MCP server đã hoàn tất."))[:3500]
                    )
                else:
                    await message.answer(
                        "Không thể thực hiện: yêu cầu đã hết hạn, bị thu hồi hoặc dữ liệu "
                        "không còn hợp lệ."
                    )
                return
            leave_response = await confirm_leave_submission(
                "telegram", message.from_user.id, parts[1]
            )
            if leave_response is not None and leave_response.status_code != 404:
                await message.answer(format_leave_confirmation(leave_response))
                return
            handoff_response = await confirm_hr_handoff("telegram", message.from_user.id, parts[1])
            if handoff_response is not None and handoff_response.status_code != 404:
                await message.answer(format_handoff_confirmation(handoff_response))
                return
            response = await confirm_browser_action("telegram", message.from_user.id, parts[1])
        else:
            response = await confirm_latest_browser_action("telegram", message.from_user.id)
        if response is None or not response.is_success:
            await message.answer(
                "Không có thao tác chờ xác nhận hoặc thao tác không thực hiện được."
            )
            return
        result = response.json()
        await message.answer(
            f"Đã thực hiện thao tác đã xác nhận trên {result.get('title', 'website')}."
        )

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
            await message.answer("Bạn không có yêu cầu đang chờ hoặc đang chạy.")
        elif result.get("stop_requested"):
            await message.answer("Đã yêu cầu dừng job đang chạy ở bước an toàn tiếp theo.")
        else:
            await message.answer("Đã hủy yêu cầu đang chờ.")

    @router.message()
    async def unsupported_message(message: Message) -> None:
        if not await authorize_message(message, bot_name) or message.from_user is None:
            return
        if message.document is not None and message.from_user is not None:
            if message.document.file_size and message.document.file_size > 20_000_000:
                await message.answer("File vượt giới hạn 20 MB.")
                return
            try:
                telegram_file = await message.bot.get_file(message.document.file_id)
                file_stream = await message.bot.download_file(telegram_file.file_path)
                content = file_stream.getvalue()
            except Exception:
                logger.warning("Telegram document download failed")
                await message.answer("Không tải được file. Vui lòng thử lại.")
                return
            result = await post_document_upload(
                "telegram",
                message.from_user.id,
                message.document.file_name or "document.txt",
                content,
            )
            if result is not None and result.is_success:
                await message.answer("Đã nhận tài liệu và đưa vào kho tri thức.")
            elif result is not None and result.status_code == 403:
                await message.answer("Bạn chưa được cấp quyền tải tài liệu lên hệ thống.")
            else:
                await message.answer(
                    "Không thể tiếp nhận file này. Chỉ hỗ trợ PDF, DOCX, TXT, MD tối đa 20 MB."
                )
            return
        if message.text is None:
            await message.answer("Hiện chỉ nhận tin nhắn văn bản hoặc file tài liệu.")
            return
        response = await post_job_api(
            "/jobs",
            {
                "platform": "telegram",
                "telegram_user_id": message.from_user.id,
                "bot": bot_name,
                "chat_id": message.chat.id,
                "message_id": message.message_id,
                "request_text": message.text,
            },
        )
        if response is None:
            await message.answer("Chưa gửi được yêu cầu vào hàng đợi. Vui lòng thử lại sau.")
        elif response.status_code == 429:
            await message.answer(
                "Bạn đang có ba yêu cầu chờ xử lý. Hãy đợi một yêu cầu hoàn tất rồi thử lại."
            )
        elif not response.is_success:
            await message.answer("Không thể tiếp nhận yêu cầu. Vui lòng thử lại sau.")
        else:
            result = response.json()
            position = result.get("queue_position")
            await message.answer(
                f"Đã ghi nhận yêu cầu {str(result['id'])[:8]} ở vị trí {position}. "
                "Worker xử lý chưa được bật; yêu cầu hiện đang chờ."
            )

    dispatcher.include_router(router)
    return bot, dispatcher


async def main() -> None:
    logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
    from apps.telegram_gateway.discord_gateway import build_discord_client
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
    for variable, bot_name in [
        ("DISCORD_EMP_BOT_TOKEN", "employee"),
        ("DISCORD_EXEC_BOT_TOKEN", "executive"),
    ]:
        token = os.getenv(variable, "")
        if token:
            discord_clients.append((build_discord_client(bot_name), token))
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
