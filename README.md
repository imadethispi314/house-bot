# house 合

A Discord bot for image, GIF, video, audio, text, and universal file manipulation.

## Setup (Windows)

1. Install Python 3.12 or 3.13 from python.org and tick **Add python.exe to PATH**.
2. Copy `.env.example` to `.env` and add your bot token:
   `DISCORD_TOKEN=your-token-here`
3. Put `ffmpeg.exe` in `bin/` (already included in the zip; ignored by git so pushes stay fast).
4. Double-click `start.bat` (or run `python bot.py`).

## Structure

- `bot.py` — Discord client entrypoint
- `house/commands/` — slash & context menu commands (`images`, `media`, `fx`, `misc`)
- `house/effects/` — `fx`, `imagefx`, `mediafx`, `textfx`, `video_edit`
- `house/core/` — `ffmpeg`, `corrupt`, `corrupt_ui`
- `house/convert/` — universal file converter (`TraversionGraph` + format handlers)
- `assets/` — static assets (`obama.jpg`)
- `bin/` — local binaries (`ffmpeg.exe`)
