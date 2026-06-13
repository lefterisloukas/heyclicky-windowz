# Clicky — Feature Testing Guide

How to verify every feature works. Go top-to-bottom; each section is independent.

---

## 0. Prerequisites

```bash
python main.py
```

✅ Blue dot appears in system tray (bottom-right of taskbar)  
✅ `Clicky is running` toast notification appears  
✅ Blue triangle overlay floats next to your cursor  

---

## 1. Push-to-Talk (PTT)

1. Hold **Ctrl + Alt + Space**
2. Say *"What page am I on?"*
3. Release the keys

✅ Overlay waveform animates while you speak  
✅ Overlay switches to "thinking" spinner  
✅ Clicky describes the current page/app  
✅ TTS speaks the answer  

---

## 2. Wake Word

1. Do NOT press any hotkey
2. Say **"Clicky"** then immediately *"what time is it?"*

✅ Blue buddy reacts after you say "Clicky"  
✅ Clicky answers the question  

---

## 3. Esc to Stop

1. Hold **Ctrl + Alt + Space**, ask *"explain the entire history of the internet"* (long answer)
2. Wait 2 seconds into the response
3. Press **Esc**

✅ TTS stops immediately  
✅ Overlay returns to idle state  

---

## 4. Pixel-Perfect Pointing

> Requires `ANTHROPIC_API_KEY` in `.env`

1. Open any browser to google.com
2. Hold **Ctrl + Alt + Space**, say *"where is the search bar?"*

✅ Blue buddy flies via bezier arc to the search bar  
✅ Pulsing highlight ring appears around it  
✅ A rounded blue **bounding-box rectangle** frames the whole element,
   pulsing in sync with the ring (so you can see *what* Clicky means, not
   just a point)  
✅ Speech bubble shows "search bar"  
✅ Clicky says *"That's the Google search bar"* (or similar)  
✅ Box + ring clear when the buddy returns to the cursor after TTS ends  

**Bounding-box accuracy by tier** — the box hugs the element exactly when the
hit came from UIA or OCR (the common case: browsers, VS Code, Office, Electron,
native Win32). When neither matches and Clicky falls back to the vision-grid
locator, the box is a modest **estimate** centred on the point — roughly
button-sized, framing the region rather than the exact pixels.

**Also test:**
- *"where is the sign in button?"* — box should tightly wrap the button (UIA)
- *"where is the address bar?"* — box should wrap the full URL bar
- A canvas app with no UIA tree (e.g. Figma/Photoshop) — box comes from OCR
  text bounds, or the estimate if nothing matches

---

## 4b. Multi-Monitor / Mixed DPI

> Requires two monitors, ideally with DIFFERENT Windows display scales
> (e.g. a 175% laptop/4K panel + a 100% external). Settings → System →
> Display shows each monitor's scale.

1. Move the mouse around EVERY part of the primary monitor — corners,
   center, edges
2. Repeat on the secondary monitor
3. Drag the mouse across the seam between the monitors

✅ Buddy stays glued ~35px right / ~25px below the real cursor everywhere —
   no drift that grows with distance from the top-left  
✅ Buddy crosses the monitor seam smoothly (no teleport, no vanish)  
✅ Buddy is visible in the bottom half of a high-scale (e.g. 175%) monitor  
4. Ask *"where is the search bar?"* with the browser on the secondary monitor  
✅ Ring + buddy land on the element, not offset by the scale factor  
✅ The bounding-box rectangle wraps the element on the secondary monitor at the
   right size — no DPI drift (it's converted physical → per-screen logical at
   paint time, same as the ring)  

---

## 5. Slow Mode (Teacher Pace)

1. Right-click tray → **Tutor Mode → Slow Mode: OFF** → turns ON
2. Ask *"where is the search bar?"* again

✅ Flight arc is noticeably slower (~2.5s vs ~1.5s)  
✅ Buddy dwells longer before returning  

3. Turn Slow Mode back OFF

---

## 6. Multi-Step Lesson

1. Open a video in VLC or any video player
2. Ask *"how do I take a screenshot in Windows?"*

