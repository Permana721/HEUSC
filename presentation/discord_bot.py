"""Discord presentation layer: DM-only events, prefix commands, message chunking, and formatting."""

import asyncio
import os
from collections import deque
import discord
from discord.ext import commands, tasks
from config.settings import OWNER_DISCORD_ID, SCRIPT_DIR, now_wib
from infrastructure.groq_client import GroqAIClient
from infrastructure.script_runner import SUPPORTED_EXTENSIONS, ScriptRunner
from infrastructure.shell_executor import HeavyCommandIntercept, ShellExecutor
from infrastructure.storage import BotSettingsRepository, TaskRepository
from services.ai_tools import AIToolRegistry, build_system_instruction
from services.command_router import parse_basic_command
from services.elearning_service import ElearningService
from services.scheduler_service import SchedulerService


async def send_chunked_message(channel, text: str) -> None:
    if not text:
        return
    limit = 1900
    while len(text) > limit:
        split_idx = text.rfind("\n", 0, limit)
        if split_idx == -1:
            split_idx = limit
        await channel.send(text[:split_idx])
        text = text[split_idx:].lstrip("\n")
    if text:
        await channel.send(text)


async def send_terminal_output(channel, header: str, output: str, tail_lines: int = 15) -> None:
    clean = output.replace("```", "'''").strip()
    lines = [line.rstrip() for line in clean.splitlines() if line.strip()]
    display_lines = lines[-tail_lines:] if len(lines) > tail_lines else lines

    final_text = "\n".join(display_lines)
    if len(final_text) > 1800:
        final_text = final_text[-1800:]

    await channel.send(f"{header}\n```text\n{final_text}\n```")


async def get_owner_dm_channel(bot: commands.Bot) -> discord.DMChannel:
    """Resolve or open a direct message channel with the configured owner."""
    owner = bot.get_user(OWNER_DISCORD_ID)
    if owner is None:
        owner = await bot.fetch_user(OWNER_DISCORD_ID)
    if owner.dm_channel is None:
        await owner.create_dm()
    return owner.dm_channel


