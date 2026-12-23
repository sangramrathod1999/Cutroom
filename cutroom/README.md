# Cutroom

Cutroom is a local Windows app for turning a recording or public video link into editable vertical shorts. The clipping scripts and Anton font are included. It needs no Claude or ChatGPT account or API key.

## Install on Windows 10 or 11 x64

- **Offline Windows ZIP** — Extract the entire Cutroom folder to a permanent writable location. Run **Install Cutroom.cmd**. This edition includes Python, FFmpeg and the speech model. Leave the extracted folder in place.
- **GitHub source** — Choose **Code → Download ZIP** and extract it. Install [64-bit Python 3.12](https://www.python.org/downloads/windows/) with the Python launcher, and FFmpeg with ffprobe on PATH (for example, `winget install Gyan.FFmpeg`, then reopen the terminal). Run **Install Cutroom.cmd**. The installer creates a virtual environment and downloads dependencies and the small Whisper model. This first installation needs internet access.

Use the desktop shortcut or **Start Cutroom.cmd** to open [Cutroom on this PC](http://127.0.0.1:48764/). Keep only one copy running at a time. Closing the tab leaves the server running. Allow several GB of free space for temporary video files.

## From video to shorts

1. On **Home**, upload a recording or paste a public HTTPS link, then click **Find shorts**. YouTube, Twitch, Kick, Vimeo, Streamable, TikTok, Instagram, Facebook and Dailymotion are accepted. Availability depends on the site. Use a completed video you have permission to edit. Private, live or restricted videos may fail. Local files work offline.
2. Open a short on the left. **Review moments** shows transcript excerpts and skipped candidates. Check **Frame sheet** for the visible reaction, key evidence and the ending. A short or quiet recording with no ranked moments gets a draft for manual review.
3. Click the timeline to seek. **Space** plays or pauses. The arrow keys step 0.1 seconds. **Cut** (S) splits at the playhead. Both shots remain in the same short. Adjust their crop or layout separately. Trim from either edge to the playhead, remove a shot or undo a change.
4. **Captions** lets you correct names, colors, time ranges and centered action tags. **Post** has three suggested titles, a description and hashtags. **Cues** records timing notes for manual edits. The live preview approximates framing and captions. Check the actual rendered output for transitions, grading and audio.
5. **Save** keeps an editable local draft. **Export** renders the current draft or all remaining drafts. Choose **Fast** for 720 × 1280 at 30 fps without denoising, **Balanced** for 1080 × 1920 at 30 fps with light denoising, or **Original** for 1080 × 1920 at 60 fps with the original denoising. Balanced is the default. All presets produce H.264 videos with centered Anton captions and mastered original audio. **Cancel export** stops the current job. Completed videos stay saved and unfinished drafts remain editable. No music, sound effects or flashes are added. The MP4, cue sheet and post text go to **output/Cutroom**. Downloads make extra copies.

## Original workflow and cleanup

Cutroom uses the included engine's fetch, long-video scan, analysis, dialogue-aware plan generator, face crop, frame sheet and renderer. It ranks the skill's suggested moments, limits duplicate windows, provides rough ranges and drafts post text locally. It cannot reproduce a human editor’s decisions on story, facial reactions, speaker identity, jokes or proof. Review these before exporting. The skill may use a brief wide opener for landscape footage and a punch-in on the loudest beat.

The server listens only on this PC. Files under **cutroom/work** may also sync if your work folder is in OneDrive. Each editable draft needs its working excerpt. Once those excerpts are prepared, the app removes the separate intake copy. A short upload used directly as the only excerpt stays until export or discard. After a verified export, Cutroom deletes that draft’s working videos and keeps the finished short, small project records, thumbnails and review images. Editing that short again requires importing the original. Failed renders preserve the draft. Discard unwanted drafts to remove their working copies. Cutroom never deletes the recording you selected on your PC.
