import logging
import os
import re

import discord
import httpx

from apps.telegram_gateway.job_api import (
    DEFAULT_FILE_REQUEST,
    DEFAULT_IMAGE_REQUEST,
    ack_text,
    cancel_by_code,
    chat_file_error,
    confirm_by_code,
    format_job_status,
    parse_button_data,
    post_chat_file,
    post_document_upload,
    post_job_api,
    send_feedback,
)
from apps.telegram_gateway.rate_limit import allow_message

logger = logging.getLogger(__name__)
LINK_MESSAGE = re.compile(r"^!link\s+([A-HJ-NP-Z2-9]{8})\s*$", re.IGNORECASE)


def build_discord_client(bot_name: str) -> discord.Client:
    intents = discord.Intents.none()
    intents.dm_messages = True
    client = discord.Client(intents=intents, max_messages=0)
    core_api_url = os.getenv("CORE_API_URL", "http://127.0.0.1:8000/api/v1").rstrip("/")

    async def send_link_request(message: discord.Message, code: str) -> None:
        token = os.getenv("INTERNAL_TOKEN", "")
        if not token:
            logger.error("Discord link endpoint is not configured")
            await message.channel.send(
                "Dịch vụ liên kết chưa được cấu hình. Vui lòng báo quản trị viên."
            )
            return
        try:
            async with httpx.AsyncClient(timeout=10) as http:
                response = await http.post(
                    f"{core_api_url}/telegram/discord/link",
                    headers={"X-Internal-Token": token},
                    json={"code": code, "discord_user_id": message.author.id},
                )
        except httpx.HTTPError:
            logger.warning("Discord link request could not reach Core API")
            await message.channel.send("Chưa kết nối được hệ thống nhân sự. Vui lòng thử lại sau.")
            return

        if response.is_success:
            await message.channel.send("Đã liên kết Discord với hồ sơ nhân viên.")
        elif response.status_code == 400:
            await message.channel.send("Mã liên kết không hợp lệ, đã dùng hoặc đã hết hạn.")
        elif response.status_code == 409:
            await message.channel.send(
                "Tài khoản không thể liên kết. Vui lòng liên hệ quản trị viên."
            )
        else:
            logger.warning("Discord link request failed with HTTP %s", response.status_code)
            await message.channel.send("Không thể hoàn tất liên kết. Vui lòng thử lại sau.")

    @client.event
    async def on_interaction(interaction: discord.Interaction) -> None:
        if interaction.type != discord.InteractionType.component:
            return
        custom_id = (interaction.data or {}).get("custom_id")
        if interaction.guild is None and str(custom_id or "").startswith("fb:"):
            if not allow_message("discord", interaction.user.id):
                await interaction.response.send_message("Bạn thao tác quá nhanh, vui lòng chờ.")
                return
            await interaction.response.edit_message(view=None)
            text = await send_feedback("discord", interaction.user.id, bot_name, custom_id)
            await interaction.followup.send(text)
            return
        parsed = parse_button_data(custom_id)
        if parsed is None or interaction.guild is not None:
            return
        if not allow_message("discord", interaction.user.id):
            await interaction.response.send_message("Bạn thao tác quá nhanh, vui lòng chờ.")
            return
        action, code = parsed
        # Remove the buttons first so a second click cannot run the action twice.
        await interaction.response.edit_message(view=None)
        if action == "confirm":
            text = await confirm_by_code("discord", interaction.user.id, code, max_chars=1800)
        else:
            text = await cancel_by_code("discord", interaction.user.id, code)
        await interaction.followup.send(text)

    async def submit_text(message: discord.Message, text: str, attachments: list[dict]) -> None:
        payload = {
            "platform": "discord",
            "discord_user_id": message.author.id,
            "bot": bot_name,
            "chat_id": message.channel.id,
            "message_id": message.id,
            "request_text": text,
        }
        if attachments:
            payload["attachments"] = attachments
        response = await post_job_api("/jobs", payload)
        if response is None:
            await message.channel.send("Chưa gửi được yêu cầu vào hàng đợi. Vui lòng thử lại sau.")
        elif response.status_code == 429:
            await message.channel.send(
                "Bạn đang có ba yêu cầu chờ xử lý. Hãy đợi một yêu cầu hoàn tất rồi thử lại."
            )
        elif not response.is_success:
            await message.channel.send("Không thể tiếp nhận yêu cầu. Vui lòng thử lại sau.")
        else:
            result = response.json()
            await message.channel.send(ack_text(result))

    @client.event
    async def on_message(message: discord.Message) -> None:
        if message.author.bot or not isinstance(message.channel, discord.DMChannel):
            return
        if not allow_message("discord", message.author.id):
            await message.channel.send("Bạn gửi tin quá nhanh. Vui lòng chờ một phút rồi thử lại.")
            return

        text = message.content.strip()
        link_match = LINK_MESSAGE.fullmatch(text)
        if link_match:
            await send_link_request(message, link_match.group(1).upper())
            return

        if not await _authorize_message(message, bot_name, core_api_url):
            return

        command = text.casefold()
        if command in {"!start", "!help"}:
            await message.channel.send(
                "Lệnh hiện có: !start, !help, !status, !cancel, !confirm. "
                "Liên kết tài khoản bằng !link MÃ."
            )
        elif command == "!status":
            response = await post_job_api(
                "/jobs/status",
                {
                    "platform": "discord",
                    "discord_user_id": message.author.id,
                    "bot": bot_name,
                },
            )
            if response is None or not response.is_success:
                await message.channel.send(
                    "Chưa lấy được trạng thái yêu cầu. Vui lòng thử lại sau."
                )
            else:
                await message.channel.send(format_job_status(response.json()))
        elif command.startswith("!confirm"):
            parts = text.split()
            if len(parts) > 2 or (
                len(parts) == 2 and not re.fullmatch(r"[A-HJ-NP-Z2-9]{8}", parts[1], re.IGNORECASE)
            ):
                await message.channel.send("Gửi !confirm để xác nhận thao tác đang chờ.")
                return
            code = parts[1] if len(parts) == 2 else None
            await message.channel.send(
                await confirm_by_code("discord", message.author.id, code, max_chars=1800)
            )
        elif command == "!cancel":
            response = await post_job_api(
                "/jobs/cancel",
                {
                    "platform": "discord",
                    "discord_user_id": message.author.id,
                    "bot": bot_name,
                },
            )
            if response is None or not response.is_success:
                await message.channel.send("Chưa hủy được yêu cầu. Vui lòng thử lại sau.")
            else:
                result = response.json()
                if not result["cancelled"]:
                    await message.channel.send("Bạn không có yêu cầu đang chờ hoặc đang chạy.")
                elif result.get("stop_requested"):
                    await message.channel.send(
                        "Đã yêu cầu dừng job đang chạy ở bước an toàn tiếp theo."
                    )
                else:
                    await message.channel.send("Đã hủy yêu cầu đang chờ.")
        elif message.attachments:
            attachment = message.attachments[0]
            if attachment.size > 20_000_000:
                await message.channel.send("File vượt giới hạn 20 MB.")
                return
            try:
                async with httpx.AsyncClient(timeout=45) as http:
                    download = await http.get(attachment.url)
                if not download.is_success or len(download.content) > 20_000_000:
                    raise ValueError("attachment download rejected")
            except (httpx.HTTPError, ValueError):
                await message.channel.send("Không tải được file. Vui lòng thử lại.")
                return
            is_image = (attachment.content_type or "").startswith("image/")
            if not text and not is_image:
                # A bare document keeps the knowledge-base intake (UC-11).
                result = await post_document_upload(
                    "discord", message.author.id, attachment.filename, download.content
                )
                if result is not None and result.is_success:
                    await message.channel.send(
                        "Đã nhận tài liệu và đưa vào kho tri thức. Muốn trợ lý đọc hoặc phân "
                        "tích file, hãy gửi lại file kèm nội dung yêu cầu."
                    )
                    return
                if result is None:
                    await message.channel.send("Chưa tiếp nhận được file. Vui lòng thử lại sau.")
                    return
            uploaded = await post_chat_file(
                "discord", message.author.id, bot_name, attachment.filename, download.content
            )
            if uploaded is None or not uploaded.is_success:
                await message.channel.send(chat_file_error(uploaded))
                return
            info = uploaded.json()
            await submit_text(
                message,
                text or (DEFAULT_IMAGE_REQUEST if is_image else DEFAULT_FILE_REQUEST),
                [{"chat_file_id": info["id"], "filename": info["filename"], "kind": info["kind"]}],
            )
        else:
            await submit_text(message, text, [])

    return client