✅ Clicky gives Step 1, ends with *"say 'next' when ready"*  
3. Say **"next"**  
✅ Step 2 delivered without a new LLM call  
4. Continue until done  

---

## 7. Repeat Command

1. Ask any question (e.g., *"what is on my screen?"*)
2. Wait for it to finish speaking
3. Say **"repeat"** or **"say that again"**

✅ Clicky replays the last TTS without querying the LLM again  

---

## 8. Web Search

1. Ask *"what is the weather in Mumbai today?"* or *"who won the last IPL match?"*

✅ Panel shows `[1]`, `[2]` citation references  
✅ Answer reflects current real-world data (not 2023 training cutoff)  

---

## 9. Provider Switching

1. Right-click tray → **Model: claude** → pick **openai** (if `OPENAI_API_KEY` set)
2. Ask *"what's on screen?"*

✅ Toast: *"Switched to openai"*  
✅ Panel badge changes to GPT-4o  
✅ Model dropdown repopulates with OpenAI models  
✅ Clicky answers using the new provider  

3. Switch back to Claude  

---

## 9b. OpenCode Provider

> Requires `OPENCODE_API_KEY` in `.env` (key from opencode.ai/auth).
> Default endpoint is the Go plan; pay-per-token users also set
> `OPENCODE_BASE_URL=https://opencode.ai/zen/v1`.

1. Right-click tray → **Model:** → pick **opencode**
2. ✅ Toast: *"Switched to opencode"*; panel badge shows **OpenCode**
3. ✅ Model dropdown lists the gateway's live models (kimi-k2.6, glm-5.1,
   minimax-m3, …) — vision-capable models first, text-only tagged
   *(no vision)*
4. Ask *"what's on my screen?"* with a vision model (e.g. kimi-k2.6)
   ✅ Answer describes the actual screen
