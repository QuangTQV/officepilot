from __future__ import annotations

import logging
import os
import re
from typing import Any

import discord
import httpx
from discord import app_commands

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
LINK_MESSAGE = re.compile(r"^!link\s+([A-HJ-NP-Z2-9]{8})\s*$", re.IGNORECASE)


def resolve_discord_bot_token() -> str:
    for env_name in ("DISCORD_BOT_TOKEN", "DISCORD_EMP_BOT_TOKEN", "DISCORD_EXEC_BOT_TOKEN"):
        value = os.getenv(env_name, "").strip()
        if value:
            return value
    return ""


def format_myinfo_reply(data: dict[str, Any]) -> str:
    lines = [
        f"**Hồ sơ nhân sự:** {data.get('full_name') or '—'} (`{data.get('employee_code') or '—'}`)"
    ]
    if data.get("company"):
        lines.append(f"• Công ty: {data['company']}")
    if data.get("department") or data.get("position"):
        lines.append(
            f"• Phòng ban / Vị trí: {data.get('department') or '—'} / {data.get('position') or '—'}"
        )
    if data.get("employment_tier"):
        lines.append(f"• Cấp bậc: `{data['employment_tier']}`")
    if data.get("hire_date"):
        lines.append(f"• Ngày vào làm: {data['hire_date']}")
    if data.get("dob") or data.get("gender"):
        lines.append(
            f"• Ngày sinh / Giới tính: {data.get('dob') or '—'} / {data.get('gender') or '—'}"
        )
    if data.get("national_id"):
        lines.append(f"• CCCD: `{data['national_id']}`")
    if data.get("phone"):
        lines.append(f"• Điện thoại: `{data['phone']}`")
    if data.get("work_email") or data.get("personal_email"):
        emails = " · ".join(
            part for part in (data.get("work_email"), data.get("personal_email")) if part
        )
        lines.append(f"• Email: {emails}")
    if data.get("permanent_address"):
        lines.append(f"• Thường trú: {data['permanent_address']}")
    if data.get("temporary_address"):
        lines.append(f"• Tạm trú: {data['temporary_address']}")
    elif data.get("address"):
        lines.append(f"• Địa chỉ: {data['address']}")
    if data.get("emergency_contact_name") or data.get("emergency_contact_phone"):
        ec_parts = [
            data.get("emergency_contact_name"),
            f"({data['emergency_contact_relation']})"
            if data.get("emergency_contact_relation")
            else None,
            data.get("emergency_contact_phone"),
        ]
        lines.append(f"• Liên hệ khẩn cấp: {' '.join(p for p in ec_parts if p)}")
    codes = data.get("codes") or []
    if codes:
        formatted_codes = ", ".join(f"`{c['value']}` ({c['type']})" for c in codes)
        lines.append(f"• Mã nhân sự: {formatted_codes}")
    comp = data.get("compensation")
    if isinstance(comp, dict):
        currency = comp.get("currency") or "VND"
        basis = comp.get("salary_basis") or "GROSS"
        base = comp.get("base_salary")
        if base is not None:
            lines.append(
                f"• Lương cơ bản ({basis}, từ {comp.get('effective_from') or '—'}): "
                f"**{base} {currency}**"
            )
        allowances = comp.get("allowances") or {}
        if isinstance(allowances, dict) and allowances:
            allow_text = ", ".join(f"{k}: {v} {currency}" for k, v in allowances.items())
            lines.append(f"• Phụ cấp: {allow_text}")
        if comp.get("bank_account") or comp.get("bank_name"):
            bank = " · ".join(
                p for p in (comp.get("bank_name"), comp.get("bank_account")) if p
            )
            lines.append(f"• Tài khoản ngân hàng: `{bank}`")
    leave = data.get("leave_balance")
    if isinstance(leave, dict):
        lines.append(
            f"• Phép năm {leave['year']}: còn **{leave['remaining_days']}** / "
            f"{leave['entitled_days']} ngày (đã dùng {leave['used_days']})"
        )
    lines.append(f"• Xe đăng ký hoạt động: {data.get('vehicle_count', 0)}")
    lines.append("_Tin nhắn này chỉ hiển thị riêng cho anh/chị._")
    return "\n".join(lines)[:1950]


