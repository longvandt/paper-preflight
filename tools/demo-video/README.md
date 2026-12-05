# Demo video and screenshots

Rebuilds `docs/img/demo.gif`, `docs/img/demo.mp4` and the README screenshots from the real web UI.
Needs Node with Playwright, ffmpeg, and the Inter / Inter Display fonts.

```bash
pip install -e . && python examples/make_demo.py
blindlint ui --no-browser --port 8765 &
cd tools/demo-video
cp ../../docs/img/brand/logo.svg ../../docs/img/brand/logo-dark.svg .
node cap.js                 # screenshots of each step (s1-...png)
node render.js 30           # frames/ from video.html + scenes.js
python soundtrack.py soundtrack.wav   # music and sound effects, synthesized
ffmpeg -framerate 30 -i frames/f%05d.png -i soundtrack.wav -c:v libx264 -pix_fmt yuv420p -crf 22 -c:a aac -b:a 160k -shortest -movflags +faststart demo.mp4
ffmpeg -i demo.mp4 -vf "fps=15,scale=960:-1:flags=lanczos,split[a][b];[a]palettegen=max_colors=96:stats_mode=diff[p];[b][p]paletteuse=dither=none:diff_mode=rectangle" demo.gif
```

Scenes, captions and crops are in `scenes.js`. The demo paper and every name in it are made up.

The soundtrack (a short beat, whooshes on scene changes, ticks on highlights, a closing chime) is generated from
sine waves and noise by `soundtrack.py`, which also reads the scene timings from `scenes.js`. It contains no
third-party audio, so it is covered by the repository's MIT license like everything else. The GIF in the README
has no sound; the MP4 does.
