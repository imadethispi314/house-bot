import re
from typing import Optional

import discord

from house.core.corrupt import probe_corrupt_duration
from house.discord_helpers import download, fail, run_corrupt_bytes, run_job, safe_ext


def format_clock(seconds: float) -> str:
    mins, secs = divmod(max(0.0, seconds), 60)
    if secs.is_integer():
        return f"{int(mins)}:{int(secs):02d}"
    return f"{int(mins)}:{secs:04.1f}"


def parse_timestamp(raw: str) -> Optional[float]:
    """Parse seconds like '10', '12.5', or 'm:ss' like '0:15'."""
    text = raw.strip().lower().rstrip("s")
    if not text:
        return None
    if match := re.fullmatch(r"(\d+):(\d{1,2}(?:\.\d+)?)", text):
        mins, secs = int(match.group(1)), float(match.group(2))
        if secs >= 60:
            return None
        return mins * 60 + secs
    try:
        value = float(text)
    except ValueError:
        return None
    return value if value >= 0 else None


def render_timeline_bar(start_at: float, duration: float, width: int = 20) -> str:
    ratio = min(1.0, max(0.0, start_at / duration)) if duration > 0 else 0.0
    knob = min(width - 1, round(ratio * (width - 1)))
    return ("━" * knob) + "🔘" + ("░" * (width - 1 - knob))


class StartTimeModal(discord.ui.Modal, title="Set Start Time"):
    timestamp = discord.ui.TextInput(
        label="Start corrupting at (seconds or m:ss)",
        placeholder="e.g. 10 or 0:15 or 4.5",
        max_length=16,
    )

    def __init__(self, view: "CorruptTimelineView"):
        super().__init__()
        self.timeline_view = view
        self.timestamp.default = f"{view.start_at:g}"

    async def on_submit(self, interaction: discord.Interaction):
        parsed = parse_timestamp(self.timestamp.value)
        if parsed is None:
            return await interaction.response.send_message(
                "❌ Enter seconds like `10` or `4.5`, or `m:ss` like `0:15`.",
                ephemeral=True,
            )

        clamped = round(min(max(0.0, parsed), self.timeline_view.max_start), 1)
        self.timeline_view.set_start_at(clamped)
        await interaction.response.edit_message(
            embed=self.timeline_view.build_embed(),
            view=self.timeline_view,
        )


class PresetSelect(discord.ui.Select):
    def __init__(self, view: "CorruptTimelineView"):
        self.timeline_view = view
        options = self._build_options(view.duration, view.max_start)
        super().__init__(
            placeholder="Jump to a position...",
            options=options,
            row=1,
        )

    @staticmethod
    def _build_options(duration: float, max_start: float) -> list[discord.SelectOption]:
        presets = [
            (0.0, "From the start"),
            (0.15, "15% in"),
            (0.30, "30% in"),
            (0.50, "Halfway"),
            (0.75, "75% in"),
            (0.90, "Near the end"),
        ]
        seen = set()
        options = []
        for frac, label in presets:
            sec = round(min(max_start, duration * frac), 1)
            if sec in seen:
                continue
            seen.add(sec)
            options.append(discord.SelectOption(label=f"{label} ({sec:g}s)", value=str(sec)))
        return options

    async def callback(self, interaction: discord.Interaction):
        self.timeline_view.set_start_at(float(self.values[0]))
        await interaction.response.edit_message(
            embed=self.timeline_view.build_embed(),
            view=self.timeline_view,
        )