def format_vehicles_reply(data: dict[str, Any]) -> str:
    items = data.get("items") or []
    if not items:
        return "Không tìm thấy xe phù hợp trong phạm vi quyền của anh/chị."
    lines = [f"**Danh sách xe ({len(items)}):**"]
    for item in items:
        vtype = "Ô tô" if item.get("vehicle_type") == "car" else "Xe máy"
        parking = "Vé tháng" if item.get("monthly_parking_enrolled") else "Không vé tháng"
        owner = item.get("owner_name") or item.get("employee_code") or "Chưa gán"
        details = " · ".join(
            part for part in (item.get("brand_model"), item.get("color"), vtype, parking) if part
        )
        lines.append(f"• `{item['license_plate']}` — {owner} ({details})")
    return "\n".join(lines)[:1950]


class HRDiscordClient(discord.Client):
    def __init__(self, *, bot_name: str = "unified") -> None:
        intents = discord.Intents.none()
        intents.dm_messages = True
        super().__init__(intents=intents, max_messages=0)
        self.bot_name = bot_name
        self.tree = app_commands.CommandTree(self)

    async def setup_hook(self) -> None:
        guild_id = os.getenv("DISCORD_GUILD_ID", "").strip()
        if guild_id.isdigit():
            guild = discord.Object(id=int(guild_id))
            self.tree.copy_global_to(guild=guild)
            await self.tree.sync(guild=guild)
            logger.info("Synced Discord slash commands to guild %s", guild_id)
        else:
            await self.tree.sync()
            logger.info("Synced global Discord slash commands")


