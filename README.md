# house 合

discord bot that ruins images, gifs, videos, and audio, plus a file converter and some actually useful stuff

## setup

1. make a `.env` file (copy `.env.example`) and put your token in it:

```
   DISCORD\_TOKEN=your-token-here
   ```

   **do not upload `.env` to github**

2. **windows:** put `ffmpeg.exe` in `bin/` and double click `start.bat`
3. **linux / mac:** install `ffmpeg` (or put it in `bin/`) and run:

```sh
   chmod +x start.sh \&\& ./start.sh
   ```

4. **docker / render:** deploy using the `Dockerfile` and set `DISCORD\_TOKEN` in env vars

## stuff in here

* `bot.py` — main bot
* `house/commands/` — slash commands (`images`, `media`, `fx`, `misc`)
* `house/effects/` — image, gif, video, audio, and text effects
* `house/core/` — ffmpeg wrapper and video corruption
* `house/convert/` — file converter
* `assets/` — `obama.jpg` and other assets
* `bin/` — `ffmpeg` goes in here (gitignored)

type `/help` in discord to see all commands