class CorruptTimelineView(discord.ui.View):
    def __init__(
        self,
        origin_interaction: discord.Interaction,
        data: bytes,
        ext: str,
        duration: float,
        intensity: int = 4,
        target: str = "both",
        style: str = "mix",
        start_at: float = 0.0,
    ):
        super().__init__(timeout=300)
        self.origin_interaction = origin_interaction
        self.data = data
        self.ext = ext
        self.duration = duration
        self.max_start = max(0.0, round(duration - 0.5, 1))
        self.intensity = intensity
        self.target = target
        self.style = style
        self.start_at = round(min(max(0.0, start_at), self.max_start), 1)
        self._finished = False

        self.add_item(PresetSelect(self))
        self._sync_button_states()

    def set_start_at(self, value: float):
        self.start_at = round(min(max(0.0, value), self.max_start), 1)
        self._sync_button_states()

    def _sync_button_states(self):
        at_start = self.start_at <= 0.0
        at_end = self.start_at >= self.max_start
        self.btn_back_5.disabled = at_start
        self.btn_back_1.disabled = at_start
        self.btn_fwd_1.disabled = at_end
        self.btn_fwd_5.disabled = at_end

    def build_embed(self) -> discord.Embed:
        bar = render_timeline_bar(self.start_at, self.duration)
        corrupted_len = max(0.0, self.duration - self.start_at)
        pct = int(round((self.start_at / self.duration) * 100)) if self.duration > 0 else 0

        timeline = f"`0:00 [{bar}] {format_clock(self.duration)}`"
        details = (
            f"**Start at:** `{self.start_at:g}s` ({pct}%)\n"
            f"{timeline}\n"
            f"Clean for **{self.start_at:g}s** → Corrupted for **{corrupted_len:.1f}s**\n"
            f"-# intensity {self.intensity}/10 · {self.style} · {self.target}"
        )
        return discord.Embed(
            title="Pick when corruption starts",
            description=details,
            color=0xED4245,
        )

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.origin_interaction.user.id:
            await interaction.response.send_message("Only the person who ran this can use these.", ephemeral=True)
            return False
        return True

    async def on_timeout(self):
        if self._finished:
            return
        try:
            await self.origin_interaction.edit_original_response(
                content="Timed out — run the command again when you're ready.",
                embed=None,
                view=None,
            )
        except discord.HTTPException:
            pass

    async def _nudge(self, interaction: discord.Interaction, delta: float):
        self.set_start_at(self.start_at + delta)
        await interaction.response.edit_message(embed=self.build_embed(), view=self)

    @discord.ui.button(label="-5s", style=discord.ButtonStyle.secondary, row=0)
    async def btn_back_5(self, interaction: discord.Interaction, _: discord.ui.Button):
        await self._nudge(interaction, -5.0)

    @discord.ui.button(label="-1s", style=discord.ButtonStyle.secondary, row=0)
    async def btn_back_1(self, interaction: discord.Interaction, _: discord.ui.Button):
        await self._nudge(interaction, -1.0)

    @discord.ui.button(label="+1s", style=discord.ButtonStyle.secondary, row=0)
    async def btn_fwd_1(self, interaction: discord.Interaction, _: discord.ui.Button):
        await self._nudge(interaction, 1.0)

    @discord.ui.button(label="+5s", style=discord.ButtonStyle.secondary, row=0)
    async def btn_fwd_5(self, interaction: discord.Interaction, _: discord.ui.Button):
        await self._nudge(interaction, 5.0)

    @discord.ui.button(label="Exact Time...", style=discord.ButtonStyle.secondary, row=0)
    async def btn_exact(self, interaction: discord.Interaction, _: discord.ui.Button):
        await interaction.response.send_modal(StartTimeModal(self))

    @discord.ui.button(label="Corrupt Video", style=discord.ButtonStyle.danger, row=2)
    async def btn_go(self, interaction: discord.Interaction, _: discord.ui.Button):
        self._finished = True
        self.stop()

        await interaction.response.defer()
        try:
            await self.origin_interaction.edit_original_response(
                content=f"⏳ Corrupting from `{self.start_at:g}s`...",
                embed=None,
                view=None,
            )
        except discord.HTTPException:
            pass

        await run_corrupt_bytes(
            interaction,
            self.data,
            self.ext,
            self.intensity,
            self.target,
            self.style,
            self.start_at,
            False,
        )

        try:
            await self.origin_interaction.edit_original_response(
                content=f"✅ Finished (started corrupting at `{self.start_at:g}s`).",
                embed=None,
                view=None,
            )
        except discord.HTTPException:
            pass

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary, row=2)
    async def btn_cancel(self, interaction: discord.Interaction, _: discord.ui.Button):
        self._finished = True
        self.stop()
        await interaction.response.edit_message(content="Cancelled.", embed=None, view=None)


async def open_corrupt_picker(
    interaction: discord.Interaction,
    att: discord.Attachment,
    intensity: int = 4,
    target: str = "both",
    style: str = "mix",
    start_at: float = 0.0,
    halfway: bool = False,
):
    """Download and probe a video, then show an interactive start-time timeline."""
    await interaction.response.defer(ephemeral=True)
    data = await download(interaction, att)
    if data is None:
        return

    ext = safe_ext(att.filename, ".mp4")
    duration = await run_job(interaction, "corrupt_probe", probe_corrupt_duration, data, ext, target)
    if duration is None:
        return

    initial_start = duration / 2 if halfway else float(start_at)
    if initial_start >= duration - 0.5:
        initial_start = max(0.0, duration - 1.0)

    view = CorruptTimelineView(
        interaction,
        data,
        ext,
        duration,
        intensity=intensity,
        target=target,
        style=style,
        start_at=initial_start,
    )
    try:
        await interaction.edit_original_response(embed=view.build_embed(), view=view)
    except discord.HTTPException:
        await fail(interaction, "Couldn't open the timeline picker.")