def build_discord_client(bot_name: str = "unified") -> HRDiscordClient:
    client = HRDiscordClient(bot_name=bot_name)
    core_api_url = os.getenv("CORE_API_URL", "http://127.0.0.1:8000/api/v1").rstrip("/")

    async def _post_core(path: str, payload: dict[str, Any]) -> httpx.Response | None:
        token = os.getenv("INTERNAL_TOKEN", "")
        if not token:
            logger.error("INTERNAL_TOKEN is missing for Discord gateway")
            return None
        try:
            async with httpx.AsyncClient(timeout=10) as http:
                return await http.post(
                    f"{core_api_url}{path}",
                    headers={"X-Internal-Token": token},
                    json=payload,
                )
        except httpx.HTTPError:
            logger.warning("Core API request %s failed", path)
            return None

    async def _resolve_role_bot(discord_user_id: int) -> tuple[bool, str, str]:
        for candidate in ("executive", "employee"):
            resp = await _post_core(
                "/telegram/identity",
                {
                    "discord_user_id": str(discord_user_id),
                    "bot": candidate,
                    "platform": "discord",
                },
            )
            if resp is None:
                return (
                    False,
                    "employee",
                    "Chưa kết nối được hệ thống nhân sự. Vui lòng thử lại sau.",
                )
            if not resp.is_success:
                return False, "employee", "Không xác thực được tài khoản. Vui lòng thử lại sau."
            result = resp.json()
            if result.get("authorized"):
                return True, candidate, ""
            reason = result.get("reason")
            if reason == "unlinked":
                return (
                    False,
                    "employee",
                    "Tài khoản Discord chưa được liên kết. Dùng `/link MÃ` từ HR Dashboard.",
                )
            if reason == "inactive":
                return False, "employee", "Tài khoản hiện không hoạt động. Vui lòng liên hệ HR."
        return False, "employee", "Anh/chị chưa được cấp quyền sử dụng bot."

    @client.tree.command(name="link", description="Liên kết tài khoản Discord với hồ sơ nhân sự")
    @app_commands.describe(code="Mã liên kết 8 ký tự cấp từ HR Dashboard")
    async def slash_link(interaction: discord.Interaction, code: str) -> None:
        if not allow_message("discord", interaction.user.id):
            await interaction.response.send_message(
                "Anh/chị gửi yêu cầu quá nhanh. Vui lòng chờ một phút.", ephemeral=True
            )
            return
        cleaned = code.strip().upper()
        if not re.fullmatch(r"[A-HJ-NP-Z2-9]{8}", cleaned):
            await interaction.response.send_message(
                "Mã liên kết phải gồm 8 ký tự hợp lệ.", ephemeral=True
            )
            return
        resp = await _post_core(
            "/telegram/discord/link",
            {"code": cleaned, "discord_user_id": str(interaction.user.id)},
        )
        if resp is None:
            await interaction.response.send_message(
                "Chưa kết nối được hệ thống nhân sự. Vui lòng thử lại sau.", ephemeral=True
            )
        elif resp.is_success:
            await interaction.response.send_message(
                "Đã liên kết Discord với hồ sơ nhân viên.", ephemeral=True
            )
        elif resp.status_code == 400:
            await interaction.response.send_message(
                "Mã liên kết không hợp lệ, đã dùng hoặc đã hết hạn.", ephemeral=True
            )
        else:
            await interaction.response.send_message(
                "Không thể hoàn tất liên kết. Vui lòng liên hệ quản trị viên.", ephemeral=True
            )

    @client.tree.command(
        name="myinfo", description="Xem thông tin hồ sơ, mã nhân sự và phép của bạn"
    )
    async def slash_myinfo(interaction: discord.Interaction) -> None:
        if not allow_message("discord", interaction.user.id):
            await interaction.response.send_message(
                "Anh/chị gửi yêu cầu quá nhanh. Vui lòng chờ một phút.", ephemeral=True
            )
            return
        resp = await _post_core(
            "/discord/fast/myinfo", {"discord_user_id": str(interaction.user.id)}
        )
        if resp is None:
            await interaction.response.send_message(
                "Chưa kết nối được hệ thống nhân sự.", ephemeral=True
            )
        elif resp.is_success:
            await interaction.response.send_message(
                format_myinfo_reply(resp.json()), ephemeral=True
            )
        else:
            detail = (
                resp.json().get("detail")
                if resp.headers.get("content-type", "").startswith("application/json")
                else None
            )
            await interaction.response.send_message(
                detail or "Không thể lấy thông tin hồ sơ.", ephemeral=True
            )

    @client.tree.command(name="xe", description="Tra cứu đăng ký xe gửi tháng (theo quyền)")
    @app_commands.describe(query="Tên nhân viên hoặc biển số (chỉ áp dụng cho quản lý/HR/CEO)")
    async def slash_xe(interaction: discord.Interaction, query: str | None = None) -> None:
        if not allow_message("discord", interaction.user.id):
            await interaction.response.send_message(
                "Anh/chị gửi yêu cầu quá nhanh. Vui lòng chờ một phút.", ephemeral=True
            )
            return
        resp = await _post_core(
            "/discord/fast/vehicles",
            {"discord_user_id": str(interaction.user.id), "query": query},
        )
        if resp is None:
            await interaction.response.send_message(
                "Chưa kết nối được hệ thống nhân sự.", ephemeral=True
            )
        elif resp.is_success:
            await interaction.response.send_message(
                format_vehicles_reply(resp.json()), ephemeral=True
            )
        else:
            detail = (
                resp.json().get("detail")
                if resp.headers.get("content-type", "").startswith("application/json")
                else None
            )
            await interaction.response.send_message(
                detail or "Không thể tra cứu thông tin xe.", ephemeral=True
            )

    @client.tree.command(name="status", description="Kiểm tra trạng thái yêu cầu đang xử lý")
    async def slash_status(interaction: discord.Interaction) -> None:
        ok, role_bot, err = await _resolve_role_bot(interaction.user.id)
        if not ok:
            await interaction.response.send_message(err, ephemeral=True)
            return
        resp = await post_job_api(
            "/jobs/status",
            {
                "platform": "discord",
                "discord_user_id": interaction.user.id,
                "bot": role_bot,
            },
        )
        if resp is None or not resp.is_success:
            await interaction.response.send_message(
                "Chưa lấy được trạng thái yêu cầu.", ephemeral=True
            )
        else:
            await interaction.response.send_message(format_job_status(resp.json()), ephemeral=True)

    @client.tree.command(name="cancel", description="Hủy yêu cầu AI đang chờ hoặc đang chạy")
    async def slash_cancel(interaction: discord.Interaction) -> None:
        ok, role_bot, err = await _resolve_role_bot(interaction.user.id)
        if not ok:
            await interaction.response.send_message(err, ephemeral=True)
            return
        resp = await post_job_api(
            "/jobs/cancel",
            {
                "platform": "discord",
                "discord_user_id": interaction.user.id,
                "bot": role_bot,
            },
        )
        if resp is None or not resp.is_success:
            await interaction.response.send_message("Chưa hủy được yêu cầu.", ephemeral=True)
            return
        result = resp.json()
        if not result["cancelled"]:
            msg = "Anh/chị không có yêu cầu đang chờ hoặc đang chạy."
        elif result.get("stop_requested"):
            msg = "Đã yêu cầu dừng tác vụ đang chạy ở bước an toàn tiếp theo."
        else:
            msg = "Đã hủy yêu cầu đang chờ."
        await interaction.response.send_message(msg, ephemeral=True)

    @client.tree.command(name="ask", description="Hỏi chính sách HR hoặc gửi yêu cầu cho trợ lý AI")
    @app_commands.describe(question="Nội dung câu hỏi hoặc yêu cầu")
    async def slash_ask(interaction: discord.Interaction, question: str) -> None:
        if not allow_message("discord", interaction.user.id):
            await interaction.response.send_message(
                "Anh/chị gửi yêu cầu quá nhanh. Vui lòng chờ một phút.", ephemeral=True
            )
            return
        ok, role_bot, err = await _resolve_role_bot(interaction.user.id)
        if not ok:
            await interaction.response.send_message(err, ephemeral=True)
            return
        await interaction.response.send_message("Đang xử lý...", ephemeral=True)
        try:
            dm_channel = await interaction.user.create_dm()
            target_chat_id = dm_channel.id
        except discord.HTTPException:
            await interaction.edit_original_response(
                content=(
                    "Không mở được tin nhắn riêng (DM). "
                    "Hãy bật cho phép nhận DM từ thành viên máy chủ rồi thử lại."
                )
            )
            return
        resp = await post_job_api(
            "/jobs",
            {
                "platform": "discord",
                "discord_user_id": interaction.user.id,
                "bot": role_bot,
                "chat_id": target_chat_id,
                "message_id": interaction.id,
                "request_text": question.strip(),
            },
        )
        if resp is None:
            await interaction.edit_original_response(
                content="Chưa gửi được yêu cầu vào hàng đợi. Vui lòng thử lại sau."
            )
        elif resp.status_code == 429:
            await interaction.edit_original_response(
                content=(
                    "Anh/chị đang có ba yêu cầu chờ xử lý. "
                    "Hãy đợi một yêu cầu hoàn tất rồi thử lại."
                )
            )
        elif not resp.is_success:
            await interaction.edit_original_response(
                content="Không thể tiếp nhận yêu cầu. Vui lòng thử lại sau."
            )
        else:
            await interaction.edit_original_response(
                content=ack_text(resp.json(), via_dm=True)
            )

    @client.event
    async def on_interaction(interaction: discord.Interaction) -> None:
        if interaction.type != discord.InteractionType.component:
            return
        custom_id = (interaction.data or {}).get("custom_id")
        if interaction.guild is None and str(custom_id or "").startswith("fb:"):
            logger.info("Discord feedback button pressed")
            if not allow_message("discord", interaction.user.id):
                await interaction.response.send_message("Anh/chị thao tác quá nhanh, vui lòng chờ.")
                return
            # Answer Discord within its 3 s limit, then record; buttons stay if it fails.
            await interaction.response.defer()
            authorized, role_bot, reason = await _resolve_role_bot(interaction.user.id)
            if not authorized:
                await interaction.followup.send(reason or "Không xác thực được tài khoản.")
                return
            recorded, text = await record_feedback(
                "discord", interaction.user.id, role_bot, custom_id
            )
            if recorded:
                await interaction.edit_original_response(view=None)
            await interaction.followup.send(text)
            return
        parsed = parse_button_data(custom_id)
        if parsed is None or interaction.guild is not None:
            return
        if not allow_message("discord", interaction.user.id):
            await interaction.response.send_message("Anh/chị thao tác quá nhanh, vui lòng chờ.")
            return
        action, code = parsed
        # Remove the buttons first so a second click cannot run the action twice.
        await interaction.response.edit_message(view=None)
        if action == "confirm":
            text = await confirm_by_code("discord", interaction.user.id, code, max_chars=1800)
        else:
            text = await cancel_by_code("discord", interaction.user.id, code)
        await interaction.followup.send(text)

    async def submit_text(
        message: discord.Message, text: str, attachments: list[dict[str, Any]], *, role_bot: str
    ) -> None:
        payload: dict[str, Any] = {
            "platform": "discord",
            "discord_user_id": message.author.id,
            "bot": role_bot,
            "chat_id": message.channel.id,
            "message_id": message.id,
            "request_text": text,
        }
        if attachments:
            payload["attachments"] = attachments
        status_msg = await message.channel.send("Đang xử lý...")
        response = await post_job_api("/jobs", payload)
        if response is None:
            await status_msg.edit(
                content="Chưa gửi được yêu cầu vào hàng đợi. Vui lòng thử lại sau."
            )
        elif response.status_code == 429:
            await status_msg.edit(
                content=(
                    "Anh/chị đang có ba yêu cầu chờ xử lý. "
                    "Hãy đợi một yêu cầu hoàn tất rồi thử lại."
                )
            )
        elif not response.is_success:
            await status_msg.edit(content="Không thể tiếp nhận yêu cầu. Vui lòng thử lại sau.")
        else:
            result = response.json()
            if needs_ack(result):
                await status_msg.edit(content=ack_text(result))
            else:
                # The worker posts its own "đang xử lý" message and turns it into the answer.
                try:
                    await status_msg.delete()
                except discord.HTTPException:
                    await status_msg.edit(content=ack_text(result))

    @client.event
    async def on_message(message: discord.Message) -> None:
        if message.author.bot or not isinstance(message.channel, discord.DMChannel):
            return
        if not allow_message("discord", message.author.id):
            await message.channel.send(
                "Anh/chị gửi tin quá nhanh. Vui lòng chờ một phút rồi thử lại."
            )
            return

        text = message.content.strip()
        link_match = LINK_MESSAGE.fullmatch(text)
        if link_match:
            resp = await _post_core(
                "/telegram/discord/link",
                {"code": link_match.group(1).upper(), "discord_user_id": str(message.author.id)},
            )
            if resp is not None and resp.is_success:
                await message.channel.send("Đã liên kết Discord với hồ sơ nhân viên.")
            else:
                await message.channel.send("Mã liên kết không hợp lệ, đã dùng hoặc đã hết hạn.")
            return

        ok, role_bot, err = await _resolve_role_bot(message.author.id)
        if not ok:
            await message.channel.send(err)
            return

        command = text.casefold()
        if command in {"!start", "!help"}:
            await message.channel.send(
                "Dùng lệnh slash: `/link`, `/myinfo`, `/xe`, `/ask`, `/status`, `/cancel` "
                "(hoặc gửi tin nhắn trực tiếp trong DM). Gõ `!new` để bắt đầu cuộc trò chuyện mới."
            )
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
                    "bot": role_bot,
                },
            )
            if response is None or not response.is_success:
                await message.channel.send("Chưa hủy được yêu cầu. Vui lòng thử lại sau.")
            else:
                result = response.json()
                if not result["cancelled"]:
                    await message.channel.send("Anh/chị không có yêu cầu đang chờ hoặc đang chạy.")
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
                "discord", message.author.id, role_bot, attachment.filename, download.content
            )
            if uploaded is None or not uploaded.is_success:
                await message.channel.send(chat_file_error(uploaded))
                return
            info = uploaded.json()
            await submit_text(
                message,
                text or (DEFAULT_IMAGE_REQUEST if is_image else DEFAULT_FILE_REQUEST),
                [{"chat_file_id": info["id"], "filename": info["filename"], "kind": info["kind"]}],
                role_bot=role_bot,
            )
        else:
            await submit_text(message, text, [], role_bot=role_bot)

    return client