5. Pick a *(no vision)* model (e.g. glm-5.1) and ask the same
   ✅ Clicky answers gracefully (says it can't see the screen) — no API error

---

## 10. GitHub Copilot (Free Models)

> Skip if you don't have Copilot

1. Tray → **Model → Sign in to GitHub Copilot…**
2. Visit `github.com/login/device`, enter the code shown in terminal
3. Toast confirms sign-in
4. Tray → **Model → copilot**

✅ Model dropdown shows `gpt-4o-mini (free)`, `gpt-4o`, `claude-3.5-sonnet`, etc.  
✅ Free models listed first  
✅ Ask a question — gets answered via Copilot  

---

## 11. Panel UI

1. Right-click tray → **Show Panel**

✅ Panel appears bottom-right  
✅ Provider badge shows active provider  
✅ Model dropdown has correct models  
✅ Status dot and label match current state  

2. Ask a question while watching panel  
✅ Response streams into the panel text area  
3. Click **—** button  
✅ Panel hides  
4. Double-click tray icon  
✅ Panel reappears  

---

## 12. Drag & Drop Document Context

1. Show Panel (tray → Show Panel)
2. Find any PDF or DOCX file in Explorer
3. Drag it onto the Clicky panel

✅ Toast: *"Document Attached"*  
4. Ask *"summarise what's in the document I just gave you"*  
✅ Clicky summarises the file contents  

**Alternative:** Tray → Journal → Attach document… → pick a file  

---

## 13. Knowledge Journal

1. Have a 3–4 question conversation with Clicky
2. Say *"what did we cover today?"*

✅ Clicky summarises today's Q&A from the local journal  

3. Say *"what did we cover this week?"*  
✅ Weekly digest  

**Check the database:**
```
%LOCALAPPDATA%\Clicky\journal.db
```

---

## 14. Quiz Mode

1. Open a website or document with visible content
2. Tray → **Tutor Mode → Quiz Mode: OFF** → turns ON
3. Hold **Ctrl + Alt + Space**, say *"quiz me"*

✅ Clicky asks YOU a question about what's on screen  
✅ Answer it — Clicky evaluates in one sentence  
✅ Next question follows automatically  

4. Turn Quiz Mode OFF  

---

## 15. Code Mode

1. Open VS Code or any IDE
2. Tray → **Tutor Mode → Code Mode (auto): ON**
3. Ask *"explain what this code does"*

✅ Response uses code blocks with language tags  
✅ Explanation is more technical / step-by-step  

---

## 16. Multilingual

1. Tray → **Tutor Mode → Multilingual: ON**
2. Ask a question in Hindi: *"मेरी स्क्रीन पर क्या है?"*

✅ Clicky detects Hindi  
✅ Responds in Hindi  
✅ TTS voice switches to a Hindi voice  

3. Try French: *"qu'est-ce qu'il y a sur mon écran?"*  
✅ Same behaviour in French  

---

## 17. OCR Fallback

> Requires Tesseract binary installed

1. Open a page with small/dense text (e.g., a legal document, footnotes)
2. Ask *"read the fine print"* or *"what does the small text say?"*

✅ Clicky runs OCR on the screenshot  
✅ Extracts text the vision model might have missed  

---

## 18. Whiteboard Annotations

1. Ask a question where Clicky would point at multiple things, e.g.:
   *"show me where the menu bar and the address bar are"*

✅ Arrows or circles drawn on screen  
✅ Annotations fade out after ~4 seconds  

---

## 19. Lesson Recording

1. Tray → **Lesson Recording → Start recording**

✅ Toast: *"Recording to: C:\Users\...\recordings\lesson_....mp4"*  

2. Ask 2–3 questions  
3. Tray → **Lesson Recording → Stop recording**  

✅ Toast: *"Lesson saved"*  
4. Open `%LOCALAPPDATA%\Clicky\recordings\`  
✅ MP4 file exists  
✅ `_transcript.md` file exists with all Q&A  

---

## 20. Workflow Capture

1. Tray → **Workflow Capture → Start capturing my clicks**

✅ Toast: *"Recording your clicks + keys…"*  

2. Do 5–10 actions: click around, type something, switch tabs
3. Tray → **Workflow Capture → Stop + send to Clicky**
4. Ask *"what did I just do?"*

✅ Clicky narrates your workflow step by step  

---

## 21. Privacy Guard

1. Tray → **Tutor Mode → Privacy Guard: ON** (should be on by default)
2. Open KeePass, Bitwarden, or any app with "login" / "password" in the title
3. Ask Clicky anything

✅ Clicky says it skipped the screenshot for privacy  
✅ No screenshot taken of your password manager  

---

## 22. Per-App Memory

1. Ask Clicky something in Chrome: *"what's on screen?"*
2. Switch to VS Code
3. Ask: *"what were we just talking about?"*

✅ Clicky has separate context — it won't mention the Chrome content  
✅ Each app has its own conversation history  

---

## 23. Skills System

1. Copy `skills/example_self_mode.py` to `~/.clicky/skills/my_skill.py`
2. Restart Clicky
3. Say the trigger phrase from the skill

✅ Skill fires its custom handler  
✅ Custom response returned  

---

## 24. Voice Picker

1. Say *"change voice to Jenny"*

✅ TTS voice switches to `en-US-JennyNeural`  

2. Ask a question  
✅ New voice speaks the answer  

---

## 24a. Kokoro Offline Voice

> Requires the extra: `uv sync --extra kokoro` (or `pip install kokoro-onnx`).

1. Tray → **Voice**

✅ Submenu lists Edge / Kokoro / OpenAI / ElevenLabs with the active one dotted (●)  
✅ Without the package, the **Kokoro** row reads `(click → install hint)`; clicking it toasts the `pip install kokoro-onnx` command  

2. With the package installed, click **Voice → Kokoro** (first time only)

✅ Tray toasts *"Downloading Kokoro voice model (~330 MB, one time)…"* then percentage, then *"Kokoro voice ready"*  
✅ Model lands in `%LOCALAPPDATA%\Clicky\kokoro\` (`kokoro-v1.0.onnx`, `voices-v1.0.bin`)  

3. Ask a question

✅ Answer is spoken by Kokoro — **fully offline** (kill your network and it still speaks)  
✅ **Esc** cuts the Kokoro audio mid-sentence, same as Edge  

4. Tray → **Voice → Kokoro voice → George — UK male**, then ask again

✅ Voice switches to British male with no re-download (no model reload)  
✅ Choice survives an app restart (persisted to `preferences.json`)  

---

## 24b. Parakeet Offline Dictation (STT)

> Requires the extra: `uv sync --extra parakeet` (or `pip install sherpa-onnx`).

1. Tray → **Dictation**

✅ Submenu lists Parakeet / Faster-Whisper / Whisper.cpp / Deepgram / OpenAI with the active one dotted (●)  
✅ The **Parakeet** row reads `(25 EU languages)`; without the package it adds `(click → install hint)` and clicking it toasts the `pip install sherpa-onnx` command  

2. With the package installed, click **Dictation → Parakeet** (first time only)

✅ Tray toasts *"Downloading Parakeet model (~640 MB, one time)…"* then percentage, then *"Parakeet ready"*  
✅ Model lands in `%LOCALAPPDATA%\Clicky\parakeet\` (`…-int8\encoder.int8.onnx`, `decoder…`, `joiner…`, `tokens.txt`)  

3. Hold the hotkey and speak a question (English or another European language)

✅ It transcribes via Parakeet — **fully offline** (disconnect your network and it still works)  
✅ Parakeet is now the default even if a Deepgram/OpenAI key is set  

4. Speak a non-European language (e.g. Hindi)

✅ Expected to mis-transcribe — switch **Dictation → Faster-Whisper** and retry; it handles it  
✅ Engine choice survives an app restart (persisted to `preferences.json`)  

---

## 25. Tray Journal Folder

1. Tray → **Journal → Open journal folder**

✅ Explorer opens `%LOCALAPPDATA%\Clicky\`  
✅ You can see `journal.db` and recordings  

---

## 26. Persisted Preferences (Tray Choices Survive Restart)

> Verifies the active LLM provider, the per-provider model, and all tray
> toggles (web search, wake word, slow mode, quiz mode, privacy guard,
> code mode, multilang, journal, OCR) are saved to
> `%LOCALAPPDATA%\Clicky\preferences.json` and reloaded on the next
> launch.

1. Right-click tray → **Model:** → pick a provider other than the
   current default (e.g. `opencode`)
2. Open the panel's **Model:** dropdown and pick a specific model
   (e.g. `kimi-k2.6`)
3. From the tray, change a few toggles away from their defaults:
   - **Tutor Mode → Quiz Mode** ON
   - **Web Search** OFF
   - **Wake word 'Clicky'** OFF
   - **Tutor Mode → OCR Fallback** OFF
4. **Quit Clicky** (tray → Quit)
5. Relaunch with `uv run python main.py`

   ✅ First-launch tray toast shows the LLM you picked (e.g. *LLM: opencode*)
   ✅ Right-click tray → the menu shows the bullets you set:
   - `Model: opencode` (with `● opencode` ticked)
   - `Quiz Mode: ON`
   - `Web Search: OFF`
   - `Wake word 'Clicky': OFF`
   - `OCR Fallback: OFF`
   ✅ Open the panel — the **Model:** dropdown shows the model you
   picked (e.g. `kimi-k2.6`), not the first item in the cached list

6. Open `%LOCALAPPDATA%\Clicky\preferences.json` in any editor

   ✅ JSON contains an `active_llm`, a `models.opencode` entry, and a
   `toggles` block with all 9 keys at the values you chose.

7. Corrupt-file recovery:
   - Quit Clicky
   - Replace `preferences.json` with the literal text `not json {`
   - Relaunch
   ✅ App starts normally with default toggles (no crash, no missing
   dialog). Delete the corrupt file to reset.

---

## Quick Smoke Test (5 minutes)

Run this sequence to verify core features fast:

```
1. python main.py                    → tray icon appears
2. Hold hotkey → "what's on screen?" → answer spoken
3. Esc during response               → stops immediately
4. Say "Clicky, where is [element]"  → buddy flies to it
5. Tray → Quiz Mode ON → "quiz me"   → quiz starts
6. Tray → Quiz Mode OFF
7. Drag a PDF onto panel             → toast confirms attach
8. Ask "summarise the document"      → summary spoken
9. Say "what did we cover today?"    → journal summary
10. Tray → Quit Clicky               → clean exit
```

All 10 steps passing = Clicky is fully functional.