async def _authorize_message(
    message: discord.Message,
    bot_name: str,
    core_api_url: str,
) -> bool:
    token = os.getenv("INTERNAL_TOKEN", "")
    if not token:
        logger.error("Discord identity endpoint is not configured")
        await message.channel.send("Dịch vụ chưa được cấu hình. Vui lòng báo quản trị viên.")
        return False
    try:
        async with httpx.AsyncClient(timeout=10) as http:
            response = await http.post(
                f"{core_api_url}/telegram/identity",
                headers={"X-Internal-Token": token},
                json={
                    "discord_user_id": message.author.id,
                    "bot": bot_name,
                    "platform": "discord",
                },
            )
    except httpx.HTTPError:
        logger.warning("Discord identity request could not reach Core API")
        await message.channel.send("Chưa kết nối được hệ thống nhân sự. Vui lòng thử lại sau.")
        return False

    if not response.is_success:
        logger.warning("Discord identity request failed with HTTP %s", response.status_code)
        await message.channel.send("Không xác thực được tài khoản. Vui lòng thử lại sau.")
        return False
    result = response.json()
    if result.get("authorized"):
        return True
    if result.get("reason") == "unlinked":
        await message.channel.send(
            "Tài khoản Discord chưa được liên kết với hồ sơ nhân viên. Vui lòng liên hệ HR."
        )
    elif result.get("reason") == "inactive":
        await message.channel.send("Tài khoản hiện không hoạt động. Vui lòng liên hệ HR.")
    else:
        await message.channel.send("Bạn chưa được cấp quyền sử dụng bot này.")
    return False