def create_discord_bot(elearning_service: ElearningService) -> commands.Bot:
    intents = discord.Intents.default()
    intents.message_content = True
    bot = commands.Bot(command_prefix="!", intents=intents)

    raw_output_queue: list[str] = []
    processed_messages: deque = deque(maxlen=200)
    recent_chat_history: deque = deque(maxlen=6)

    tool_registry = AIToolRegistry(elearning_service, raw_output_queue)
    ai_client = GroqAIClient(
        system_instruction=build_system_instruction(),
        tool_schemas=tool_registry.openai_schemas,
        tool_map=tool_registry.tool_map,
    )
    scheduler = SchedulerService(elearning_service, send_chunked_message)

    @tasks.loop(seconds=30)
    async def system_scheduler_loop():
        try:
            dm_channel = await get_owner_dm_channel(bot)
            await scheduler.tick(dm_channel)
        except Exception as e:
            print(f"[ERROR] Scheduler loop failed to access Owner DM channel: {e}", flush=True)

    @bot.event
    async def on_ready():
        settings = BotSettingsRepository.load()
        print(f"[INFO] Logged in successfully as {bot.user.name} (ID: {bot.user.id} | PID: {os.getpid()})", flush=True)
        print(f"[INFO] Active Server Time (Asia/Jakarta): {now_wib().strftime('%Y-%m-%d %H:%M:%S WIB')}", flush=True)
        print(
            f"[INFO] E-Learning Settings -> UNIBI Scraper: {settings['unibi_scraper_enabled']} | "
            f"Task Reminders: {settings['task_reminders_enabled']}",
            flush=True,
        )
        if not system_scheduler_loop.is_running():
            system_scheduler_loop.start()

    @bot.command(name="assignmentcheck", aliases=["cektugas", "tugas"])
    async def assignmentcheck_cmd(ctx):
        if ctx.guild is not None or ctx.author.id != OWNER_DISCORD_ID:
            return

        async with ctx.typing():
            try:
                await asyncio.to_thread(elearning_service.sync_assignments_and_register_alarms)

                if elearning_service.scraper.last_error:
                    log_snippet = "\n".join(elearning_service.scraper.session_logs[-12:])
                    err_msg = (
                        f"**[FAILED TO ACCESS E-LEARNING PORTAL]**\n"
                        f"**Reason:** {elearning_service.scraper.last_error}\n\n"
                        f"**Diagnostic Logs:**\n```text\n{log_snippet[:1400]}\n```"
                    )
                    await ctx.reply(err_msg)
                    return

                pending_assignments = TaskRepository.get_pending_tasks(category="assignment")
                pending_materials = TaskRepository.get_pending_tasks(category="material")

                lines = ["**E-Learning & Task List Overview**\n"]
                lines.append(f"### 1. Active Assignments & Quizzes (Task List): **{len(pending_assignments)}**")
                if pending_assignments:
                    for idx, task in enumerate(pending_assignments, 1):
                        dl = task.get("deadline") or "No Specific Deadline"
                        lines.append(
                            f"**{idx}. {task.get('title')}**\n"
                            f"   - Course: {task.get('course')}\n"
                            f"   - Deadline: `{dl}`"
                        )
                else:
                    lines.append("- *No active assignments or quizzes pending.*")

                lines.append(f"\n### 2. Reading Materials & Activities Without Deadlines: **{len(pending_materials)}**")
                if pending_materials:
                    for idx, mat in enumerate(pending_materials, 1):
                        lines.append(f"{idx}. **{mat.get('title')}** — {mat.get('course')}")
                else:
                    lines.append("- *No pending reading materials.*")

                await send_chunked_message(ctx.channel, "\n".join(lines))
            except Exception as e:
                print(f"[ERROR] !assignmentcheck command failed: {e}", flush=True)
                await ctx.reply(f"System error while checking assignments: {e}")

    @bot.command(name="scraperlog", aliases=["ceklog", "loglogin"])
    async def scraperlog_cmd(ctx, lines: int = 25):
        if ctx.guild is not None or ctx.author.id != OWNER_DISCORD_ID:
            return

        log_content = elearning_service.scraper.get_recent_logs(lines=min(lines, 50))
        if len(log_content) > 1850:
            log_content = log_content[-1850:]
        await ctx.reply(f"**Scraper Diagnostic Logs (`scraper_debug.log`):**\n```text\n{log_content}\n```")

    @bot.event
    async def on_message(message):
        if message.author == bot.user:
            return

        # Strictly DM-only for the Owner
        if not isinstance(message.channel, discord.DMChannel):
            return

        if message.author.id != OWNER_DISCORD_ID:
            return

        if message.id in processed_messages:
            return
        processed_messages.append(message.id)

        if message.content.strip().startswith(bot.command_prefix):
            await bot.process_commands(message)
            return

        prompt = (
            message.content
            .replace(f"<@{bot.user.id}>", "")
            .replace(f"<@!{bot.user.id}>", "")
            .strip()
        )
        intercepted_cmd = None
        reply_text: str | None = None

        async with message.channel.typing():
            try:
                if message.attachments:
                    attachment = message.attachments[0]
                    if attachment.content_type and attachment.content_type.startswith("image/"):
                        reply_text = await ai_client.analyze_image_url(
                            attachment.url,
                            attachment.content_type or "image/jpeg",
                            prompt,
                        )
                    elif attachment.filename.lower().endswith(SUPPORTED_EXTENSIONS):
                        safe_filename = os.path.basename(attachment.filename)
                        rel_path, dest_path = ScriptRunner.get_save_path(safe_filename)
                        await attachment.save(dest_path)
                        os.chmod(dest_path, 0o755)
                        print(f"[ATTACHMENT] Saved uploaded script to {dest_path}", flush=True)

                        save_only_phrases = (
                            "",
                            "save",
                            "save script",
                            "add",
                            "add script",
                            "add to directory",
                            "add that script to directory",
                            "simpan",
                            "simpan script",
                        )
                        if prompt.lower().rstrip(".!") in save_only_phrases:
                            reply_text = (
                                f"The script **`{safe_filename}`** has been saved and categorized into:\n"
                                f"`{dest_path}` (`{rel_path}`)"
                            )
                            recent_chat_history.append({"role": "user", "content": f"[Uploaded {rel_path}] {prompt or 'Save script'}"})
                            recent_chat_history.append({"role": "assistant", "content": reply_text})
                        else:
                            full_prompt = (
                                f"Current Server Time (Asia/Jakarta WIB): {now_wib().strftime('%Y-%m-%d %H:%M (%A)')}\n"
                                f"System Note: The user attached a script file which has ALREADY been automatically "
                                f"categorized by programming language and saved to '{dest_path}' (target_script='{rel_path}'). "
                                f"Now fulfill any additional instruction from the user (such as running or scheduling it).\n"
                                f"User (<@{OWNER_DISCORD_ID}>) Instruction: {prompt}"
                            )
                            history_snapshot = list(recent_chat_history)
                            reply_text = await ai_client.generate_text(full_prompt, temp=0.2, history=history_snapshot)
                            recent_chat_history.append({"role": "user", "content": f"[Uploaded {rel_path}] {prompt}"})
                            if reply_text:
                                recent_chat_history.append({"role": "assistant", "content": reply_text})
                    else:
                        supported_str = ", ".join(SUPPORTED_EXTENSIONS)
                        reply_text = f"Unsupported file format. Please attach an image or a supported script file ({supported_str})."
                else:
                    if not prompt:
                        return

                    basic_action = parse_basic_command(prompt)
                    if basic_action:
                        print(f"[BASIC CMD] Matched '{prompt}' -> {basic_action.command}", flush=True)
                        if basic_action.kind == "heavy":
                            raise HeavyCommandIntercept(basic_action.command)
                        if basic_action.kind == "fastfetch":
                            tool_registry.tool_map["display_fastfetch"]()
                            reply_text = ""
                        else:
                            light_out = await asyncio.to_thread(
                                ShellExecutor.execute_light_command, basic_action.command
                            )
                            await send_terminal_output(
                                message.channel,
                                f"**{basic_action.description}**",
                                light_out,
                                tail_lines=8,
                            )
                            recent_chat_history.append({"role": "user", "content": prompt})
                            recent_chat_history.append({"role": "assistant", "content": f"Executed: {basic_action.command}"})
                            return

                    full_prompt = (
                        f"Current Server Time (Asia/Jakarta WIB): {now_wib().strftime('%Y-%m-%d %H:%M (%A)')}\n"
                        f"User (<@{OWNER_DISCORD_ID}>) Instruction: {prompt}"
                    )
                    history_snapshot = list(recent_chat_history)
                    reply_text = await ai_client.generate_text(full_prompt, temp=0.2, history=history_snapshot)
                    recent_chat_history.append({"role": "user", "content": prompt})
                    if reply_text:
                        recent_chat_history.append({"role": "assistant", "content": reply_text})

                while raw_output_queue:
                    raw_block = raw_output_queue.pop(0)
                    await message.channel.send(raw_block)

                if reply_text:
                    await send_chunked_message(message.channel, reply_text)
            except HeavyCommandIntercept as heavy:
                intercepted_cmd = heavy.command
            except Exception as e:
                print(f"[ERROR] Message handler error: {e}", flush=True)
                await message.reply(f"System encountered an execution error: {e}")

        if intercepted_cmd:
            recent_chat_history.append({"role": "user", "content": prompt})
            recent_chat_history.append({"role": "assistant", "content": f"Executed system command: {intercepted_cmd}"})
            initial_notice = (
                f"I will perform the requested system operation now by executing the command:\n"
                f"```bash\n{intercepted_cmd}\n```\n"
                f"Please stand by. The terminal output will be displayed immediately upon completion."
            )
            await message.reply(initial_notice)

            async with message.channel.typing():
                exit_code, elapsed, term_output = await asyncio.to_thread(
                    ShellExecutor.execute_heavy_command, intercepted_cmd
                )

            if exit_code == 0:
                header = f"**Command Execution Completed** (Exit Code: `{exit_code}` | Duration: `{elapsed:.1f}s`)"
            else:
                header = f"**Command Execution Finished with Errors** (Exit Code: `{exit_code}` | Duration: `{elapsed:.1f}s`)"

            await send_terminal_output(message.channel, header, term_output)

    return bot